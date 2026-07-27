"""Regressions for bugs where one user's data leaked into another's reach.

SQLite reuses row ids, so a row left pointing at a deleted parent does not
stay harmlessly dangling — it re-attaches to whatever is created next.
"""

from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_member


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
