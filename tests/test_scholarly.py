from pathlib import Path

from conftest import auth, use_real_fetcher, wait_job
from fastapi.testclient import TestClient
from test_research_integrity import _set_doi
from test_workflow import seed_library

from researchshelf import integrity, openalex, retractionwatch, scholarly, semscholar
from researchshelf.models import Paper, PaperReference


class FakeResponse:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def _put(client, token, **values):
    resp = client.put("/api/server-settings", json=values, headers=auth(token))
    assert resp.status_code == 200, resp.text


def test_openalex_client_sends_key_and_keeps_to_the_budget(
        client: TestClient, admin_token: str, monkeypatch):
    calls = []

    def fake(url, params, headers, timeout):
        calls.append((url, dict(params), dict(headers)))
        return FakeResponse(payload={"results": []},
                            headers={"X-RateLimit-Remaining": "0.5"})

    monkeypatch.setattr(openalex, "_http_get", fake)
    _put(client, admin_token, openalex_api_key="k-123", contact_email="lib@lab.edu",
         openalex_daily_budget_cents=1)
    assert openalex.estimated_cost("/works/doi:10.1/x", {}) == 0
    assert openalex.estimated_cost("/works", {"filter": "cites:W1"}) == openalex.LIST_COST
    assert openalex.estimated_cost("/works", {"search": "x"}) == openalex.SEARCH_COST

    assert openalex.get("/works", {"search": "sleep"}) == {"results": []}
    url, params, headers = calls[0]
    assert url == "https://api.openalex.org/works"
    assert headers["Authorization"] == "Bearer k-123" and params["mailto"] == "lib@lab.edu"
    assert "api_key" not in params

    for _ in range(9):
        openalex.get("/works", {"search": "sleep"})
    assert len(calls) == 10
    assert openalex.get("/works", {"search": "more"}) is None
    assert len(calls) == 10
    assert openalex.get("/works/doi:10.1/x") == {"results": []}
    assert len(calls) == 11

    services = client.get("/api/admin/external-services", headers=auth(admin_token)).json()
    note = next(s for s in services if s["id"] == "search_openalex")["note"]
    assert "11 calls" in note and "$0.01" in note


def test_openalex_daily_budget_pause_and_rate_limit_retry(
        client: TestClient, admin_token: str, monkeypatch):
    responses = [
        FakeResponse(429, {"reason": "requests_per_second"}, {"Retry-After": "0"}),
        FakeResponse(200, {"id": "W1"}),
        FakeResponse(429, {"reason": "daily_budget"}, {"X-RateLimit-Reset": "3600"}),
    ]
    monkeypatch.setattr(openalex, "_http_get", lambda *a: responses.pop(0))
    assert openalex.get("/works/W1") == {"id": "W1"}
    assert openalex.get("/works/W2") is None
    assert openalex.status()["paused_until"] is not None
    assert openalex.get("/works/W3") is None and not responses
    assert "Paused" in openalex.note()

    openalex.reset()
    monkeypatch.setattr(openalex, "_http_get", lambda *a: FakeResponse(
        403, {"reason": "key_not_activated"}))
    assert openalex.get("/works/W1") is None
    assert "isn't activated" in openalex.note()


def test_setup_checklist_asks_for_an_openalex_key(client: TestClient, admin_token: str):
    items = client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    item = next(i for i in items if i["key"] == "openalex_key")
    assert item["ready"] is False and item["setting"] == "openalex_api_key"
    _put(client, admin_token, openalex_api_key="k")
    items = client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    assert next(i for i in items if i["key"] == "openalex_key")["ready"] is True


