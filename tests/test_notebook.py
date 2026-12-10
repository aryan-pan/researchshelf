import io
import zipfile
from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def _paper(client, token, library_id, title):
    resp = client.post(
        f"/api/libraries/{library_id}/papers", json={"title": title}, headers=auth(token)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _entry(client, token, **body):
    resp = client.post("/api/notebook", json=body, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _project(client, token, name="Proj"):
    resp = client.post("/api/projects", json={"name": name}, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_private_entry_links_and_backlinks(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    paper_id = _paper(client, admin_token, library_id, "Attention Is All You Need")
    other_id = _paper(client, admin_token, library_id, "BERT")

    entry = _entry(
        client, admin_token, title="Reading log", kind="reading", entry_date="2026-11-30",
        body_md=f"Read [the transformer paper](/papers/{paper_id}/read?page=3) today.\n"
                f"Also [nonexistent](/papers/999999).",
    )
    assert entry["entry_date"] == "2026-11-30"
    assert entry["papers"] == [{"id": paper_id, "title": "Attention Is All You Need"}]
    assert entry["can_edit"] is True and entry["project_id"] is None

    backlinks = client.get(f"/api/papers/{paper_id}/notebook", headers=auth(admin_token)).json()
    assert [e["id"] for e in backlinks] == [entry["id"]]

    patched = client.patch(
        f"/api/notebook/{entry['id']}",
        json={"body_md": f"Switched to [BERT](/papers/{other_id})."},
        headers=auth(admin_token),
    ).json()
    assert [p["id"] for p in patched["papers"]] == [other_id]
    assert client.get(f"/api/papers/{paper_id}/notebook", headers=auth(admin_token)).json() == []

    # Private entries are invisible to everyone else.
    member = create_member(client, admin_token, "nb@lab.org")
    assert client.get(f"/api/notebook/{entry['id']}", headers=auth(member)).status_code == 404
    assert client.get("/api/notebook", headers=auth(member)).json() == []

    # Search finds it; export renders it.
    hits = client.get("/api/search/mine", params={"q": "Switched"}, headers=auth(admin_token))
    assert any(h["kind"] == "notebook" and h["id"] == entry["id"] for h in hits.json())
    md = client.get("/api/notebook/export.md", headers=auth(admin_token)).text
    assert "## 2026-11-30 — Reading log" in md

    assert client.delete(
        f"/api/notebook/{entry['id']}", headers=auth(admin_token)
    ).status_code == 204
    assert client.get("/api/notebook", headers=auth(admin_token)).json() == []


def test_project_entries_shared_with_members(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    paper_id = _paper(client, admin_token, library_id, "Hidden Library Paper")
    project_id = _project(client, admin_token)
    viewer = create_member(client, admin_token, "viewer@lab.org")
    editor = create_member(client, admin_token, "editor@lab.org")
    for email, role in (("viewer@lab.org", "viewer"), ("editor@lab.org", "editor")):
        resp = client.put(
            f"/api/projects/{project_id}/members",
            json={"email": email, "role": role}, headers=auth(admin_token),
        )
        assert resp.status_code == 200, resp.text

    entry = _entry(
        client, admin_token, title="Lab meeting", kind="meeting", project_id=project_id,
        body_md=f"Discussed [this](/papers/{paper_id}).",
    )
    # The viewer can read the entry, but not the title of a paper they
    # couldn't open; once the paper is in the project, they can.
    seen = client.get(f"/api/notebook/{entry['id']}", headers=auth(viewer)).json()
    assert seen["project_name"] == "Proj" and seen["can_edit"] is False
    assert seen["papers"] == []
    client.put(f"/api/projects/{project_id}/papers/{paper_id}", headers=auth(admin_token))
    seen = client.get(f"/api/notebook/{entry['id']}", headers=auth(viewer)).json()
    assert seen["papers"] == [{"id": paper_id, "title": "Hidden Library Paper"}]

    listed = client.get(
        "/api/notebook", params={"project_id": project_id}, headers=auth(viewer)
    ).json()
    assert [e["id"] for e in listed] == [entry["id"]]

    bell = client.get("/api/me/notifications", headers=auth(viewer)).json()
    assert any(
        n["kind"] == "notebook" and n["link"] == f"/notebook?entry={entry['id']}"
        for n in bell["items"]
    )
    assert not any(
        n["kind"] == "notebook"
        for n in client.get("/api/me/notifications", headers=auth(admin_token)).json()["items"]
    )

    # Only the author edits; viewers can't write into the project.
    assert client.patch(
        f"/api/notebook/{entry['id']}", json={"title": "x"}, headers=auth(viewer)
    ).status_code == 403
    assert client.delete(f"/api/notebook/{entry['id']}", headers=auth(viewer)).status_code == 403
    assert client.post(
        "/api/notebook", json={"title": "no", "project_id": project_id}, headers=auth(viewer)
    ).status_code == 403
    ed_entry = _entry(client, editor, title="Ed's experiment", kind="experiment",
                      project_id=project_id)
    # The project owner may delete a member's entry.
    assert client.delete(
        f"/api/notebook/{ed_entry['id']}", headers=auth(admin_token)
    ).status_code == 204

    # Deleting the project makes its entries private to their authors.
    assert client.delete(
        f"/api/projects/{project_id}", headers=auth(admin_token)
    ).status_code == 204
    assert client.get(f"/api/notebook/{entry['id']}", headers=auth(viewer)).status_code == 404
    mine = client.get(f"/api/notebook/{entry['id']}", headers=auth(admin_token)).json()
    assert mine["project_id"] is None


def test_merge_repoints_links_and_export(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    keep = _paper(client, admin_token, library_id, "Same Paper")
    dupe = _paper(client, admin_token, library_id, "Same Paper (copy)")
    entry = _entry(client, admin_token, body_md=f"See [dup](/papers/{dupe}).")
    resp = client.post(
        f"/api/libraries/{library_id}/duplicates/merge",
        json={"keep_id": keep, "merge_ids": [dupe]}, headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    after = client.get(f"/api/notebook/{entry['id']}", headers=auth(admin_token)).json()
    assert after["body_md"] == f"See [dup](/papers/{keep})."
    assert [p["id"] for p in after["papers"]] == [keep]

    job = client.post("/api/me/export", json={}, headers=auth(admin_token)).json()
    report = wait_job(client, admin_token, job)
    assert report["notebook_entries"] == 1
    data = client.get("/api/me/export/file", headers=auth(admin_token)).content
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert f"/papers/{keep}" in zf.read("notebook.md").decode()


def test_deleting_a_paper_drops_its_backlinks(
    client: TestClient, admin_token: str, tmp_path: Path
):
    from researchshelf.models import NotebookPaper

    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    paper_id = _paper(client, admin_token, library_id, "Soon Gone")
    entry = _entry(client, admin_token, title="Log", body_md=f"See [it](/papers/{paper_id}).")
    assert client.delete(f"/api/papers/{paper_id}", headers=auth(admin_token)).status_code == 204
    with client.app.state.sessionmaker() as db:
        assert db.query(NotebookPaper).filter(NotebookPaper.paper_id == paper_id).count() == 0
    # The entry itself stays; it just no longer lists the paper.
    assert client.get(f"/api/notebook/{entry['id']}", headers=auth(admin_token)).json()["papers"] == []
