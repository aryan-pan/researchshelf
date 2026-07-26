from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_member
from test_workflow import seed_library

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


def test_search_mine_spans_the_whole_shelf(
    client: TestClient, admin_token: str, library_dir: Path
):
    """One box finds papers, notes, highlights, projects, and manuscripts."""
    papers = seed_library(client, admin_token, library_dir, ["Ionospheric Drift Models"])
    paper_id = papers[0]["id"]
    client.put(
        f"/api/papers/{paper_id}/note",
        json={"content_md": "Key insight: drift correlates with solar wind."},
        headers=auth(admin_token),
    )
    client.post(
        f"/api/papers/{paper_id}/annotations",
        json={"page": 3, "rects": [[0.1, 0.1, 0.5, 0.2]], "quote": "drift velocity peaks at dusk"},
        headers=auth(admin_token),
    )
    client.post(
        "/api/projects",
        json={"name": "Drift study", "keywords": "ionosphere"},
        headers=auth(admin_token),
    )
    client.post(
        "/api/manuscripts", json={"name": "Drift paper draft"}, headers=auth(admin_token)
    )

    def kinds(q):
        hits = client.get("/api/search/mine", params={"q": q}, headers=auth(admin_token)).json()
        return {h["kind"] for h in hits}, hits

    found, hits = kinds("drift")
    assert {"paper", "note", "highlight", "project", "manuscript"} <= found
    # Every hit carries a route the UI can open.
    assert all(h["path"].startswith("/") for h in hits)
    highlight = next(h for h in hits if h["kind"] == "highlight")
    assert "page 3" in highlight["subtitle"]
    assert highlight["path"].endswith("page=3")

    # Matching only a project keyword returns just that project.
    found, _ = kinds("ionosphere")
    assert "project" in found


def test_search_mine_respects_access(client: TestClient, admin_token: str, library_dir: Path):
    """A non-member sees nothing from a library or project they can't access."""
    seed_library(client, admin_token, library_dir, ["Secret Cavity Resonance"])
    client.post(
        "/api/projects",
        json={"name": "Secret project", "keywords": "cavity"},
        headers=auth(admin_token),
    )
    outsider = create_member(client, admin_token, "outsider@lab.edu")
    assert client.get(
        "/api/search/mine", params={"q": "Secret"}, headers=auth(outsider)
    ).json() == []
    # The owner still finds both.
    mine = client.get(
        "/api/search/mine", params={"q": "Secret"}, headers=auth(admin_token)
    ).json()
    assert {h["kind"] for h in mine} == {"paper", "project"}


def test_search_mine_ignores_one_character_queries(client: TestClient, admin_token: str):
    assert client.get("/api/search/mine", params={"q": "a"}, headers=auth(admin_token)).json() == []


def test_search_mine_requires_auth(client: TestClient):
    assert client.get("/api/search/mine", params={"q": "drift"}).status_code == 401