def test_semantic_scholar_key_header_and_pacing(client: TestClient, admin_token: str,
                                                monkeypatch):
    assert semscholar.headers() == {} and semscholar.min_pause() == 0
    _put(client, admin_token, semantic_scholar_api_key="s2-key")
    assert semscholar.headers() == {"x-api-key": "s2-key"}
    assert semscholar.min_pause() >= 1
    seen = []
    monkeypatch.setattr(semscholar, "_wait_turn", lambda: None)
    monkeypatch.setattr(semscholar, "_http_get",
                        lambda url, params, headers, timeout: seen.append((url, headers)) or {})
    semscholar.paper("10.1/A", None, "tldr")
    semscholar.paper(None, "2101.00001", "tldr")
    assert seen[0] == ("https://api.semanticscholar.org/graph/v1/paper/DOI:10.1/A",
                       {"x-api-key": "s2-key"})
    assert seen[1][0].endswith("/paper/ARXIV:2101.00001")


WORK = {
    "id": "https://openalex.org/W42", "cited_by_count": 120, "fwci": 3.4,
    "citation_normalized_percentile": {"value": 0.97, "is_in_top_1_percent": False,
                                       "is_in_top_10_percent": True},
    "open_access": {"oa_url": "https://oa.example/x.pdf"},
    "primary_topic": {"display_name": "Sleep and Memory", "field": {"display_name": "Neuro"}},
}


def test_scholarly_summary_refresh_and_shelf_context(
        client: TestClient, admin_token: str, library_dir: Path, monkeypatch):
    papers = seed_library(client, admin_token, library_dir, ["Held", "Citer"])
    held = _set_doi(client, admin_token, papers[0], "10.1/Held")
    citer = papers[1]
    with client.app.state.sessionmaker() as db:
        db.add(PaperReference(paper_id=citer["id"], doi="10.1/held", title="Held"))
        db.commit()
    h = auth(admin_token)
    assert client.get("/api/scholarly", headers=h).status_code == 422

    before = client.get("/api/scholarly?doi=10.1/held", headers=h).json()
    assert before["pending"] == ["openalex", "s2"] and before["fwci"] is None
    assert before["paper_id"] == held["id"] and before["cited_by_yours"] == 1

    asked = []
    monkeypatch.setattr(integrity, "openalex_work",
                        lambda doi, arxiv, *a, **kw: asked.append(doi) or WORK)
    monkeypatch.setattr(semscholar, "paper", lambda doi, arxiv, fields, **kw: {
        "tldr": {"model": "tldr@v2", "text": "Naps help memory."},
        "influentialCitationCount": 7, "citationCount": 130})
    job = client.post("/api/scholarly/refresh", json={"doi": "10.1/held"}, headers=h)
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["fwci"] == 3.4 and report["top_10_percent"] is True
    assert report["tldr"] == "Naps help memory." and report["influential_citations"] == 7
    assert report["topic"] == "Sleep and Memory" and report["pending"] == []

    wait_job(client, admin_token, client.post(
        "/api/scholarly/refresh", json={"doi": "10.1/held"}, headers=h).json())
    assert asked == ["10.1/held"]

    _put(client, admin_token, semantic_scholar_summaries_enabled=False,
         integrity_cited_by_enabled=False)
    assert client.post("/api/scholarly/refresh", json={"doi": "10.1/x"},
                       headers=h).status_code == 403
    assert client.get("/api/scholarly?doi=10.1/x", headers=h).json()["pending"] == []


def test_works_the_sources_do_not_know_are_not_asked_about_again(
        client: TestClient, admin_token: str, monkeypatch):
    asked = []

    def openalex_404(url, params, headers, timeout):
        asked.append(url)
        return FakeResponse(status=404)

    def s2_404(url, params, headers, timeout):
        asked.append(url)
        return semscholar.NOT_FOUND

    use_real_fetcher(monkeypatch, integrity, "openalex_work")
    monkeypatch.setattr(openalex, "_http_get", openalex_404)
    monkeypatch.setattr(semscholar, "_http_get", s2_404)
    h = auth(admin_token)
    report = wait_job(client, admin_token, client.post(
        "/api/scholarly/refresh", json={"doi": "10.1/unknown"}, headers=h).json())
    assert report["pending"] == [] and report["fwci"] is None and report["tldr"] is None
    assert len(asked) == 2

    wait_job(client, admin_token, client.post(
        "/api/scholarly/refresh", json={"doi": "10.1/unknown"}, headers=h).json())
    assert len(asked) == 2

    # A lookup that fails is tried again.
    monkeypatch.setattr(openalex, "_http_get", lambda *a: FakeResponse(status=500))
    monkeypatch.setattr(semscholar, "_http_get", lambda *a: None)
    report = wait_job(client, admin_token, client.post(
        "/api/scholarly/refresh", json={"doi": "10.1/flaky"}, headers=h).json())
    assert report["pending"] == ["openalex", "s2"]


