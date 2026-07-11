from pathlib import Path

from fastapi.testclient import TestClient

from conftest import auth, make_text_pdf
from test_api import create_library
from test_citations import seed_with_ids
from test_workflow import seed_library


def test_fulltext_search_with_snippet(
    client: TestClient, admin_token: str, library_dir: Path
):
    make_text_pdf(
        library_dir / "tiling.pdf",
        "IO-Aware Attention",
        "We use tiling to keep the working set in fast SRAM memory and avoid "
        "redundant reads from high bandwidth memory during backpropagation.",
    )
    make_text_pdf(
        library_dir / "other.pdf",
        "Unrelated Work",
        "This paper studies convex optimization and proximal operators.",
    )
    library_id = create_library(client, admin_token, library_dir)
    client.post(f"/api/libraries/{library_id}/scan", headers=auth(admin_token))

    # "SRAM" appears only in the PDF body, never in metadata.
    hits = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"q": "SRAM"},
        headers=auth(admin_token),
    ).json()
    assert [p["title"] for p in hits] == ["IO-Aware Attention"]
    assert "SRAM" in hits[0]["snippet"]

    # Multi-term queries AND together; metadata search still works too.
    assert (
        len(
            client.get(
                f"/api/libraries/{library_id}/papers",
                params={"q": "tiling backpropagation"},
                headers=auth(admin_token),
            ).json()
        )
        == 1
    )
    assert (
        client.get(
            f"/api/libraries/{library_id}/papers",
            params={"q": "SRAM convex"},
            headers=auth(admin_token),
        ).json()
        == []
    )
    # A metadata-only match (venue never appears in the PDF body) has no snippet.
    other = next(
        p
        for p in client.get(
            f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
        ).json()
        if p["title"] == "Unrelated Work"
    )
    client.patch(
        f"/api/papers/{other['id']}", json={"venue": "OptConf"}, headers=auth(admin_token)
    )
    by_venue = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"q": "OptConf"},
        headers=auth(admin_token),
    ).json()
    assert len(by_venue) == 1 and by_venue[0]["snippet"] is None

    # Quotes in a query must not break FTS syntax.
    resp = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"q": 'SRAM" OR "x'},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200


def test_tags_roundtrip_and_filter(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta"])
    library_id = papers[0]["library_id"]
    alpha = next(p for p in papers if p["title"] == "Alpha")

    tags = client.put(
        f"/api/papers/{alpha['id']}/tags",
        json={"tags": ["attention", "  survey ", "Attention"]},
        headers=auth(admin_token),
    ).json()
    assert tags == ["attention", "survey"]  # normalized + case-deduped

    listed = client.get(
        f"/api/libraries/{library_id}/tags", headers=auth(admin_token)
    ).json()
    assert {t["name"]: t["paper_count"] for t in listed} == {"attention": 1, "survey": 1}

    filtered = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"tag": "attention"},
        headers=auth(admin_token),
    ).json()
    assert [p["title"] for p in filtered] == ["Alpha"]
    assert filtered[0]["tags"] == ["attention", "survey"]

    # Replacing tags drops the old set.
    client.put(
        f"/api/papers/{alpha['id']}/tags",
        json={"tags": ["survey"]},
        headers=auth(admin_token),
    )
    assert client.get(
        f"/api/papers/{alpha['id']}/tags", headers=auth(admin_token)
    ).json() == ["survey"]


def test_paper_links(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_with_ids(client, admin_token, library_dir)
    client.put(
        f"/api/papers/{papers['Longformer']['id']}/references",
        json=[
            {"arxiv_id": "1706.03762"},
            {"arxiv_id": "1810.04805"},
            {"doi": "10.9999/external-only", "title": "Somewhere Else"},
        ],
        headers=auth(admin_token),
    )

    links = client.get(
        f"/api/papers/{papers['Longformer']['id']}/links", headers=auth(admin_token)
    ).json()
    assert {p["title"] for p in links["references"]} == {"Transformer", "BERT"}
    assert links["cited_by"] == []
    assert links["external_reference_count"] == 1

    links = client.get(
        f"/api/papers/{papers['Transformer']['id']}/links", headers=auth(admin_token)
    ).json()
    assert links["references"] == []
    assert [p["title"] for p in links["cited_by"]] == ["Longformer"]


def test_library_stats(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta", "Gamma"])
    library_id = papers[0]["library_id"]
    for paper, year, venue in zip(papers, (2020, 2020, 2022), ("NeurIPS", "NeurIPS", "ICLR")):
        client.patch(
            f"/api/papers/{paper['id']}",
            json={"year": year, "venue": venue},
            headers=auth(admin_token),
        )
    client.put(
        f"/api/papers/{papers[0]['id']}/reading-state",
        json={"status": "read", "page": 5},
        headers=auth(admin_token),
    )

    stats = client.get(
        f"/api/libraries/{library_id}/stats", headers=auth(admin_token)
    ).json()
    assert stats["paper_count"] == 3
    assert stats["papers_by_year"] == [
        {"year": 2020, "count": 2},
        {"year": 2022, "count": 1},
    ]
    assert stats["top_venues"][0] == {"name": "NeurIPS", "count": 2}
    assert stats["top_authors"][0] == {"name": "Doe", "count": 3}
    assert stats["reading"] == {"unread": 2, "reading": 0, "read": 1}
