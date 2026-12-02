from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_workflow import seed_library

from researchshelf import integrity


def _set_doi(client: TestClient, token: str, paper: dict, doi: str) -> dict:
    return client.patch(
        f"/api/papers/{paper['id']}", json={"doi": doi}, headers=auth(token)
    ).json()


def _set_arxiv(client: TestClient, token: str, paper: dict, arxiv_id: str) -> dict:
    return client.patch(
        f"/api/papers/{paper['id']}", json={"arxiv_id": arxiv_id}, headers=auth(token)
    ).json()


def test_retraction_sweep_flags_and_surfaces_a_retracted_paper(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta"])
    library_id = papers[0]["library_id"]
    alpha = _set_doi(client, admin_token, papers[0], "10.1/retracted")
    _set_doi(client, admin_token, papers[1], "10.1/clean")

    def fake_check(doi, timeout=15):
        if doi == "10.1/retracted":
            return {"retracted": True, "source_url": "https://doi.org/10.1/notice"}
        return {"retracted": False, "source_url": None}

    monkeypatch.setattr(integrity, "check_retraction", fake_check)

    job = client.post(
        f"/api/libraries/{library_id}/retractions/check", headers=auth(admin_token)
    )
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report == {"checked": 2, "retracted": 1, "failed": 0}

    detail = client.get(f"/api/papers/{alpha['id']}", headers=auth(admin_token)).json()
    assert detail["retracted"] is True
    assert detail["retraction_source_url"] == "https://doi.org/10.1/notice"
    assert detail["retraction_checked_at"]

    listed = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    alpha_row = next(p for p in listed if p["id"] == alpha["id"])
    beta_row = next(p for p in listed if p["id"] != alpha["id"])
    assert alpha_row["retracted"] is True
    assert beta_row["retracted"] is False

    graph = client.get(f"/api/libraries/{library_id}/graph", headers=auth(admin_token)).json()
    graph_alpha = next(n for n in graph["nodes"] if n["id"] == alpha["id"])
    assert graph_alpha["retracted"] is True


def test_retraction_sweep_fails_soft_when_crossref_is_unreachable(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    _set_doi(client, admin_token, papers[0], "10.1/whatever")

    monkeypatch.setattr(integrity, "check_retraction", lambda *a, **kw: None)

    job = client.post(
        f"/api/libraries/{library_id}/retractions/check", headers=auth(admin_token)
    )
    report = wait_job(client, admin_token, job.json())
    assert report == {"checked": 0, "retracted": 0, "failed": 1}

    detail = client.get(f"/api/papers/{papers[0]['id']}", headers=auth(admin_token)).json()
    assert detail["retracted"] is False
    assert detail["retraction_checked_at"] is None


def test_preprint_published_detection_offers_and_accepts_update(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Attention Is All You Need"])
    library_id = papers[0]["library_id"]
    paper = _set_arxiv(client, admin_token, papers[0], "1706.03762")

    monkeypatch.setattr(
        integrity,
        "find_published_version",
        lambda title, timeout=15, threshold=0.8: {
            "doi": "10.5555/published",
            "venue": "NeurIPS",
            "year": 2017,
        },
    )

    job = client.post(f"/api/libraries/{library_id}/preprints/check", headers=auth(admin_token))
    report = wait_job(client, admin_token, job.json())
    assert report == {"checked": 1, "found": 1, "no_match": 0}

    update = client.get(
        f"/api/papers/{paper['id']}/published-update", headers=auth(admin_token)
    ).json()
    assert update["doi"] == "10.5555/published"
    assert update["venue"] == "NeurIPS"
    assert update["year"] == 2017
    assert update["status"] == "pending"

    accepted = client.post(
        f"/api/papers/{paper['id']}/published-update/accept", headers=auth(admin_token)
    ).json()
    assert accepted["doi"] == "10.5555/published"
    assert accepted["venue"] == "NeurIPS"
    assert accepted["year"] == 2017

    # Accepted — no longer offered.
    gone = client.get(
        f"/api/papers/{paper['id']}/published-update", headers=auth(admin_token)
    )
    assert gone.json() is None


def test_preprint_update_can_be_dismissed_and_is_not_reoffered(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Some Preprint"])
    library_id = papers[0]["library_id"]
    paper = _set_arxiv(client, admin_token, papers[0], "2001.00001")

    monkeypatch.setattr(
        integrity,
        "find_published_version",
        lambda title, timeout=15, threshold=0.8: {"doi": "10.5555/x", "venue": None, "year": None},
    )
    job = client.post(f"/api/libraries/{library_id}/preprints/check", headers=auth(admin_token))
    wait_job(client, admin_token, job.json())

    client.post(
        f"/api/papers/{paper['id']}/published-update/dismiss", headers=auth(admin_token)
    )
    assert client.get(
        f"/api/papers/{paper['id']}/published-update", headers=auth(admin_token)
    ).json() is None

    # A second sweep must not resurrect the dismissed suggestion.
    job = client.post(f"/api/libraries/{library_id}/preprints/check", headers=auth(admin_token))
    report = wait_job(client, admin_token, job.json())
    assert report == {"checked": 0, "found": 0, "no_match": 0}


def test_preprint_sweep_skips_papers_that_already_have_a_doi(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Already Published"])
    library_id = papers[0]["library_id"]
    paper = _set_arxiv(client, admin_token, papers[0], "1999.00001")
    _set_doi(client, admin_token, paper, "10.1/already")

    called = []
    monkeypatch.setattr(
        integrity,
        "find_published_version",
        lambda title, timeout=15, threshold=0.8: called.append(title) or None,
    )
    job = client.post(f"/api/libraries/{library_id}/preprints/check", headers=auth(admin_token))
    report = wait_job(client, admin_token, job.json())
    assert report == {"checked": 0, "found": 0, "no_match": 0}
    assert called == []


def test_citation_metric_refresh_caches_and_serves_count(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Cited Paper"])
    library_id = papers[0]["library_id"]
    paper = _set_doi(client, admin_token, papers[0], "10.1/cited")

    monkeypatch.setattr(integrity, "openalex_work",
                        lambda *a, **kw: {"cited_by_count": 42, "fwci": 2.5})

    job = client.post(
        f"/api/libraries/{library_id}/citation-metrics/refresh", headers=auth(admin_token)
    )
    report = wait_job(client, admin_token, job.json())
    assert report == {"checked": 1, "updated": 1, "failed": 0}

    detail = client.get(f"/api/papers/{paper['id']}", headers=auth(admin_token)).json()
    assert detail["cited_by_count"] == 42
    assert detail["cited_by_checked_at"]

    graph = client.get(f"/api/libraries/{library_id}/graph", headers=auth(admin_token)).json()
    node = next(n for n in graph["nodes"] if n["id"] == paper["id"])
    assert node["cited_by_count"] == 42


def test_citation_metric_refresh_fails_soft_and_keeps_no_stale_count(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Uncited"])
    library_id = papers[0]["library_id"]
    paper = _set_doi(client, admin_token, papers[0], "10.1/uncited")

    monkeypatch.setattr(integrity, "openalex_work", lambda *a, **kw: None)

    job = client.post(
        f"/api/libraries/{library_id}/citation-metrics/refresh", headers=auth(admin_token)
    )
    report = wait_job(client, admin_token, job.json())
    assert report == {"checked": 1, "updated": 0, "failed": 1}

    detail = client.get(f"/api/papers/{paper['id']}", headers=auth(admin_token)).json()
    assert detail["cited_by_count"] is None


def test_research_integrity_checks_respect_the_admin_kill_switch(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    client.put(
        "/api/server-settings",
        json={"research_integrity_enabled": "0"},
        headers=auth(admin_token),
    )

    for path in (
        f"/api/libraries/{library_id}/retractions/check",
        f"/api/libraries/{library_id}/preprints/check",
        f"/api/libraries/{library_id}/citation-metrics/refresh",
    ):
        resp = client.post(path, headers=auth(admin_token))
        assert resp.status_code == 422, path


def test_crossref_retraction_parsing_from_a_canned_payload(monkeypatch):
    def fake_crossref_work(doi, timeout, **kw):
        return {
            "DOI": doi,
            "update-to": [
                {"DOI": "10.1/notice", "type": "retraction", "updated": {"date-parts": [[2022]]}}
            ],
        }

    monkeypatch.setattr(integrity, "crossref_work", fake_crossref_work)
    result = integrity.check_retraction("10.1/paper", timeout=5)
    assert result == {"retracted": True, "source_url": "https://doi.org/10.1/notice"}


def test_crossref_retraction_parsing_when_clean(monkeypatch):
    monkeypatch.setattr(integrity, "crossref_work", lambda doi, timeout, **kw: {"DOI": doi})
    result = integrity.check_retraction("10.1/paper", timeout=5)
    assert result == {"retracted": False, "source_url": None}


def test_find_published_version_matches_on_title_overlap(monkeypatch):
    monkeypatch.setattr(
        integrity,
        "crossref_title_search",
        lambda title, timeout, **kw: {
            "type": "journal-article",
            "title": ["Attention Is All You Need"],
            "DOI": "10.5555/published",
            "container-title": ["NeurIPS"],
            "issued": {"date-parts": [[2017]]},
        },
    )
    match = integrity.find_published_version("Attention Is All You Need", timeout=5)
    assert match == {"doi": "10.5555/published", "venue": "NeurIPS", "year": 2017}


def test_find_published_version_rejects_weak_title_match(monkeypatch):
    monkeypatch.setattr(
        integrity,
        "crossref_title_search",
        lambda title, timeout, **kw: {
            "type": "journal-article",
            "title": ["A Completely Different Paper About Cats"],
            "DOI": "10.5555/unrelated",
        },
    )
    assert integrity.find_published_version("Attention Is All You Need", timeout=5) is None


def test_find_published_version_rejects_preprint_type_results(monkeypatch):
    monkeypatch.setattr(
        integrity,
        "crossref_title_search",
        lambda title, timeout, **kw: {
            "type": "posted-content",
            "title": ["Attention Is All You Need"],
            "DOI": "10.48550/arxiv.1706.03762",
        },
    )
    assert integrity.find_published_version("Attention Is All You Need", timeout=5) is None


def test_check_retraction_tolerates_null_update_entries(monkeypatch):
    monkeypatch.setattr(
        integrity,
        "crossref_work",
        lambda doi, timeout, **kw: {
            "update-to": [None, {"type": None}, {"type": "retraction", "DOI": "10.1/r"}]
        },
    )
    assert integrity.check_retraction("10.1/paper", timeout=5) == {
        "retracted": True,
        "source_url": "https://doi.org/10.1/r",
    }
    monkeypatch.setattr(
        integrity, "crossref_work", lambda doi, timeout, **kw: {"update-to": None}
    )
    assert integrity.check_retraction("10.1/paper", timeout=5) == {
        "retracted": False,
        "source_url": None,
    }


def test_find_published_version_tolerates_null_title(monkeypatch):
    monkeypatch.setattr(
        integrity,
        "crossref_title_search",
        lambda title, timeout=15, threshold=0.8: {
            "type": "journal-article", "title": [None], "DOI": "10.1/j",
        },
    )
    assert integrity.find_published_version("Sparse Attention Revisited") is None
