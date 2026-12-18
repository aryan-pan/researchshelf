from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member

from researchshelf import alerts, integrity, openalex


def work(wid, title, doi=None, year=2026, date="2026-11-20", authors=("Ada Lovelace",)):
    return {
        "id": f"https://openalex.org/{wid}", "title": title, "publication_year": year,
        "publication_date": date, "doi": f"https://doi.org/{doi}" if doi else None,
        "authorships": [{"author": {"display_name": a}} for a in authors],
        "primary_location": {"source": {"display_name": "Journal of Tests"},
                             "landing_page_url": f"https://example.org/{wid}"},
    }


class FakeOpenAlex:
    def __init__(self):
        self.calls = []
        self.down = False

    def __call__(self, path, params, email="", timeout=15):
        self.calls.append((path, params))
        if self.down:
            return None
        if path == "/authors":
            return {"results": [{
                "id": "https://openalex.org/A5000001", "display_name": "Ada Lovelace",
                "orcid": "https://orcid.org/0000-0001", "works_count": 42,
                "cited_by_count": 900,
                "last_known_institutions": [{"display_name": "Analytical Engine Lab"}],
                "topics": [{"display_name": "Computing"}],
            }]}
        flt = params.get("filter", "")
        if flt.startswith("author.id:A5000001"):
            return {"results": [
                work("W1", "Notes on the Analytical Engine, Revisited", "10.1/new"),
                work("W2", "A Paper Already On The Shelf Somewhere", "10.1/have"),
            ]}
        if flt.startswith("cites:W900"):
            return {"results": [work("W3", "Building on Attention for Proteins", "10.1/cite")]}
        if flt.startswith("openalex_id:"):
            return {"results": [work("W7", "A Related Study of Engines", "10.1/rel")]}
        return {"results": []}


def _setup(client, token, tmp_path, monkeypatch):
    fake = FakeOpenAlex()
    monkeypatch.setattr(alerts, "openalex_get", fake)
    monkeypatch.setattr(
        integrity, "openalex_work",
        lambda doi, arxiv_id, email="", timeout=15: {
            "id": "https://openalex.org/W900", "related_works": ["https://openalex.org/W7"],
        },
    )
    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, token, folder)
    attention = client.post(f"/api/libraries/{library_id}/papers", json={
        "title": "Attention Is All You Need", "doi": "10.1/attn", "year": 2017,
    }, headers=auth(token)).json()
    client.post(f"/api/libraries/{library_id}/papers", json={
        "title": "A Paper Already On The Shelf Somewhere", "doi": "10.1/have",
    }, headers=auth(token))
    return fake, library_id, attention


