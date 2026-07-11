from pathlib import Path

from fastapi.testclient import TestClient

from conftest import auth


def test_library_default_managed_folder(client: TestClient, admin_token: str):
    library = client.post(
        "/api/libraries", json={"name": "My Papers!"}, headers=auth(admin_token)
    ).json()
    folder = Path(library["folder_path"])
    assert folder.is_dir()
    assert folder.parent.name == "libraries"
    assert folder.name == "my-papers"

    # Same name again gets a distinct managed folder.
    second = client.post(
        "/api/libraries", json={"name": "My Papers!"}, headers=auth(admin_token)
    ).json()
    assert second["folder_path"] != library["folder_path"]


def test_missing_folder_prompts_then_creates(
    client: TestClient, admin_token: str, tmp_path: Path
):
    target = tmp_path / "does-not-exist" / "papers"
    resp = client.post(
        "/api/libraries",
        json={"name": "Lib", "folder_path": str(target)},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422
    assert resp.json()["detail"].startswith("FOLDER_MISSING: ")
    assert not target.exists()

    resp = client.post(
        "/api/libraries",
        json={"name": "Lib", "folder_path": str(target), "create_folder": True},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201
    assert target.is_dir()


def test_patch_library_name_and_folder(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder_a = tmp_path / "a"
    folder_a.mkdir()
    library = client.post(
        "/api/libraries",
        json={"name": "Old", "folder_path": str(folder_a)},
        headers=auth(admin_token),
    ).json()

    folder_b = tmp_path / "b"
    resp = client.patch(
        f"/api/libraries/{library['id']}",
        json={"name": "New", "folder_path": str(folder_b)},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422  # missing folder → prompt

    updated = client.patch(
        f"/api/libraries/{library['id']}",
        json={"name": "New", "folder_path": str(folder_b), "create_folder": True},
        headers=auth(admin_token),
    ).json()
    assert updated["name"] == "New"
    assert updated["folder_path"] == str(folder_b.resolve())
    assert folder_b.is_dir()


def test_user_admin_management(client: TestClient, admin_token: str):
    client.post(
        "/api/users",
        json={"email": "m@lab.edu", "name": "Member", "password": "secret123"},
        headers=auth(admin_token),
    )
    users = client.get("/api/users", headers=auth(admin_token)).json()
    member = next(u for u in users if u["email"] == "m@lab.edu")
    admin = next(u for u in users if u["is_admin"])

    # Promote, then password reset works for login.
    promoted = client.patch(
        f"/api/users/{member['id']}",
        json={"is_admin": True, "password": "newpassword1"},
        headers=auth(admin_token),
    ).json()
    assert promoted["is_admin"] is True
    resp = client.post(
        "/api/auth/login", json={"email": "m@lab.edu", "password": "newpassword1"}
    )
    assert resp.status_code == 200

    # Admins cannot demote themselves.
    resp = client.patch(
        f"/api/users/{admin['id']}", json={"is_admin": False}, headers=auth(admin_token)
    )
    assert resp.status_code == 400

    # Non-admins get no user management.
    member_token = resp = client.post(
        "/api/auth/login", json={"email": "m@lab.edu", "password": "newpassword1"}
    ).json()["token"]
    client.patch(
        f"/api/users/{member['id']}", json={"is_admin": False}, headers=auth(admin_token)
    )
    resp = client.get("/api/users", headers=auth(member_token))
    assert resp.status_code == 403


def test_api_keys_authenticate_until_revoked(client: TestClient, admin_token: str):
    created = client.post(
        "/api/keys", json={"name": "claude-agent"}, headers=auth(admin_token)
    ).json()
    assert created["name"] == "claude-agent"
    assert created["token"]

    # The key works as a bearer token.
    me = client.get("/api/me", headers=auth(created["token"]))
    assert me.status_code == 200

    listed = client.get("/api/keys", headers=auth(admin_token)).json()
    assert [k["name"] for k in listed] == ["claude-agent"]
    assert "token" not in listed[0]

    assert (
        client.delete(f"/api/keys/{created['id']}", headers=auth(admin_token)).status_code
        == 204
    )
    assert client.get("/api/me", headers=auth(created["token"])).status_code == 401


def test_job_visibility_requires_library_access(
    client: TestClient, admin_token: str, library_dir: Path
):
    from test_api import create_library, create_member

    library_id = create_library(client, admin_token, library_dir)
    job = client.post(
        f"/api/libraries/{library_id}/scan", headers=auth(admin_token)
    ).json()

    outsider = create_member(client, admin_token, "out@lab.edu")
    resp = client.get(f"/api/jobs/{job['id']}", headers=auth(outsider))
    assert resp.status_code == 404
    assert (
        client.get(f"/api/jobs/{job['id']}", headers=auth(admin_token)).status_code == 200
    )
