from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import auth, make_pdf, refresh_inbox, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member

from researchshelf import discovery, integrity, notify
from researchshelf.models import Notification, NotificationChannel


def _arxiv(arxiv_id: str, title: str = "") -> dict:
    return {
        "title": title or f"Paper {arxiv_id}", "authors": [], "year": 2026, "venue": "arXiv",
        "doi": None, "arxiv_id": arxiv_id, "abstract": None, "url": None,
        "source": "arxiv", "reason": "",
    }


def _inbox(client: TestClient, token: str) -> dict:
    resp = client.get("/api/me/notifications", headers=auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _shared_project(client: TestClient, admin_token: str) -> tuple[dict, str]:
    project = client.post(
        "/api/projects", json={"name": "Attention", "keywords": "attention"},
        headers=auth(admin_token),
    ).json()
    mira = create_member(client, admin_token, "mira@lab.edu")
    client.put(
        f"/api/projects/{project['id']}/members",
        json={"email": "mira@lab.edu", "role": "editor"},
        headers=auth(admin_token),
    )
    return project, mira


def _seed_paper(client: TestClient, token: str, folder: Path) -> dict:
    make_pdf(folder / "paper.pdf", title="Shared Paper")
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    return client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()[0]


def test_being_added_to_a_project_notifies_the_member(client: TestClient, admin_token: str):
    project, mira = _shared_project(client, admin_token)
    inbox = _inbox(client, mira)
    assert inbox["unread"] == 1
    item = inbox["items"][0]
    assert item["kind"] == "membership"
    assert "Attention" in item["title"]
    assert item["link"] == f"/projects/{project['id']}"
    # The owner did the adding and hears nothing about it.
    assert _inbox(client, admin_token)["unread"] == 0


def test_new_inbox_papers_collapse_into_one_unread_notification(
    client: TestClient, admin_token: str, monkeypatch
):
    project, mira = _shared_project(client, admin_token)
    client.post("/api/me/notifications/read", json={"all": True}, headers=auth(mira))

    batches = iter([[_arxiv("2601.00001", "First")], [_arxiv("2601.00002", "Second")]])
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: next(batches))
    monkeypatch.setattr(discovery, "fetch_openalex", lambda *a, **kw: [])

    refresh_inbox(client, admin_token, project)
    first = _inbox(client, mira)
    assert first["unread"] == 1
    assert first["items"][0]["title"] == "1 paper waiting in Attention"
    # The member who ran the refresh sees the inbox itself; no notification.
    assert _inbox(client, admin_token)["unread"] == 0

    refresh_inbox(client, admin_token, project)
    second = _inbox(client, mira)
    assert second["unread"] == 1
    item = second["items"][0]
    assert item["title"] == "2 papers waiting in Attention"
    assert item["count"] == 2
    assert "Second" in item["body"]
    assert item["link"] == f"/projects/{project['id']}?tab=inbox"


def test_scheduled_refresh_notifies_every_member(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf import inbox

    project, mira = _shared_project(client, admin_token)
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: [_arxiv("2601.00003")])
    assert inbox.run_due_refreshes(client.app.state.sessionmaker) == 1
    kinds = [n["kind"] for n in _inbox(client, admin_token)["items"]]
    assert kinds == ["inbox"]
    assert "inbox" in [n["kind"] for n in _inbox(client, mira)["items"]]


def test_muted_kinds_are_not_created(client: TestClient, admin_token: str, monkeypatch):
    project, mira = _shared_project(client, admin_token)
    client.post("/api/me/notifications/read", json={"all": True}, headers=auth(mira))
    client.put("/api/me/prefs", json={"muted_notifications": ["inbox"]}, headers=auth(mira))
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: [_arxiv("2601.00004")])
    refresh_inbox(client, admin_token, project)
    assert _inbox(client, mira)["unread"] == 0


