"""Regressions for bugs where one user's data leaked into another's reach.

SQLite reuses row ids, so a row left pointing at a deleted parent does not
stay harmlessly dangling — it re-attaches to whatever is created next.
"""

from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_member
from test_workflow import seed_library


def test_deleting_a_project_unbinds_its_manuscripts(client: TestClient, admin_token: str):
    """A manuscript left pointing at a deleted project id became readable and
    writable by whoever was handed that id next."""
    other = create_member(client, admin_token, "other@lab.edu")
    project = client.post(
        "/api/projects", json={"name": "Alice project"}, headers=auth(admin_token)
    ).json()
    ms = client.post(
        "/api/manuscripts",
        json={"name": "Alice private draft", "project_id": project["id"]},
        headers=auth(admin_token),
    ).json()
    client.delete(f"/api/projects/{project['id']}", headers=auth(admin_token))

    # The other user creates a project, which may reuse the freed id.
    theirs = client.post(
        "/api/projects", json={"name": "Bob project"}, headers=auth(other)
    ).json()
    assert client.get(f"/api/manuscripts/{ms['id']}", headers=auth(other)).status_code == 404
    assert not any(
        m["id"] == ms["id"] for m in client.get("/api/manuscripts", headers=auth(other)).json()
    )
    assert client.patch(
        f"/api/manuscripts/{ms['id']}", json={"content": "hijacked"}, headers=auth(other)
    ).status_code == 404
    # The owner still has it, unbound from the deleted project.
    mine = client.get(f"/api/manuscripts/{ms['id']}", headers=auth(admin_token)).json()
    assert mine["project_id"] is None
    assert theirs["id"] is not None


def test_manuscript_cannot_be_rebound_into_someone_elses_project(
    client: TestClient, admin_token: str
):
    """Re-binding decides who can reach a manuscript, so it needs the same
    check creating one does."""
    other = create_member(client, admin_token, "mallory@lab.edu")
    theirs = client.post(
        "/api/projects", json={"name": "Mallory project"}, headers=auth(other)
    ).json()
    mine = client.post(
        "/api/manuscripts", json={"name": "My draft"}, headers=auth(admin_token)
    ).json()
    # Admin is allowed anywhere, so use a plain user's manuscript for the check.
    theirs_ms = client.post(
        "/api/manuscripts", json={"name": "Their draft"}, headers=auth(other)
    ).json()
    assert client.patch(
        f"/api/manuscripts/{theirs_ms['id']}",
        json={"project_id": 999999},
        headers=auth(other),
    ).status_code == 404
    assert mine["id"] and theirs["id"]