def test_cited_by_sweep_fills_the_cache(client: TestClient, admin_token: str,
                                        library_dir: Path, monkeypatch):
    papers = seed_library(client, admin_token, library_dir, ["One"])
    paper = _set_doi(client, admin_token, papers[0], "10.1/one")
    monkeypatch.setattr(integrity, "openalex_work", lambda *a, **kw: WORK)
    wait_job(client, admin_token, client.post(
        f"/api/libraries/{paper['library_id']}/citation-metrics/refresh",
        headers=auth(admin_token)).json())
    out = client.get("/api/scholarly?doi=10.1/one", headers=auth(admin_token)).json()
    assert out["fwci"] == 3.4 and out["pending"] == ["s2"]


HEADER = ("Record ID,Title,Subject,Institution,Journal,Publisher,Country,Author,URLS,"
          "ArticleType,RetractionDate,RetractionDOI,RetractionPubMedID,OriginalPaperDate,"
          "OriginalPaperDOI,OriginalPaperPubMedID,RetractionNature,Reason,Paywalled,Notes,\n")


def _row(record, doi, nature, date="8/1/2026 0:00", reason="+Duplication of Article;"):
    return (f'{record},"A title, with comma",,,J,P,,A,,Research Article;,{date},'
            f"10.9/notice{record},0,1/1/2020 0:00,{doi},0,{nature},{reason},No,,\n")


def test_retraction_watch_copy_flags_and_explains(
        client: TestClient, admin_token: str, library_dir: Path, monkeypatch, tmp_path):
    papers = seed_library(client, admin_token, library_dir, ["Bad", "Worrying", "Back", "Fine"])
    by_title = {p["title"]: p for p in papers}
    bad, worry, back, fine = (
        _set_doi(client, admin_token, by_title[t], f"10.1/{n}")
        for t, n in [("Bad", "BAD"), ("Worrying", "worry"), ("Back", "back"), ("Fine", "fine")])
    files = {"etag": "v1", "csv": HEADER + _row(1, "10.1/bad", "Retraction",
                                                reason="+Paper Mill;+Fake Peer Review;")
             + _row(2, "10.1/back", "Retraction", date="1/1/2024 0:00")
             + _row(3, "10.1/back", "Reinstatement", date="3/1/2025 0:00")
             + _row(4, "unavailable", "Retraction")
             + _row(5, "10.1/worry", "Correction")}
    downloads = []

    def fake_download(url, etag, dest, timeout):
        downloads.append(etag)
        if etag == files["etag"]:
            return etag
        dest.write_text(files["csv"], encoding="utf-8")
        return files["etag"]

    monkeypatch.setattr(retractionwatch, "_download", fake_download)
    data_dir = Path(client.app.state.settings.data_dir)
    with client.app.state.sessionmaker() as db:
        assert retractionwatch.due(db) is False
    _put(client, admin_token, retraction_mirror_enabled=True)
    with client.app.state.sessionmaker() as db:
        assert retractionwatch.due(db) is True
        report = retractionwatch.refresh(db, data_dir)
    assert report["ok"] and report["changed"] and report["entries"] == 4
    assert report["flagged"] == 1 and report["concerns"] == 0
    assert not (data_dir / "retraction_watch.csv").exists()

    h = auth(admin_token)
    detail = client.get(f"/api/papers/{bad['id']}", headers=h).json()
    assert detail["retracted"] is True and detail["retraction_source"] == "retraction-watch"
    assert detail["retraction_source_url"] == "https://doi.org/10.9/notice1"
    assert detail["notices"] == [{"nature": "Retraction", "date": "2026-08-01",
                                  "reasons": ["Paper Mill", "Fake Peer Review"],
                                  "url": "https://doi.org/10.9/notice1"}]
    assert client.get(f"/api/papers/{back['id']}", headers=h).json()["retracted"] is False
    assert client.get(f"/api/papers/{worry['id']}", headers=h).json()["notices"][0][
        "nature"] == "Correction"
    assert client.get(f"/api/papers/{fine['id']}", headers=h).json()["notices"] == []
    titles = [n["title"] for n in client.get("/api/me/notifications", headers=h).json()["items"]]
    assert "Marked as retracted: Bad" in titles

    with client.app.state.sessionmaker() as db:
        again = retractionwatch.refresh(db, data_dir)
    assert again["changed"] is False and downloads[-1] == "v1"

    files["etag"] = "v2"
    files["csv"] += _row(6, "10.1/worry", "Expression of concern")
    with client.app.state.sessionmaker() as db:
        third = retractionwatch.refresh(db, data_dir)
    assert third["changed"] and third["concerns"] == 1 and third["flagged"] == 0
    titles = [n["title"] for n in client.get("/api/me/notifications", headers=h).json()["items"]]
    assert "Expression of concern: Worrying" in titles

    services = client.get("/api/admin/external-services", headers=h).json()
    assert "5 notices" in next(s for s in services if s["id"] == "retraction_mirror")["note"]

    monkeypatch.setattr(retractionwatch, "_download", lambda *a: None)
    with client.app.state.sessionmaker() as db:
        failed = retractionwatch.refresh(db, data_dir)
    assert failed == {"ok": False, "changed": False}
    assert client.get(f"/api/papers/{bad['id']}", headers=h).json()["retracted"] is True


