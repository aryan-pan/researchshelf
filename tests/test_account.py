from datetime import datetime, timedelta, timezone

from conftest import auth
from fastapi.testclient import TestClient

from researchshelf import sessions
from researchshelf.models import AuthToken
from researchshelf.security import hash_token

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _create_user(client: TestClient, admin_token: str, email="bo@lab.edu", password="secret123"):
    resp = client.post(
        "/api/users",
        json={"email": email, "name": "Bo", "password": password},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _login(client: TestClient, email="bo@lab.edu", password="secret123", ua=None) -> str:
    headers = {"User-Agent": ua} if ua else {}
    resp = client.post(
        "/api/auth/login", json={"email": email, "password": password}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _api_key(client: TestClient, token: str) -> str:
    resp = client.post("/api/keys", json={"name": "agent"}, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()["token"]


def test_change_display_name_without_password(client: TestClient, admin_token: str):
    resp = client.patch("/api/me", json={"name": "Dr. Admin"}, headers=auth(admin_token))
    assert resp.status_code == 200
    assert resp.json()["name"] == "Dr. Admin"
    assert client.get("/api/me", headers=auth(admin_token)).json()["name"] == "Dr. Admin"
    for blank in ("", "   "):
        resp = client.patch("/api/me", json={"name": blank}, headers=auth(admin_token))
        assert resp.status_code == 422


def test_change_email_requires_current_password(client: TestClient, admin_token: str):
    resp = client.patch("/api/me", json={"email": "pi@lab.edu"}, headers=auth(admin_token))
    assert resp.status_code == 403
    resp = client.patch(
        "/api/me",
        json={"email": "pi@lab.edu", "current_password": "wrong-pass"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 403
    resp = client.patch(
        "/api/me",
        json={"email": "pi@lab.edu", "current_password": "secret123"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["email"] == "pi@lab.edu"
    # Signs in under the new address only.
    _login(client, "pi@lab.edu")
    old = client.post(
        "/api/auth/login", json={"email": "admin@lab.edu", "password": "secret123"}
    )
    assert old.status_code == 401


def test_email_must_stay_unique(client: TestClient, admin_token: str):
    _create_user(client, admin_token)
    for taken in ("bo@lab.edu", "BO@lab.edu"):
        resp = client.patch(
            "/api/me",
            json={"email": taken, "current_password": "secret123"},
            headers=auth(admin_token),
        )
        assert resp.status_code == 409, taken
    assert client.get("/api/me", headers=auth(admin_token)).json()["email"] == "admin@lab.edu"
    resp = client.patch(
        "/api/me", json={"email": "not-an-email", "current_password": "secret123"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422


def test_email_clash_is_not_revealed_without_the_password(client: TestClient, admin_token: str):
    _create_user(client, admin_token)
    taken = client.patch(
        "/api/me", json={"email": "bo@lab.edu", "current_password": "nope-nope"},
        headers=auth(admin_token),
    )
    free = client.patch(
        "/api/me", json={"email": "free@lab.edu", "current_password": "nope-nope"},
        headers=auth(admin_token),
    )
    assert taken.status_code == free.status_code == 403
    assert taken.json() == free.json()


def test_change_password_requires_current_and_strength(client: TestClient, admin_token: str):
    resp = client.post(
        "/api/me/password",
        json={"current_password": "wrong-pass", "new_password": "brandnew123"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 403
    resp = client.post(
        "/api/me/password",
        json={"current_password": "secret123", "new_password": "short"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422
    resp = client.post(
        "/api/me/password",
        json={"current_password": "secret123", "new_password": "brandnew123"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200
    _login(client, "admin@lab.edu", "brandnew123")
    old = client.post(
        "/api/auth/login", json={"email": "admin@lab.edu", "password": "secret123"}
    )
    assert old.status_code == 401


def test_password_change_ends_other_sessions_only(client: TestClient, admin_token: str):
    _create_user(client, admin_token)
    here = _login(client)
    laptop = _login(client)
    phone = _login(client)
    key = _api_key(client, here)
    admin_before = client.get("/api/me", headers=auth(admin_token))

    resp = client.post(
        "/api/me/password",
        json={"current_password": "secret123", "new_password": "brandnew123"},
        headers=auth(here),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["other_sessions_ended"] == 2
    assert "signed out" in body["detail"]

    assert client.get("/api/me", headers=auth(here)).status_code == 200
    assert client.get("/api/me", headers=auth(laptop)).status_code == 401
    assert client.get("/api/me", headers=auth(phone)).status_code == 401
    assert client.get("/api/me", headers=auth(key)).status_code == 200
    # Another user's sessions are untouched.
    assert admin_before.status_code == 200
    assert client.get("/api/me", headers=auth(admin_token)).status_code == 200


def test_session_list_marks_current_and_labels_client(client: TestClient, admin_token: str):
    _create_user(client, admin_token)
    browser = _login(client, ua=BROWSER_UA)
    script = _login(client, ua="python-httpx/0.28")
    _api_key(client, browser)

    listing = client.get("/api/me/sessions", headers=auth(browser))
    assert listing.status_code == 200
    rows = listing.json()
    assert len(rows) == 2  # API keys are not sessions
    current = [r for r in rows if r["current"]]
    assert len(current) == 1
    assert current[0]["client"] == "Chrome on Linux"
    other = next(r for r in rows if not r["current"])
    assert other["client"] == "Python script"
    for row in rows:
        assert row["created_at"] and row["last_used_at"] and row["expires_at"]
        assert set(row) == {
            "id", "current", "client", "user_agent", "created_at", "last_used_at", "expires_at"
        }
    # Seen from the other session, "current" moves.
    seen = client.get("/api/me/sessions", headers=auth(script)).json()
    assert next(r for r in seen if r["current"])["id"] == other["id"]
    # Sessions are per user.
    admin_rows = client.get("/api/me/sessions", headers=auth(admin_token)).json()
    assert {r["id"] for r in admin_rows}.isdisjoint({r["id"] for r in rows})


def test_revoke_one_session(client: TestClient, admin_token: str):
    _create_user(client, admin_token)
    here = _login(client)
    other = _login(client)
    rows = client.get("/api/me/sessions", headers=auth(here)).json()
    other_id = next(r["id"] for r in rows if not r["current"])

    # Someone else's session reads as missing.
    assert client.delete(
        f"/api/me/sessions/{other_id}", headers=auth(admin_token)
    ).status_code == 404
    assert client.delete(f"/api/me/sessions/{other_id}", headers=auth(here)).status_code == 204
    assert client.get("/api/me", headers=auth(other)).status_code == 401
    assert client.get("/api/me", headers=auth(here)).status_code == 200
    assert client.delete(f"/api/me/sessions/{other_id}", headers=auth(here)).status_code == 404

    # Revoking the current session signs this client out.
    current_id = client.get("/api/me/sessions", headers=auth(here)).json()[0]["id"]
    assert client.delete(f"/api/me/sessions/{current_id}", headers=auth(here)).status_code == 204
    assert client.get("/api/me", headers=auth(here)).status_code == 401


def test_sign_out_everywhere_else(client: TestClient, admin_token: str):
    _create_user(client, admin_token)
    here = _login(client)
    others = [_login(client) for _ in range(3)]
    key = _api_key(client, here)
    resp = client.post("/api/me/sessions/revoke-others", headers=auth(here))
    assert resp.status_code == 200
    assert resp.json() == {"ended": 3}
    assert all(client.get("/api/me", headers=auth(t)).status_code == 401 for t in others)
    assert client.get("/api/me", headers=auth(here)).status_code == 200
    assert client.get("/api/me", headers=auth(key)).status_code == 200
    assert len(client.get("/api/me/sessions", headers=auth(here)).json()) == 1
    assert client.get("/api/keys", headers=auth(here)).json()[0]["name"] == "agent"


def test_sign_out_everywhere_from_an_api_key_keeps_the_key(
    client: TestClient, admin_token: str
):
    _create_user(client, admin_token)
    session = _login(client)
    key = _api_key(client, session)
    resp = client.post("/api/me/sessions/revoke-others", headers=auth(key))
    assert resp.json() == {"ended": 1}
    assert client.get("/api/me", headers=auth(session)).status_code == 401
    assert client.get("/api/me", headers=auth(key)).status_code == 200


def test_admin_password_reset_ends_that_users_sessions(client: TestClient, admin_token: str):
    bo = _create_user(client, admin_token)
    first, second = _login(client), _login(client)
    key = _api_key(client, first)
    resp = client.patch(
        f"/api/users/{bo['id']}", json={"password": "resetpass1"}, headers=auth(admin_token)
    )
    assert resp.status_code == 200
    assert client.get("/api/me", headers=auth(first)).status_code == 401
    assert client.get("/api/me", headers=auth(second)).status_code == 401
    assert client.get("/api/me", headers=auth(key)).status_code == 200
    assert client.get("/api/me", headers=auth(admin_token)).status_code == 200
    _login(client, password="resetpass1")


def test_admin_resetting_own_password_keeps_their_session(client: TestClient, admin_token: str):
    other = _login(client, "admin@lab.edu")
    resp = client.patch("/api/users/1", json={"password": "resetpass1"}, headers=auth(admin_token))
    assert resp.status_code == 200
    assert client.get("/api/me", headers=auth(admin_token)).status_code == 200
    assert client.get("/api/me", headers=auth(other)).status_code == 401


def test_login_does_not_reveal_whether_an_email_exists(client: TestClient, admin_token: str):
    wrong_password = client.post(
        "/api/auth/login", json={"email": "admin@lab.edu", "password": "not-it-123"}
    )
    unknown_email = client.post(
        "/api/auth/login", json={"email": "ghost@lab.edu", "password": "not-it-123"}
    )
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_repeated_login_failures_are_throttled(client: TestClient, admin_token: str):
    for _ in range(5):
        resp = client.post(
            "/api/auth/login", json={"email": "admin@lab.edu", "password": "guess-guess"}
        )
        assert resp.status_code == 401
    locked = client.post(
        "/api/auth/login", json={"email": "admin@lab.edu", "password": "secret123"}
    )
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) > 0
    # Unknown emails lock out exactly the same way.
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "ghost@lab.edu", "password": "guess-guess"})
    ghost = client.post(
        "/api/auth/login", json={"email": "ghost@lab.edu", "password": "guess-guess"}
    )
    assert ghost.status_code == 429
    # The existing session keeps working.
    assert client.get("/api/me", headers=auth(admin_token)).status_code == 200


def test_repeated_current_password_failures_are_throttled(client: TestClient, admin_token: str):
    for _ in range(5):
        resp = client.post(
            "/api/me/password",
            json={"current_password": "guess-guess", "new_password": "brandnew123"},
            headers=auth(admin_token),
        )
        assert resp.status_code == 403
    resp = client.post(
        "/api/me/password",
        json={"current_password": "secret123", "new_password": "brandnew123"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 429
    resp = client.patch(
        "/api/me", json={"email": "x@lab.edu", "current_password": "secret123"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 429


def test_last_used_is_tracked_and_expired_sessions_drop(client: TestClient, admin_token: str):
    from researchshelf.models import SessionInfo

    _create_user(client, admin_token)
    here = _login(client)
    stale = _login(client)
    long_ago = datetime(2020, 1, 1)
    with client.app.state.sessionmaker() as db:
        db.get(AuthToken, hash_token(stale)).expires_at = (
            datetime.now(timezone.utc) - timedelta(minutes=1)
        )
        db.query(SessionInfo).filter(SessionInfo.token_hash == hash_token(here)).update(
            {"last_used_at": long_ago}
        )
        db.commit()
    rows = client.get("/api/me/sessions", headers=auth(here)).json()
    assert len(rows) == 1 and rows[0]["current"]
    assert datetime.fromisoformat(rows[0]["last_used_at"]).year > 2020
    assert client.get("/api/me", headers=auth(stale)).status_code == 401


def test_sessions_predating_tracking_are_listed(client: TestClient, admin_token: str):
    from researchshelf.models import SessionInfo

    _create_user(client, admin_token)
    here = _login(client)
    legacy = _login(client)
    with client.app.state.sessionmaker() as db:
        db.query(SessionInfo).delete()
        db.commit()
    rows = client.get("/api/me/sessions", headers=auth(here)).json()
    assert len(rows) == 2
    current = next(r for r in rows if r["current"])
    assert current["last_used_at"] is not None
    other = next(r for r in rows if not r["current"])
    assert other["created_at"] is None and other["client"] == "Unknown client"
    assert client.delete(f"/api/me/sessions/{other['id']}", headers=auth(here)).status_code == 204
    assert client.get("/api/me", headers=auth(legacy)).status_code == 401


def test_session_ttl_falls_back_to_config(client: TestClient, admin_token: str):
    with client.app.state.sessionmaker() as db:
        assert sessions.session_ttl_days(db, client.app.state.settings) == 30
    rows = client.get("/api/me/sessions", headers=auth(admin_token)).json()
    expires = datetime.fromisoformat(rows[0]["expires_at"])
    assert timedelta(days=29) < expires - datetime.now(timezone.utc) <= timedelta(days=30)


def test_client_labels():
    assert sessions.client_label("") == "Unknown client"
    assert sessions.client_label(BROWSER_UA) == "Chrome on Linux"
    assert sessions.client_label(
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.5 Safari/605.1.15"
    ) == "Safari on macOS"
    assert sessions.client_label(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
    ) == "Firefox on Windows"
    assert sessions.client_label(
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
    ) == "Safari on iOS"
    assert sessions.client_label("curl/8.5.0") == "curl"


def test_logout_ends_only_this_session(client: TestClient, admin_token: str):
    _create_user(client, admin_token)
    here, other = _login(client), _login(client)
    key = _api_key(client, here)
    assert client.post("/api/auth/logout", headers=auth(here)).status_code == 204
    assert client.get("/api/me", headers=auth(here)).status_code == 401
    assert client.get("/api/me", headers=auth(other)).status_code == 200
    assert client.post("/api/auth/logout", headers=auth(key)).status_code == 204
    assert client.get("/api/me", headers=auth(key)).status_code == 200


def test_people_lists_accounts_to_add_unless_the_directory_is_off(
    client: TestClient, admin_token: str
):
    from test_api import create_member

    alice = create_member(client, admin_token, "alice@lab.edu")
    create_member(client, admin_token, "bob@lab.edu")
    emails = [p["email"] for p in client.get("/api/me/people", headers=auth(alice)).json()]
    assert "bob@lab.edu" in emails and "alice@lab.edu" not in emails

    client.put("/api/server-settings", json={"member_directory": False}, headers=auth(admin_token))
    assert client.get("/api/me/people", headers=auth(alice)).json() == []
    library = client.post("/api/libraries", json={"name": "Shared"}, headers=auth(admin_token))
    client.post(
        f"/api/libraries/{library.json()['id']}/members",
        json={"email": "alice@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    emails = [p["email"] for p in client.get("/api/me/people", headers=auth(alice)).json()]
    assert emails == ["admin@lab.edu"]
    admin_view = [p["email"] for p in client.get("/api/me/people", headers=auth(admin_token)).json()]
    assert {"alice@lab.edu", "bob@lab.edu"} <= set(admin_view)
