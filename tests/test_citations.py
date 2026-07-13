from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_projects import make_project
from test_workflow import seed_library

from researchshelf import citations


def seed_with_ids(client: TestClient, token: str, folder: Path) -> dict:
    papers = seed_library(client, token, folder, ["Transformer", "BERT", "Longformer"])
    ids = {"Transformer": "1706.03762", "BERT": "1810.04805", "Longformer": "2004.05150"}
    by_title = {}
    for paper in papers:
        client.patch(
            f"/api/papers/{paper['id']}",
            json={"arxiv_id": ids[paper["title"]]},
            headers=auth(token),
        )
        by_title[paper["title"]] = paper
    return by_title


def test_references_resolve_into_library_graph(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_with_ids(client, admin_token, library_dir)
    library_id = papers["BERT"]["library_id"]

    result = client.put(
        f"/api/papers/{papers['BERT']['id']}/references",
        json=[
            {"arxiv_id": "1706.03762", "title": "Attention Is All You Need"},
            {"doi": "10.9999/unrelated", "title": "Something Not In The Library"},
        ],
        headers=auth(admin_token),
    ).json()
    assert result == {"stored": 2}
    client.put(
        f"/api/papers/{papers['Longformer']['id']}/references",
        json=[{"arxiv_id": "1706.03762"}, {"arxiv_id": "1810.04805"}],
        headers=auth(admin_token),
    )

    graph = client.get(f"/api/libraries/{library_id}/graph", headers=auth(admin_token)).json()
    assert len(graph["nodes"]) == 3
    edges = {(e["source"], e["target"]) for e in graph["edges"]}
    assert edges == {
        (papers["BERT"]["id"], papers["Transformer"]["id"]),
        (papers["Longformer"]["id"], papers["Transformer"]["id"]),
        (papers["Longformer"]["id"], papers["BERT"]["id"]),
    }
    bert_node = next(n for n in graph["nodes"] if n["id"] == papers["BERT"]["id"])
    assert bert_node["has_references"] is True
    transformer_node = next(n for n in graph["nodes"] if n["id"] == papers["Transformer"]["id"])
    assert transformer_node["has_references"] is False

    # Replacing references replaces, not appends.
    client.put(
        f"/api/papers/{papers['BERT']['id']}/references",
        json=[],
        headers=auth(admin_token),
    )
    refs = client.get(
        f"/api/papers/{papers['BERT']['id']}/references", headers=auth(admin_token)
    ).json()
    assert refs == []


def test_project_graph_scopes_to_project_papers(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_with_ids(client, admin_token, library_dir)
    client.put(
        f"/api/papers/{papers['Longformer']['id']}/references",
        json=[{"arxiv_id": "1706.03762"}, {"arxiv_id": "1810.04805"}],
        headers=auth(admin_token),
    )
    project = make_project(client, admin_token)
    for title in ("Longformer", "Transformer"):
        client.put(
            f"/api/projects/{project['id']}/papers/{papers[title]['id']}",
            headers=auth(admin_token),
        )

    graph = client.get(
        f"/api/projects/{project['id']}/graph", headers=auth(admin_token)
    ).json()
    assert {n["id"] for n in graph["nodes"]} == {
        papers["Longformer"]["id"],
        papers["Transformer"]["id"],
    }
    # The BERT edge is outside the project, so only one edge remains.
    assert graph["edges"] == [
        {"source": papers["Longformer"]["id"], "target": papers["Transformer"]["id"]}
    ]


def test_citation_refresh_uses_fetcher(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_with_ids(client, admin_token, library_dir)
    library_id = papers["BERT"]["library_id"]

    def fake_fetch(doi, arxiv_id, timeout=15):
        if arxiv_id == "1810.04805":
            return [{"doi": None, "arxiv_id": "1706.03762", "title": "Attention", "year": 2017}]
        return []

    monkeypatch.setattr(citations, "fetch_references_s2", fake_fetch)
    report = client.post(
        f"/api/libraries/{library_id}/citations/refresh", headers=auth(admin_token)
    ).json()
    # Empty results count as failed lookups (retried next run — the lists
    # may fill in later, or GROBID may cover them when configured).
    assert report == {"papers_updated": 1, "references_added": 1, "failed": 2}

    # The paper with stored references is skipped on the next run.
    report = client.post(
        f"/api/libraries/{library_id}/citations/refresh", headers=auth(admin_token)
    ).json()
    assert report == {"papers_updated": 0, "references_added": 0, "failed": 2}
