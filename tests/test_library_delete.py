from pathlib import Path

from conftest import auth, make_pdf, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def _managed(client: TestClient, token: str) -> dict:
    resp = client.post("/api/libraries", json={"name": "Scratch"}, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_delete_managed_library_removes_everything(
    client: TestClient, admin_token: str, tmp_path: Path
):
    library = _managed(client, admin_token)
    lid = library["id"]
    folder = Path(library["folder_path"])
    source = tmp_path / "a.pdf"
    make_pdf(source, title="A Paper To Lose")
    upload = client.post(
        f"/api/libraries/{lid}/upload",
        files={"files": ("a.pdf", source.read_bytes(), "application/pdf")},
        headers=auth(admin_token),
    )
    assert upload.status_code == 200, upload.text
    paper_id = client.get(f"/api/libraries/{lid}/papers", headers=auth(admin_token)).json()[0]["id"]
    parent = client.post(f"/api/libraries/{lid}/collections", json={"name": "Top"},
                         headers=auth(admin_token)).json()
    client.post(f"/api/libraries/{lid}/collections",
                json={"name": "Inner", "parent_id": parent["id"]}, headers=auth(admin_token))
    client.put(f"/api/papers/{paper_id}/tags", json={"tags": ["x"]}, headers=auth(admin_token))
    project = client.post("/api/projects", json={"name": "P"}, headers=auth(admin_token)).json()
    client.post(f"/api/projects/{project['id']}/papers", json={"paper_id": paper_id},
                headers=auth(admin_token))

    assert client.delete(f"/api/libraries/{lid}", headers=auth(admin_token)).status_code == 204
    assert client.get(f"/api/libraries/{lid}", headers=auth(admin_token)).status_code == 404
    assert client.get(f"/api/papers/{paper_id}", headers=auth(admin_token)).status_code == 404
    assert client.get(f"/api/projects/{project['id']}/papers",
                      headers=auth(admin_token)).json() == []
    assert not folder.exists()
    ids = [x["id"] for x in client.get("/api/libraries", headers=auth(admin_token)).json()]
    assert lid not in ids


def test_delete_library_leaves_a_chosen_folder(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder = tmp_path / "mine"
    folder.mkdir()
    make_pdf(folder / "keep.pdf", title="Keep Me")
    lid = create_library(client, admin_token, folder)
    scan = client.post(f"/api/libraries/{lid}/scan", headers=auth(admin_token)).json()
    wait_job(client, admin_token, scan)
    assert client.delete(f"/api/libraries/{lid}", headers=auth(admin_token)).status_code == 204
    assert (folder / "keep.pdf").exists()


def test_only_an_owner_deletes_and_members_can_be_removed(
    client: TestClient, admin_token: str
):
    lid = _managed(client, admin_token)["id"]
    member_token = create_member(client, admin_token, "ed@example.com")
    client.post(f"/api/libraries/{lid}/members",
                json={"email": "ed@example.com", "role": "editor"}, headers=auth(admin_token))
    assert client.delete(f"/api/libraries/{lid}", headers=auth(member_token)).status_code == 403
    detail = client.get(f"/api/libraries/{lid}", headers=auth(admin_token)).json()
    by_email = {m["user"]["email"]: m["user"]["id"] for m in detail["members"]}

    me = [uid for email, uid in by_email.items() if email != "ed@example.com"][0]
    last = client.delete(f"/api/libraries/{lid}/members/{me}", headers=auth(admin_token))
    assert last.status_code == 400

    gone = client.delete(f"/api/libraries/{lid}/members/{by_email['ed@example.com']}",
                         headers=auth(admin_token))
    assert gone.status_code == 204
    assert client.get(f"/api/libraries/{lid}", headers=auth(member_token)).status_code == 404
