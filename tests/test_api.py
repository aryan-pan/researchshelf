import shutil
from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient


def create_library(client: TestClient, token: str, folder: Path) -> int:
    """A library holding ``folder``'s files. Only admins may name a server
    folder, so members get a managed folder seeded with a copy."""
    me = client.get("/api/me", headers=auth(token)).json()
    if me["is_admin"]:
        resp = client.post(
            "/api/libraries",
            json={"name": "Lab Library", "folder_path": str(folder)},
            headers=auth(token),
        )
    else:
        resp = client.post("/api/libraries", json={"name": "Lab Library"}, headers=auth(token))
        if resp.status_code == 201 and folder.is_dir():
            shutil.copytree(folder, resp.json()["folder_path"], dirs_exist_ok=True)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def create_member(client: TestClient, admin_token: str, email: str) -> str:
    resp = client.post(
        "/api/users",
        json={"email": email, "name": "Member", "password": "secret123"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    resp = client.post("/api/auth/login", json={"email": email, "password": "secret123"})
    return resp.json()["token"]


def test_registration_closes_after_first_user(client: TestClient, admin_token: str):
    resp = client.post(
        "/api/auth/register",
        json={"email": "second@lab.edu", "name": "Second", "password": "secret123"},
    )
    assert resp.status_code == 403

    me = client.get("/api/me", headers=auth(admin_token)).json()
    assert me["is_admin"] is True


def test_scan_indexes_pdfs_and_is_idempotent(
    client: TestClient, admin_token: str, library_dir: Path
):
    make_pdf(library_dir / "attention.pdf", title="Attention Is All You Need",
             author="Vaswani; Shazeer")
    make_pdf(library_dir / "nested" / "untitled.pdf")
    make_pdf(library_dir / "SHOUTY.PDF", title="Uppercase Extension")
    library_id = create_library(client, admin_token, library_dir)

    report = scan(client, admin_token, library_id)
    assert report == {"added": 3, "skipped": 0, "errors": []}

    report = scan(client, admin_token, library_id)
    assert report["added"] == 0 and report["skipped"] == 3

    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    assert len(papers) == 3
    titles = {p["title"] for p in papers}
    assert "Attention Is All You Need" in titles
    assert "untitled" in titles  # falls back to file stem
    assert "Uppercase Extension" in titles
    nested = next(p for p in papers if p["title"] == "untitled")
    assert "\\" not in nested["file_path"]  # stored POSIX-style on every platform
    by_title = {p["title"]: p for p in papers}
    assert by_title["Attention Is All You Need"]["authors"] == ["Vaswani", "Shazeer"]

    found = client.get(
        f"/api/libraries/{library_id}/papers", params={"q": "attention"},
        headers=auth(admin_token),
    ).json()
    assert len(found) == 1


def test_shared_library_roles(client: TestClient, admin_token: str, library_dir: Path):
    make_pdf(library_dir / "paper.pdf", title="Shared Paper")
    library_id = create_library(client, admin_token, library_dir)
    viewer_token = create_member(client, admin_token, "viewer@lab.edu")

    # Not a member yet: library is invisible.
    assert client.get("/api/libraries", headers=auth(viewer_token)).json() == []
    resp = client.get(f"/api/libraries/{library_id}", headers=auth(viewer_token))
    assert resp.status_code == 404

    resp = client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 204

    libs = client.get("/api/libraries", headers=auth(viewer_token)).json()
    assert [lib["id"] for lib in libs] == [library_id]
    assert libs[0]["my_role"] == "viewer"

    # Viewers can read but not scan or edit.
    resp = client.post(f"/api/libraries/{library_id}/scan", headers=auth(viewer_token))
    assert resp.status_code == 403
    scan(client, admin_token, library_id)
    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(viewer_token)
    ).json()
    assert len(papers) == 1
    resp = client.patch(
        f"/api/papers/{papers[0]['id']}", json={"year": 2024}, headers=auth(viewer_token)
    )
    assert resp.status_code == 403

    # Viewers cannot manage members.
    resp = client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "viewer@lab.edu", "role": "owner"},
        headers=auth(viewer_token),
    )
    assert resp.status_code == 403


def test_paper_file_metadata_and_reading_state(
    client: TestClient, admin_token: str, library_dir: Path
):
    make_pdf(library_dir / "paper.pdf", title="Deep Learning")
    library_id = create_library(client, admin_token, library_dir)
    scan(client, admin_token, library_id)
    paper = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]

    resp = client.get(f"/api/papers/{paper['id']}/file", headers=auth(admin_token))
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")

    resp = client.patch(
        f"/api/papers/{paper['id']}",
        json={"year": 2016, "authors": ["Goodfellow", "Bengio", "Courville"]},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["year"] == 2016
    assert resp.json()["metadata_source"] == "manual"

    resp = client.put(
        f"/api/papers/{paper['id']}/reading-state",
        json={"status": "reading", "page": 42},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200
    state = client.get(
        f"/api/papers/{paper['id']}/reading-state", headers=auth(admin_token)
    ).json()
    assert state["status"] == "reading" and state["page"] == 42


def test_bibtex_export(client: TestClient, admin_token: str, library_dir: Path):
    make_pdf(library_dir / "paper.pdf", title="Deep Residual Learning",
             author="He; Zhang")
    library_id = create_library(client, admin_token, library_dir)
    scan(client, admin_token, library_id)
    paper = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]
    client.patch(
        f"/api/papers/{paper['id']}", json={"year": 2016}, headers=auth(admin_token)
    )

    resp = client.get(f"/api/libraries/{library_id}/export.bib", headers=auth(admin_token))
    assert resp.status_code == 200
    body = resp.text
    assert "@article{he2016deep," in body
    assert "title = {Deep Residual Learning}" in body
    assert "author = {He and Zhang}" in body


def test_auth_required(client: TestClient):
    assert client.get("/api/libraries").status_code == 401
    assert client.get("/api/me", headers=auth("bogus")).status_code == 401


def test_unknown_api_path_is_404_json_not_the_spa(client: TestClient, admin_token: str):
    """An unmatched /api/* path must not fall through to index.html: a 200
    HTML response hides typos from clients and lets 'can this token reach
    endpoint X?' tests pass without ever calling X."""
    resp = client.get("/api/does-not-exist", headers=auth(admin_token))
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith("application/json")
    # Real pages still resolve to the SPA when it is built.
    assert client.get("/libraries/1").status_code in (200, 404)


def test_search_mine_limit_is_per_kind_and_capped(client: TestClient, admin_token: str):
    library = client.post("/api/libraries", json={"name": "L"}, headers=auth(admin_token)).json()
    for n in range(9):
        client.post(f"/api/libraries/{library['id']}/papers",
                    json={"title": f"Graphene study {n}"}, headers=auth(admin_token))
    short = client.get("/api/search/mine", params={"q": "graphene"}, headers=auth(admin_token))
    assert len(short.json()) == 6
    full = client.get("/api/search/mine", params={"q": "graphene", "limit": 500},
                      headers=auth(admin_token))
    assert len(full.json()) == 9
