from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_member


def _users(client: TestClient, token: str) -> dict:
    return {u["email"]: u for u in client.get("/api/users", headers=auth(token)).json()}


def test_deactivated_account_is_locked_out_and_keeps_its_work(
    client: TestClient, admin_token: str
):
    member = create_member(client, admin_token, "ed@example.com")
    project = client.post("/api/projects", json={"name": "Ed's"}, headers=auth(member)).json()
    key = client.post("/api/keys", json={"name": "agent"}, headers=auth(member)).json()["token"]
    ed = _users(client, admin_token)["ed@example.com"]
    assert ed["active"] is True

    off = client.patch(f"/api/users/{ed['id']}", json={"active": False}, headers=auth(admin_token))
    assert off.status_code == 200 and off.json()["active"] is False
    assert client.get("/api/me", headers=auth(member)).status_code == 401
    assert client.get("/api/me", headers=auth(key)).status_code == 401
    login = client.post("/api/auth/login",
                        json={"email": "ed@example.com", "password": "secret123"})
    assert login.status_code == 403
    people = client.get("/api/me/people", headers=auth(admin_token)).json()
    assert "ed@example.com" not in [p["email"] for p in people]

    on = client.patch(f"/api/users/{ed['id']}", json={"active": True}, headers=auth(admin_token))
    assert on.json()["active"] is True
    login = client.post("/api/auth/login",
                        json={"email": "ed@example.com", "password": "secret123"})
    assert login.status_code == 200
    again = login.json()["token"]
    assert client.get(f"/api/projects/{project['id']}", headers=auth(again)).status_code == 200
    assert client.get("/api/me", headers=auth(key)).status_code == 200


def test_an_admin_cannot_deactivate_themselves(client: TestClient, admin_token: str):
    me = client.get("/api/me", headers=auth(admin_token)).json()
    resp = client.patch(f"/api/users/{me['id']}", json={"active": False},
                        headers=auth(admin_token))
    assert resp.status_code == 400