def test_follow_watch_refresh_and_add(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    fake, library_id, attention = _setup(client, admin_token, tmp_path, monkeypatch)
    [candidate] = client.get("/api/authors/search", params={"q": "lovelace"},
                             headers=auth(admin_token)).json()
    assert candidate["openalex_id"] == "A5000001"
    assert candidate["institution"] == "Analytical Engine Lab"
    follow = client.post("/api/me/follows", json=candidate, headers=auth(admin_token))
    assert follow.status_code == 201, follow.text
    # Following twice is a no-op.
    again = client.post("/api/me/follows", json=candidate, headers=auth(admin_token))
    assert again.json()["id"] == follow.json()["id"]

    watch = client.put(f"/api/papers/{attention['id']}/citation-watch", headers=auth(admin_token))
    assert watch.status_code == 200, watch.text
    # Reading the paper makes it a recommendation seed.
    client.put(f"/api/papers/{attention['id']}/reading-state", json={"status": "reading"},
               headers=auth(admin_token))

    job = client.post("/api/me/alerts/refresh", headers=auth(admin_token))
    assert job.status_code == 202, job.text
    report = wait_job(client, admin_token, job.json())
    assert report["author"] == 1 and report["citation"] == 1, report

    items = client.get("/api/me/alerts", headers=auth(admin_token)).json()
    by_kind = {i["kind"]: i for i in items}
    assert by_kind["author"]["title"] == "Notes on the Analytical Engine, Revisited"
    assert by_kind["author"]["reason"] == "New from Ada Lovelace"
    assert by_kind["citation"]["reason"] == "Cites “Attention Is All You Need”"
    # Works already on the shelf never appear.
    assert all("Already On The Shelf" not in i["title"] for i in items)
    status = client.get("/api/me/alerts/status", headers=auth(admin_token)).json()
    assert status["new"]["author"] == 1 and status["follows"] == 1 and status["watches"] == 1

    bell = client.get("/api/me/notifications", headers=auth(admin_token)).json()
    assert any(n["kind"] == "alerts" and n["link"] == "/alerts" for n in bell["items"])

    # A second refresh finds nothing new; a dismissed item stays dismissed.
    client.patch(f"/api/me/alerts/{by_kind['citation']['id']}", json={"state": "dismissed"},
                 headers=auth(admin_token))
    again = wait_job(client, admin_token, client.post(
        "/api/me/alerts/refresh", headers=auth(admin_token)).json())
    assert again["author"] == 0 and again["citation"] == 0
    kinds = [i["kind"] for i in client.get("/api/me/alerts", headers=auth(admin_token)).json()]
    assert "citation" not in kinds

    added = client.post(f"/api/me/alerts/{by_kind['author']['id']}/add",
                        json={"library_id": library_id}, headers=auth(admin_token))
    assert added.status_code == 201, added.text
    assert added.json()["doi"] == "10.1/new"
    listed = client.get("/api/me/alerts", params={"state": "added"},
                        headers=auth(admin_token)).json()
    assert listed[0]["added_paper_id"] == added.json()["id"]

    # Other members can't see or act on someone's feed.
    other = create_member(client, admin_token, "o@lab.org")
    assert client.get("/api/me/alerts", headers=auth(other)).json() == []
    assert client.patch(f"/api/me/alerts/{by_kind['author']['id']}", json={"state": "seen"},
                        headers=auth(other)).status_code == 404
    assert client.put(f"/api/papers/{attention['id']}/citation-watch",
                      headers=auth(other)).status_code == 404


def test_recommendations_and_failures(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    fake, _, attention = _setup(client, admin_token, tmp_path, monkeypatch)
    client.put(f"/api/papers/{attention['id']}/reading-state", json={"status": "reading"},
               headers=auth(admin_token))
    report = wait_job(client, admin_token, client.post(
        "/api/me/alerts/refresh", headers=auth(admin_token)).json())
    assert report["recommended"] == 1
    [rec] = client.get("/api/me/alerts", params={"kind": "recommended"},
                       headers=auth(admin_token)).json()
    assert rec["title"] == "A Related Study of Engines"
    assert rec["reason"] == "Related to “Attention Is All You Need”"

    client.put("/api/server-settings", json={"alerts_recommendations_enabled": False},
               headers=auth(admin_token))
    fake.down = True
    client.post("/api/me/follows", json={"openalex_id": "A5000001", "name": "Ada"},
                headers=auth(admin_token))
    report = wait_job(client, admin_token, client.post(
        "/api/me/alerts/refresh", headers=auth(admin_token)).json())
    assert report["failed"] == 1 and report["recommended"] == 0

    client.put("/api/server-settings", json={"alerts_enabled": False}, headers=auth(admin_token))
    assert client.post("/api/me/alerts/refresh",
                       headers=auth(admin_token)).status_code == 422
    assert client.get("/api/me/alerts/status",
                      headers=auth(admin_token)).json()["enabled"] is False


def test_scheduler_picks_due_users(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    fake, _, attention = _setup(client, admin_token, tmp_path, monkeypatch)
    client.put(f"/api/papers/{attention['id']}/citation-watch", headers=auth(admin_token))
    sessionmaker = client.app.state.sessionmaker
    assert alerts.run_due(sessionmaker) == 1
    # Checked just now: not due again until the interval passes.
    assert alerts.run_due(sessionmaker) == 0


def test_watch_needs_identifier(client: TestClient, admin_token: str, tmp_path: Path):
    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    paper = client.post(f"/api/libraries/{library_id}/papers", json={"title": "No ids here"},
                        headers=auth(admin_token)).json()
    resp = client.put(f"/api/papers/{paper['id']}/citation-watch", headers=auth(admin_token))
    assert resp.status_code == 422


def test_deleting_a_paper_drops_its_watches_and_alert_links(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    from researchshelf.models import AlertItem, CitationWatch

    _, library_id, attention = _setup(client, admin_token, tmp_path, monkeypatch)
    client.put(f"/api/papers/{attention['id']}/citation-watch", headers=auth(admin_token))
    with client.app.state.sessionmaker() as db:
        item = db.query(AlertItem).first()
        if item is None:
            item = AlertItem(user_id=1, kind="author", key="k", title="t")
            db.add(item)
        item.added_paper_id = attention["id"]
        db.commit()
    assert client.delete(f"/api/papers/{attention['id']}",
                         headers=auth(admin_token)).status_code == 204
    with client.app.state.sessionmaker() as db:
        assert db.query(CitationWatch).filter(
            CitationWatch.paper_id == attention["id"]).count() == 0
        assert db.query(AlertItem).filter(
            AlertItem.added_paper_id == attention["id"]).count() == 0


def test_author_search_says_why_it_failed(client: TestClient, admin_token: str, monkeypatch):
    client.put("/api/server-settings", json={"alerts_enabled": True}, headers=auth(admin_token))

    class Refused:
        status_code = 401
        headers = {}

        def json(self):
            return {}

        def raise_for_status(self):
            raise RuntimeError("401")

    monkeypatch.setattr(alerts, "openalex_get", lambda path, params, *a: openalex.get(path, params))
    monkeypatch.setattr(openalex, "_http_get", lambda *a, **k: Refused())
    resp = client.get("/api/authors/search", params={"q": "lovelace"}, headers=auth(admin_token))
    assert resp.status_code == 502
    assert "API key" in resp.json()["detail"]
