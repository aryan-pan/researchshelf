from conftest import auth
from fastapi.testclient import TestClient


def test_prefs_roundtrip_and_validation(client: TestClient, admin_token: str):
    prefs = client.get("/api/me/prefs", headers=auth(admin_token)).json()
    assert prefs == {
        "theme": "auto",
        "accent": "indigo",
        "density": "comfortable",
        "default_library_view": "list",
    }

    updated = client.put(
        "/api/me/prefs",
        json={"theme": "dark", "accent": "teal", "density": "compact",
              "default_library_view": "graph"},
        headers=auth(admin_token),
    ).json()
    assert updated["accent"] == "teal"
    assert client.get("/api/me/prefs", headers=auth(admin_token)).json() == updated

    resp = client.put(
        "/api/me/prefs",
        json={"theme": "hotpink", "accent": "indigo", "density": "comfortable",
              "default_library_view": "list"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422


def test_server_settings_and_open_registration(client: TestClient, admin_token: str):
    status = client.get("/api/auth/status").json()
    assert status["server_name"] == "ResearchShelf"
    assert status["registration_open"] is False

    # Closed by default: second registration rejected.
    resp = client.post(
        "/api/auth/register",
        json={"email": "walkin@lab.edu", "name": "Walk In", "password": "secret123"},
    )
    assert resp.status_code == 403

    settings = client.put(
        "/api/server-settings",
        json={"server_name": "Atkinson Lab", "registration_open": "1",
              "crossref_enabled": "0", "discovery_enabled": "0"},
        headers=auth(admin_token),
    ).json()
    assert settings["server_name"] == "Atkinson Lab"

    status = client.get("/api/auth/status").json()
    assert status["server_name"] == "Atkinson Lab"
    assert status["registration_open"] is True

    # Open registration creates a non-admin account.
    resp = client.post(
        "/api/auth/register",
        json={"email": "walkin@lab.edu", "name": "Walk In", "password": "secret123"},
    )
    assert resp.status_code == 201
    assert resp.json()["is_admin"] is False


def test_partial_settings_update_keeps_other_keys(client: TestClient, admin_token: str):
    client.put(
        "/api/server-settings",
        json={"server_name": "Atkinson Lab"},
        headers=auth(admin_token),
    )
    settings = client.put(
        "/api/server-settings",
        json={"contact_email": "pi@lab.edu"},
        headers=auth(admin_token),
    ).json()
    assert settings["server_name"] == "Atkinson Lab"
    assert settings["contact_email"] == "pi@lab.edu"


def test_server_settings_require_admin(client: TestClient, admin_token: str):
    client.post(
        "/api/users",
        json={"email": "m@lab.edu", "name": "M", "password": "secret123"},
        headers=auth(admin_token),
    )
    member = client.post(
        "/api/auth/login", json={"email": "m@lab.edu", "password": "secret123"}
    ).json()["token"]
    assert client.get("/api/server-settings", headers=auth(member)).status_code == 403
    assert client.get("/api/server-info", headers=auth(member)).status_code == 403
    assert client.get("/api/jobs", headers=auth(member)).status_code == 403


def test_server_info_and_job_history(client: TestClient, admin_token: str, tmp_path):
    info = client.get("/api/server-info", headers=auth(admin_token)).json()
    assert info["users"] == 1
    assert info["database_bytes"] > 0
    assert "Python" in info["platform"]

    folder = tmp_path / "lib"
    folder.mkdir()
    library = client.post(
        "/api/libraries",
        json={"name": "L", "folder_path": str(folder)},
        headers=auth(admin_token),
    ).json()
    client.post(f"/api/libraries/{library['id']}/scan", headers=auth(admin_token))

    jobs = client.get("/api/jobs", headers=auth(admin_token)).json()
    assert len(jobs) == 1
    assert jobs[0]["kind"] == "scan"


def test_discovery_toggle_gates_refresh(client: TestClient, admin_token: str, monkeypatch):
    from researchshelf import discovery

    monkeypatch.setattr(
        discovery, "fetch_arxiv",
        lambda keywords, **kw: [{"title": "X", "authors": [], "year": 2026, "venue": "arXiv",
                                 "doi": None, "arxiv_id": "2601.00001", "abstract": None,
                                 "url": None, "source": "arxiv", "reason": ""}],
    )
    project = client.post(
        "/api/projects",
        json={"name": "P", "keywords": "attention"},
        headers=auth(admin_token),
    ).json()

    client.put(
        "/api/server-settings",
        json={"server_name": "", "registration_open": "0",
              "crossref_enabled": "", "discovery_enabled": "0"},
        headers=auth(admin_token),
    )
    result = client.post(
        f"/api/projects/{project['id']}/refresh", headers=auth(admin_token)
    ).json()
    assert result == {"added": 0, "duplicates": 0}

    client.put(
        "/api/server-settings",
        json={"server_name": "", "registration_open": "0",
              "crossref_enabled": "", "discovery_enabled": "1"},
        headers=auth(admin_token),
    )
    result = client.post(
        f"/api/projects/{project['id']}/refresh", headers=auth(admin_token)
    ).json()
    assert result["added"] == 1