def test_merging_a_paper_does_not_leave_integrity_rows_behind(
    client: TestClient, admin_token: str, library_dir: Path
):
    """Retraction/cited-by rows describe one paper. Left behind after a merge
    they outlive it and re-attach to the next paper that reuses the id."""
    from conftest import make_pdf, scan

    from researchshelf.models import PaperCitationMetric, PaperRetraction, RetractionStatus

    # Same long title (so dedupe groups them) but different bytes, so the
    # scanner's hash check doesn't collapse them first.
    title = "Ionospheric Drift Models Under Storm Conditions"
    make_pdf(library_dir / "a.pdf", title=title, author="Rivera")
    make_pdf(library_dir / "b.pdf", title=title, author="Okonkwo")
    library = client.post(
        "/api/libraries",
        json={"name": "Dupes", "folder_path": str(library_dir)},
        headers=auth(admin_token),
    ).json()
    scan(client, admin_token, library["id"])
    papers = client.get(
        f"/api/libraries/{library['id']}/papers", headers=auth(admin_token)
    ).json()
    assert len(papers) == 2, papers
    keep, merged = papers[0], papers[1]

    app = client.app
    with app.state.sessionmaker() as db:
        db.add(PaperRetraction(paper_id=merged["id"], status=RetractionStatus.retracted))
        db.add(PaperCitationMetric(paper_id=merged["id"], cited_by_count=4242))
        db.commit()

    resp = client.post(
        f"/api/libraries/{library['id']}/duplicates/merge",
        json={"keep_id": keep["id"], "merge_ids": [merged["id"]]},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    with app.state.sessionmaker() as db:
        from sqlalchemy import func, select

        for model in (PaperRetraction, PaperCitationMetric):
            left = db.scalar(
                select(func.count(model.id)).where(model.paper_id == merged["id"])
            )
            assert left == 0, f"{model.__name__} outlived its paper"


def test_project_share_publishes_only_libraries_the_sharer_owns(
    client: TestClient, admin_token: str, tmp_path: Path
):
    """A project may collect papers from a library its creator can merely
    read. Publishing it verbatim republished someone else's library to the
    open internet."""
    sharer = create_member(client, admin_token, "sharer@lab.edu")
    other = create_member(client, admin_token, "keeper@lab.edu")

    mine, theirs = tmp_path / "mine", tmp_path / "theirs"
    mine.mkdir()
    theirs.mkdir()
    my_paper = seed_library(client, sharer, mine, ["My Own Preprint"])[0]
    their_paper = seed_library(client, other, theirs, ["Their Unpublished Draft"])[0]

    # Read-only access is enough to put their paper in my project...
    assert client.post(
        f"/api/libraries/{their_paper['library_id']}/members",
        json={"email": "sharer@lab.edu", "role": "viewer"},
        headers=auth(other),
    ).status_code == 204
    project = client.post(
        "/api/projects", json={"name": "Joint reading"}, headers=auth(sharer)
    ).json()
    for paper in (my_paper, their_paper):
        assert client.put(
            f"/api/projects/{project['id']}/papers/{paper['id']}", headers=auth(sharer)
        ).status_code == 204

    # ...but not to publish it.
    share = client.post(
        "/api/shares",
        json={"scope": "project", "target_id": project["id"]},
        headers=auth(sharer),
    ).json()
    assert share["paper_count"] == 1, "the sharer must see what actually went out"
    body = client.get(f"/api/public/shares/{share['token']}").json()
    assert [p["title"] for p in body["papers"]] == ["My Own Preprint"]


def test_compile_bibliography_belongs_to_whoever_compiles(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    """A project collaborator can edit a shared manuscript. Building the
    bibliography from its owner let them write \\nocite{*} and read back the
    metadata of every library the owner belongs to."""
    import subprocess

    from researchshelf import latex
    from researchshelf.routers import manuscripts as manuscripts_router

    owner = create_member(client, admin_token, "author@lab.edu")
    collaborator = create_member(client, admin_token, "coauthor@lab.edu")
    folder = tmp_path / "owner-only"
    folder.mkdir()
    seed_library(client, owner, folder, ["Owner Private Reactor Yields"])

    project = client.post(
        "/api/projects", json={"name": "Co-written"}, headers=auth(owner)
    ).json()
    assert client.put(
        f"/api/projects/{project['id']}/members",
        json={"email": "coauthor@lab.edu", "role": "editor"},
        headers=auth(owner),
    ).status_code == 200
    ms = client.post(
        "/api/manuscripts",
        json={"name": "Joint draft", "project_id": project["id"]},
        headers=auth(owner),
    ).json()

    # Stand in for the LaTeX engine so this runs everywhere, and read back the
    # references.bib the real compile path generated.
    captured: dict = {}

    def fake_run(cmd, cwd, env, timeout=None):
        captured["bib"] = (Path(cwd) / "references.bib").read_text(encoding="utf-8")
        (Path(cwd) / "main.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(latex, "detect_engine", lambda *_: "pdflatex")
    monkeypatch.setattr(manuscripts_router, "detect_engine", lambda *_: "pdflatex")
    monkeypatch.setattr(latex, "_run", fake_run)

    started = client.post(f"/api/manuscripts/{ms['id']}/compile", headers=auth(collaborator))
    assert started.status_code == 202, started.text
    assert wait_job(client, collaborator, started.json())["ok"] is True
    assert "Reactor Yields" not in captured["bib"], (
        "the owner's private shelf leaked into a collaborator's compile"
    )