def test_reply_notifies_highlight_author_and_thread(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = _seed_paper(client, admin_token, library_dir)
    mira = create_member(client, admin_token, "mira@lab.edu")
    outsider = create_member(client, admin_token, "out@lab.edu")
    client.post(
        f"/api/libraries/{paper['library_id']}/members",
        json={"email": "mira@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    client.post("/api/me/notifications/read", json={"all": True}, headers=auth(mira))
    highlight = client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 2, "rects": [[0.1, 0.1, 0.5, 0.12]], "quote": "q"},
        headers=auth(admin_token),
    ).json()

    client.post(
        f"/api/annotations/{highlight['id']}/comments",
        json={"content": "Is this right?"}, headers=auth(mira),
    )
    item = _inbox(client, admin_token)["items"][0]
    assert item["kind"] == "reply"
    assert item["body"] == "Is this right?"
    assert item["link"] == f"/papers/{paper['id']}/read?page=2&hl={highlight['id']}"
    assert _inbox(client, mira)["unread"] == 0

    client.post(
        f"/api/annotations/{highlight['id']}/comments",
        json={"content": "Yes, see eq. 3"}, headers=auth(admin_token),
    )
    assert _inbox(client, mira)["items"][0]["body"] == "Yes, see eq. 3"
    assert _inbox(client, outsider)["unread"] == 0


def test_newly_retracted_paper_notifies_library_members_once(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    paper = _seed_paper(client, admin_token, library_dir)
    client.patch(
        f"/api/papers/{paper['id']}", json={"doi": "10.1/x"}, headers=auth(admin_token)
    )
    mira = create_member(client, admin_token, "mira@lab.edu")
    client.post(
        f"/api/libraries/{paper['library_id']}/members",
        json={"email": "mira@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    client.post("/api/me/notifications/read", json={"all": True}, headers=auth(mira))
    monkeypatch.setattr(
        integrity, "check_retraction",
        lambda doi, timeout=15: {"retracted": True, "source_url": None},
    )
    for _ in range(2):
        job = client.post(
            f"/api/libraries/{paper['library_id']}/retractions/check",
            headers=auth(admin_token),
        )
        wait_job(client, admin_token, job.json())
    items = [n for n in _inbox(client, mira)["items"] if n["kind"] == "integrity"]
    assert [n["title"] for n in items] == ["Marked as retracted: Shared Paper"]


def test_mark_read_and_delete(client: TestClient, admin_token: str):
    _, mira = _shared_project(client, admin_token)
    item = _inbox(client, mira)["items"][0]
    resp = client.post(
        "/api/me/notifications/read", json={"ids": [item["id"]]}, headers=auth(mira)
    )
    assert resp.json() == {"unread": 0}
    assert client.get("/api/me/notifications/unread", headers=auth(mira)).json() == {
        "unread": 0
    }
    # Someone else's notification is out of reach.
    assert client.delete(
        f"/api/me/notifications/{item['id']}", headers=auth(admin_token)
    ).status_code == 404
    assert client.delete(
        f"/api/me/notifications/{item['id']}", headers=auth(mira)
    ).status_code == 204
    assert _inbox(client, mira)["items"] == []


def test_channel_rules(client: TestClient, admin_token: str):
    mira = create_member(client, admin_token, "mira@lab.edu")
    overview = client.get("/api/me/notification-channels", headers=auth(mira)).json()
    assert overview["email_available"] is False
    assert overview["push_allowed"] is False
    assert {k["id"] for k in overview["kinds"]} == set(notify.KINDS)

    # No mail server yet: email is refused with a reason.
    resp = client.post(
        "/api/me/notification-channels", json={"kind": "email"}, headers=auth(mira)
    )
    assert resp.status_code == 409
    # Push channels are admin-only by default.
    ntfy = {"kind": "ntfy", "target": "https://ntfy.sh/my-topic"}
    resp = client.post("/api/me/notification-channels", json=ntfy, headers=auth(mira))
    assert resp.status_code == 403
    resp = client.post("/api/me/notification-channels", json=ntfy, headers=auth(admin_token))
    assert resp.status_code == 201

    client.put(
        "/api/server-settings",
        json={"notify_push_members": "1", "smtp_host": "smtp.lab.edu"},
        headers=auth(admin_token),
    )
    bad = client.post(
        "/api/me/notification-channels",
        json={"kind": "webhook", "target": "file:///etc/passwd"},
        headers=auth(mira),
    )
    assert bad.status_code == 422
    created = client.post(
        "/api/me/notification-channels",
        json={"kind": "ntfy", "target": "https://ntfy.lab/t", "secret": "tk_abc"},
        headers=auth(mira),
    ).json()
    assert created["has_secret"] is True and "secret" not in created
    email = client.post(
        "/api/me/notification-channels",
        json={"kind": "email", "target": "someone-else@example.com", "cadence": "daily"},
        headers=auth(mira),
    ).json()
    assert email["target"] == ""
    again = client.post(
        "/api/me/notification-channels", json={"kind": "email"}, headers=auth(mira)
    )
    assert again.status_code == 409
    # Another member's channel is out of reach.
    assert client.delete(
        f"/api/me/notification-channels/{created['id']}", headers=auth(admin_token)
    ).status_code == 404


def _channel(client: TestClient, cadence: str = "instant") -> int:
    with client.app.state.sessionmaker() as db:
        channel = NotificationChannel(
            user_id=1, kind="webhook", target="https://hooks.lab/x", cadence=cadence,
            created_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        db.add(channel)
        db.commit()
        return channel.id


def _add_notification(client: TestClient, title: str) -> None:
    with client.app.state.sessionmaker() as db:
        notify.notify(db, [1], "inbox", title, link="/projects/1")
        db.commit()


@pytest.fixture
def webhook_calls(monkeypatch) -> list[dict]:
    calls: list[dict] = []
    monkeypatch.setattr(
        notify, "_post_webhook", lambda url, payload, timeout: calls.append(payload)
    )
    return calls


def test_instant_delivery_sends_new_items_once(
    client: TestClient, admin_token: str, webhook_calls: list[dict]
):
    client.put(
        "/api/server-settings", json={"public_url": "https://shelf.lab.edu/"},
        headers=auth(admin_token),
    )
    _channel(client)
    _add_notification(client, "One")
    sessionmaker = client.app.state.sessionmaker
    assert notify.run_deliveries(sessionmaker) == 1
    assert webhook_calls[0]["items"][0]["title"] == "One"
    assert webhook_calls[0]["items"][0]["url"] == "https://shelf.lab.edu/projects/1"
    assert notify.run_deliveries(sessionmaker) == 0

    _add_notification(client, "Two")
    _add_notification(client, "Three")
    assert notify.run_deliveries(sessionmaker) == 1
    assert [i["title"] for i in webhook_calls[1]["items"]] == ["Three", "Two"]
    assert webhook_calls[1]["title"].endswith("2 updates")


def test_digest_sends_at_most_once_per_period(
    client: TestClient, admin_token: str, webhook_calls: list[dict]
):
    channel_id = _channel(client, cadence="daily")
    sessionmaker = client.app.state.sessionmaker
    _add_notification(client, "One")
    assert notify.run_deliveries(sessionmaker) == 1
    _add_notification(client, "Two")
    assert notify.run_deliveries(sessionmaker) == 0

    with sessionmaker() as db:
        channel = db.get(NotificationChannel, channel_id)
        channel.last_sent_at = datetime.now(timezone.utc) - timedelta(days=1, minutes=1)
        # Read items are never delivered in a digest.
        db.query(Notification).filter(Notification.title == "One").update(
            {"read_at": datetime.now(timezone.utc)}
        )
        db.commit()
    assert notify.run_deliveries(sessionmaker) == 1
    assert [i["title"] for i in webhook_calls[1]["items"]] == ["Two"]


def test_failed_delivery_is_recorded_on_the_channel(
    client: TestClient, admin_token: str, monkeypatch
):
    def down(url, payload, timeout):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(notify, "_post_webhook", down)
    _channel(client)
    _add_notification(client, "One")
    assert notify.run_deliveries(client.app.state.sessionmaker) == 0
    channels = client.get(
        "/api/me/notification-channels", headers=auth(admin_token)
    ).json()["channels"]
    assert channels[0]["last_error"] == "connection refused"


def test_test_message_is_a_job(client: TestClient, admin_token: str, webhook_calls):
    channel = client.post(
        "/api/me/notification-channels",
        json={"kind": "webhook", "target": "https://hooks.lab/x"},
        headers=auth(admin_token),
    ).json()
    job = client.post(
        f"/api/me/notification-channels/{channel['id']}/test", headers=auth(admin_token)
    )
    assert job.status_code == 202
    assert wait_job(client, admin_token, job.json()) == {"ok": True, "error": ""}
    assert webhook_calls[0]["items"][0]["title"] == "Test notification"


def test_email_goes_to_the_account_address(client: TestClient, admin_token: str, monkeypatch):
    sent: list[tuple] = []
    monkeypatch.setattr(
        notify, "_send_email", lambda db, to, subject, text: sent.append((to, subject, text))
    )
    client.put(
        "/api/server-settings", json={"smtp_host": "smtp.lab.edu"}, headers=auth(admin_token)
    )
    client.post(
        "/api/me/notification-channels", json={"kind": "email"}, headers=auth(admin_token)
    )
    _add_notification(client, "Hello")
    assert notify.run_deliveries(client.app.state.sessionmaker) == 1
    assert sent[0][0] == "admin@lab.edu"
    assert "Hello" in sent[0][1]


def test_old_notifications_are_pruned(client: TestClient, admin_token: str):
    with client.app.state.sessionmaker() as db:
        db.add(Notification(
            user_id=1, kind="inbox", title="Ancient",
            created_at=datetime.now(timezone.utc) - timedelta(days=400),
        ))
        db.commit()
    _add_notification(client, "Recent")
    notify.run_deliveries(client.app.state.sessionmaker)
    titles = [n["title"] for n in _inbox(client, admin_token)["items"]]
    assert titles == ["Recent"]
