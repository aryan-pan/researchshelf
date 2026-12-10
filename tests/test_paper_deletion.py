"""Deleting papers, one at a time or in bulk, and the other bulk actions."""

from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_api import create_member
from test_workflow import seed_library

from researchshelf.models import (
    Annotation,
    AnnotationComment,
    ClaimEvidence,
    ClaimStance,
    Note,
    Notification,
    PaperReference,
    PaperRetraction,
    ProjectClaim,
    ReadingState,
    ReadingStatus,
    RetractionStatus,
)


def _count(db, model, **where):
    query = select(func.count(model.id))
    for field, value in where.items():
        query = query.where(getattr(model, field) == value)
    return db.scalar(query)


def test_deleting_a_paper_removes_everything_that_describes_it(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Doomed Paper", "Survivor"])
    doomed = next(p for p in papers if p["title"] == "Doomed Paper")
    pid = doomed["id"]
    project = client.post("/api/projects", json={"name": "P"}, headers=auth(admin_token)).json()
    client.put(f"/api/projects/{project['id']}/papers/{pid}", headers=auth(admin_token))
    client.put(f"/api/papers/{pid}/tags", json={"tags": ["x"]}, headers=auth(admin_token))

    app = client.app
    with app.state.sessionmaker() as db:
        annotation = Annotation(paper_id=pid, user_id=1, page=1, quote="q")
        db.add(annotation)
        db.flush()
        db.add(AnnotationComment(annotation_id=annotation.id, user_id=1, content="c"))
        db.add(Note(user_id=1, paper_id=pid, content_md="note"))
        db.add(ReadingState(user_id=1, paper_id=pid, status=ReadingStatus.read))
        db.add(PaperReference(paper_id=pid, title="A cited work"))
        db.add(PaperRetraction(paper_id=pid, status=RetractionStatus.retracted))
        claim = ProjectClaim(project_id=project["id"], text="Claim", created_by=1)
        db.add(claim)
        db.flush()
        db.add(ClaimEvidence(
            claim_id=claim.id, paper_id=pid, stance=ClaimStance.supports, created_by=1
        ))
        db.add(Notification(user_id=1, kind="reply", title="t", link=f"/papers/{pid}/read?hl=1"))
        db.commit()

    resp = client.delete(f"/api/papers/{pid}", headers=auth(admin_token))
    assert resp.status_code == 204, resp.text
    assert client.get(f"/api/papers/{pid}", headers=auth(admin_token)).status_code == 404

    with app.state.sessionmaker() as db:
        for model in (Annotation, Note, ReadingState, PaperReference, PaperRetraction):
            assert _count(db, model, paper_id=pid) == 0, model.__name__
        assert _count(db, AnnotationComment) == 0
        assert _count(db, ClaimEvidence, paper_id=pid) == 0
        assert _count(db, Notification) == 0
    left = client.get(f"/api/projects/{project['id']}/papers", headers=auth(admin_token)).json()
    assert left == []
    # The other paper is untouched.
    assert client.get(
        f"/api/papers/{papers[0 if papers[0]['id'] != pid else 1]['id']}",
        headers=auth(admin_token),
    ).status_code == 200


def test_a_deleted_paper_stays_deleted_but_its_file_is_left_alone(
    client: TestClient, admin_token: str, library_dir: Path
):
    """In a folder the user chose, deleting leaves their file on disk, and a
    rescan doesn't bring the paper back. Uploading it again does."""
    papers = seed_library(client, admin_token, library_dir, ["Kept On Disk"])
    paper = papers[0]
    pdf = library_dir / paper["file_path"]
    assert client.delete(f"/api/papers/{paper['id']}", headers=auth(admin_token)).status_code == 204
    assert pdf.exists(), "a user's own file must never be deleted"

    scan(client, admin_token, paper["library_id"])
    listing = client.get(f"/api/libraries/{paper['library_id']}/papers", headers=auth(admin_token))
    assert listing.json() == []

    upload = client.post(
        f"/api/libraries/{paper['library_id']}/upload",
        files={"files": ("again.pdf", pdf.read_bytes(), "application/pdf")},
        headers=auth(admin_token),
    )
    assert upload.status_code == 200, upload.text
    listing = client.get(f"/api/libraries/{paper['library_id']}/papers", headers=auth(admin_token))
    assert len(listing.json()) == 1


def test_deleting_from_a_managed_library_removes_the_file(
    client: TestClient, admin_token: str, tmp_path: Path
):
    library = client.post("/api/libraries", json={"name": "Managed"}, headers=auth(admin_token))
    library = library.json()
    source = tmp_path / "up.pdf"
    make_pdf(source, title="Uploaded Then Deleted", author="Doe")
    client.post(
        f"/api/libraries/{library['id']}/upload",
        files={"files": ("up.pdf", source.read_bytes(), "application/pdf")},
        headers=auth(admin_token),
    )
    paper = client.get(f"/api/libraries/{library['id']}/papers", headers=auth(admin_token)).json()[0]
    stored = Path(library["folder_path"]) / paper["file_path"]
    assert stored.exists()
    assert client.delete(f"/api/papers/{paper['id']}", headers=auth(admin_token)).status_code == 204
    assert not stored.exists()


def test_viewers_cannot_delete(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Protected"])
    viewer = create_member(client, admin_token, "viewer@lab.edu")
    client.post(
        f"/api/libraries/{papers[0]['library_id']}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    assert client.delete(f"/api/papers/{papers[0]['id']}", headers=auth(viewer)).status_code == 403
    resp = client.post(
        "/api/papers/bulk",
        json={"paper_ids": [papers[0]["id"]], "action": "delete"},
        headers=auth(viewer),
    )
    assert resp.status_code == 403
    assert client.get(f"/api/papers/{papers[0]['id']}", headers=auth(admin_token)).status_code == 200


def test_bulk_actions(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["One", "Two", "Three"])
    ids = [p["id"] for p in papers]
    library_id = papers[0]["library_id"]

    def bulk(**body):
        resp = client.post("/api/papers/bulk", json=body, headers=auth(admin_token))
        assert resp.status_code == 200, resp.text
        return resp.json()

    assert bulk(paper_ids=ids, action="set_status", status="read")["count"] == 3
    listing = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    assert {p["reading_status"] for p in listing} == {"read"}

    bulk(paper_ids=ids[:2], action="add_tags", tags=["review", "ml"])
    bulk(paper_ids=ids[:1], action="remove_tags", tags=["ML"])
    tags = [client.get(f"/api/papers/{i}/tags", headers=auth(admin_token)).json() for i in ids]
    assert tags == [["review"], ["ml", "review"], []]

    collection = client.post(
        f"/api/libraries/{library_id}/collections", json={"name": "C"}, headers=auth(admin_token)
    ).json()
    bulk(paper_ids=ids, action="add_to_collection", collection_id=collection["id"])
    bulk(paper_ids=ids[:1], action="remove_from_collection", collection_id=collection["id"])
    in_collection = client.get(
        f"/api/libraries/{library_id}/papers?collection_id={collection['id']}",
        headers=auth(admin_token),
    ).json()
    assert sorted(p["id"] for p in in_collection) == sorted(ids[1:])

    project = client.post("/api/projects", json={"name": "P"}, headers=auth(admin_token)).json()
    bulk(paper_ids=ids, action="add_to_project", project_id=project["id"])
    bulk(paper_ids=ids[:2], action="remove_from_project", project_id=project["id"])
    in_project = client.get(f"/api/projects/{project['id']}/papers", headers=auth(admin_token))
    assert [p["id"] for p in in_project.json()] == ids[2:]

    bulk(paper_ids=ids[:2], action="delete")
    listing = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    assert [p["id"] for p in listing] == ids[2:]


def test_bulk_is_all_or_nothing(client: TestClient, admin_token: str, tmp_path: Path):
    mine_dir, theirs_dir = tmp_path / "mine", tmp_path / "theirs"
    mine_dir.mkdir()
    theirs_dir.mkdir()
    member = create_member(client, admin_token, "bulk@lab.edu")
    mine = seed_library(client, member, mine_dir, ["Mine"])[0]
    theirs = seed_library(client, admin_token, theirs_dir, ["Not Yours"])[0]
    resp = client.post(
        "/api/papers/bulk",
        json={"paper_ids": [mine["id"], theirs["id"]], "action": "delete"},
        headers=auth(member),
    )
    assert resp.status_code == 404
    assert client.get(f"/api/papers/{mine['id']}", headers=auth(member)).status_code == 200


def test_project_editors_can_bulk_remove_papers_they_cannot_open(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder = tmp_path / "private"
    folder.mkdir()
    private = seed_library(client, admin_token, folder, ["Private Paper"])[0]
    editor = create_member(client, admin_token, "coeditor@lab.edu")
    project = client.post("/api/projects", json={"name": "Shared"}, headers=auth(admin_token)).json()
    client.put(f"/api/projects/{project['id']}/papers/{private['id']}", headers=auth(admin_token))
    client.put(
        f"/api/projects/{project['id']}/members",
        json={"email": "coeditor@lab.edu", "role": "editor"},
        headers=auth(admin_token),
    )
    resp = client.post(
        "/api/papers/bulk",
        json={"paper_ids": [private["id"]], "action": "remove_from_project",
              "project_id": project["id"]},
        headers=auth(editor),
    )
    assert resp.status_code == 200, resp.text
    assert client.get(f"/api/projects/{project['id']}/papers", headers=auth(admin_token)).json() == []
    # The paper itself is untouched.
    assert client.get(f"/api/papers/{private['id']}", headers=auth(admin_token)).status_code == 200
    # Papers outside the project can't be probed through it.
    again = client.post(
        "/api/papers/bulk",
        json={"paper_ids": [private["id"]], "action": "remove_from_project",
              "project_id": project["id"]},
        headers=auth(editor),
    )
    assert again.status_code == 404