def test_local_copy_answers_the_sweep_and_flags_search(
        client: TestClient, admin_token: str, library_dir: Path, monkeypatch):
    papers = seed_library(client, admin_token, library_dir, ["Bad apple"])
    bad = _set_doi(client, admin_token, papers[0], "10.1/bad")
    with client.app.state.sessionmaker() as db:
        db.add_all([retractionwatch.RetractionNotice(
            record_id=1, original_doi="10.1/bad", nature="Retraction",
            notice_doi="10.9/n", notice_date="2026-01-01")])
        db.commit()
    _put(client, admin_token, retraction_mirror_enabled=True)
    monkeypatch.setattr(integrity, "check_retraction",
                        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("asked")))
    h = auth(admin_token)
    report = wait_job(client, admin_token, client.post(
        f"/api/libraries/{bad['library_id']}/retractions/check", headers=h).json())
    assert report["retracted"] == 1

    hits = client.get("/api/search/mine?q=apple", headers=h).json()
    assert next(x for x in hits if x["kind"] == "paper")["retracted"] is True

    from researchshelf import discovery

    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: [])
    monkeypatch.setattr(discovery, "fetch_openalex", lambda *a, **kw: [
        {"title": "Bad apple", "doi": "10.1/BAD", "source": "openalex"},
        {"title": "Good", "doi": "10.1/good", "source": "openalex"}])
    found = client.get("/api/search?q=apple", headers=h).json()
    assert [r["retracted"] for r in found] == [True, False]


def test_scholarly_ident_and_slices():
    assert scholarly.ident("10.1/ABC", None) == "doi:10.1/abc"
    assert scholarly.ident(None, "2101.1") == "arxiv:2101.1"
    assert scholarly.ident(None, None) is None
    assert scholarly.s2_slice({"tldr": None})["tldr"] is None
    assert retractionwatch.reasons("+A;+B; ;C") == ["A", "B", "C"]
    assert retractionwatch.normalize_doi("https://doi.org/10.1/X ") == "10.1/x"
    assert retractionwatch.normalize_doi("Unavailable") == ""
    assert Paper.__tablename__ == "papers"
