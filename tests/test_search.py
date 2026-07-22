from conftest import auth
from fastapi.testclient import TestClient

from researchshelf import discovery


def _result(**kw):
    base = {"title": "", "authors": [], "year": None, "venue": None, "doi": None,
            "arxiv_id": None, "abstract": None, "url": None, "source": "test", "reason": ""}
    base.update(kw)
    return base


def test_search_merges_and_dedupes(client: TestClient, admin_token: str, monkeypatch):
    arxiv = [
        _result(title="Sparse Attention", arxiv_id="2101.00001", source="arxiv"),
        _result(title="Linear Transformers", arxiv_id="2101.00002", source="arxiv"),
    ]
    openalex = [
        # Same paper as the first arXiv hit by shared arxiv_id — should dedupe.
        _result(title="Sparse Attention", arxiv_id="2101.00001", source="openalex"),
        _result(title="Retrieval Augmentation", doi="10.1/abc", source="openalex"),
    ]
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: arxiv)
    monkeypatch.setattr(discovery, "fetch_openalex", lambda *a, **kw: openalex)

    results = client.get("/api/search", params={"q": "attention"}, headers=auth(admin_token)).json()
    titles = [r["title"] for r in results]
    assert titles.count("Sparse Attention") == 1  # deduped across sources
    assert "Linear Transformers" in titles
    assert "Retrieval Augmentation" in titles
    assert {r["source"] for r in results} == {"arxiv", "openalex"}


def test_search_ignores_short_queries(client: TestClient, admin_token: str, monkeypatch):
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: [_result(title="x")])
    monkeypatch.setattr(discovery, "fetch_openalex", lambda *a, **kw: [])
    assert client.get("/api/search", params={"q": "ab"}, headers=auth(admin_token)).json() == []


def test_search_requires_auth(client: TestClient):
    assert client.get("/api/search", params={"q": "attention"}).status_code == 401


def test_search_result_can_be_added_to_library(client: TestClient, admin_token: str, monkeypatch):
    """A search result with an identifier feeds straight into the existing
    resolve endpoint — the search-and-add loop closes without leaving."""
    monkeypatch.setattr(
        discovery, "fetch_arxiv",
        lambda *a, **kw: [_result(title="Mamba", arxiv_id="2312.00752", source="arxiv")],
    )
    monkeypatch.setattr(discovery, "fetch_openalex", lambda *a, **kw: [])
    library = client.post(
        "/api/libraries", json={"name": "Search adds"}, headers=auth(admin_token)
    ).json()
    results = client.get("/api/search", params={"q": "mamba"}, headers=auth(admin_token)).json()
    assert results[0]["arxiv_id"] == "2312.00752"

    # Resolve is stubbed at the network layer, so add lands as a fileless entry.
    monkeypatch.setattr("researchshelf.resolver._arxiv_metadata",
                        lambda *a, **kw: {"title": "Mamba", "authors": ["Gu"], "year": 2023})
    monkeypatch.setattr("researchshelf.resolver._download_pdf", lambda *a, **kw: None)
    added = client.post(
        f"/api/libraries/{library['id']}/resolve",
        json={"query": results[0]["arxiv_id"], "allow_fileless": True},
        headers=auth(admin_token),
    )
    assert added.status_code == 201
    assert added.json()["title"] == "Mamba"
