from pathlib import Path

from fastapi.testclient import TestClient

from conftest import auth, make_pdf
from test_api import create_library, create_member


def seed_library(client: TestClient, token: str, folder: Path, titles: list[str]) -> list[dict]:
    for i, title in enumerate(titles):
        make_pdf(folder / f"paper{i}.pdf", title=title, author="Doe")
    library_id = create_library(client, token, folder)
    client.post(f"/api/libraries/{library_id}/scan", headers=auth(token))
    return client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()


def test_setup_status_flips_after_first_user(client: TestClient):
    assert client.get("/api/auth/status").json() == {"setup_required": True}
    client.post(
        "/api/auth/register",
        json={"email": "a@lab.edu", "name": "A", "password": "secret123"},
    )
    assert client.get("/api/auth/status").json() == {"setup_required": False}


def test_paper_list_includes_reading_state_and_filters(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta", "Gamma"])
    library_id = papers[0]["library_id"]
    assert all(p["reading_status"] == "unread" for p in papers)

    beta = next(p for p in papers if p["title"] == "Beta")
    client.put(
        f"/api/papers/{beta['id']}/reading-state",
        json={"status": "reading", "page": 3},
        headers=auth(admin_token),
    )

    reading = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"status": "reading"},
        headers=auth(admin_token),
    ).json()
    assert [p["title"] for p in reading] == ["Beta"]
    assert reading[0]["reading_page"] == 3

    unread = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"status": "unread"},
        headers=auth(admin_token),
    ).json()
    assert {p["title"] for p in unread} == {"Alpha", "Gamma"}


def test_continue_reading_across_libraries(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder = tmp_path / "lib1"
    folder.mkdir()
    papers = seed_library(client, admin_token, folder, ["Paper One"])
    client.put(
        f"/api/papers/{papers[0]['id']}/reading-state",
        json={"status": "reading", "page": 7},
        headers=auth(admin_token),
    )

    items = client.get("/api/me/reading", headers=auth(admin_token)).json()
    assert len(items) == 1
    assert items[0]["paper"]["title"] == "Paper One"
    assert items[0]["page"] == 7
    assert items[0]["library_name"] == "Lab Library"

    client.put(
        f"/api/papers/{papers[0]['id']}/reading-state",
        json={"status": "read", "page": 7},
        headers=auth(admin_token),
    )
    assert client.get("/api/me/reading", headers=auth(admin_token)).json() == []


def test_notes_are_private_and_export_as_review(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Neural ODEs"])
    paper = papers[0]
    library_id = paper["library_id"]
    client.patch(
        f"/api/papers/{paper['id']}", json={"year": 2018}, headers=auth(admin_token)
    )

    assert (
        client.get(f"/api/papers/{paper['id']}/note", headers=auth(admin_token)).json()
        is None
    )
    resp = client.put(
        f"/api/papers/{paper['id']}/note",
        json={"content_md": "Key idea: continuous-depth models."},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200

    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    assert papers[0]["has_note"] is True

    export = client.get(
        f"/api/libraries/{library_id}/notes/export.md", headers=auth(admin_token)
    ).text
    assert "## Neural ODEs (2018)" in export
    assert "continuous-depth models" in export

    # Another member sees neither the note nor its flag.
    viewer_token = create_member(client, admin_token, "viewer@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    assert (
        client.get(f"/api/papers/{paper['id']}/note", headers=auth(viewer_token)).json()
        is None
    )
    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(viewer_token)
    ).json()
    assert papers[0]["has_note"] is False
    export = client.get(
        f"/api/libraries/{library_id}/notes/export.md", headers=auth(viewer_token)
    ).text
    assert "continuous-depth" not in export


def test_activity_feed(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta"])
    library_id = papers[0]["library_id"]
    client.put(
        f"/api/papers/{papers[0]['id']}/reading-state",
        json={"status": "read", "page": 12},
        headers=auth(admin_token),
    )

    events = client.get(
        f"/api/libraries/{library_id}/activity", headers=auth(admin_token)
    ).json()
    types = [e["type"] for e in events]
    assert types.count("added") == 2
    read_event = next(e for e in events if e["type"] == "read")
    assert read_event["user_name"] == "Admin"
    assert read_event["paper_title"] == papers[0]["title"]


def test_per_paper_bibtex(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Sparse Attention"])
    resp = client.get(
        f"/api/papers/{papers[0]['id']}/export.bib", headers=auth(admin_token)
    )
    assert resp.status_code == 200
    assert "title = {Sparse Attention}" in resp.text
