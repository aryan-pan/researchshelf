from pathlib import Path

import pytest
from conftest import auth, use_real_fetcher
from fastapi.testclient import TestClient
from test_api import create_library
from test_uploads import pdf_bytes

from researchshelf import discovery, metadata, resolver

ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2001.04451v2</id>
    <title>Reformer: The Efficient Transformer</title>
    <summary>LSH attention.</summary>
    <published>2020-01-13T00:00:00Z</published>
    <author><name>Nikita Kitaev</name></author>
  </entry>
</feed>
"""

OPENALEX_PAYLOAD = {
    "results": [
        {
            "id": "https://openalex.org/W1",
            "title": "Linear Attention Revisited",
            "doi": "https://doi.org/10.5555/linear",
            "publication_year": 2026,
            "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
            "primary_location": {
                "source": {"display_name": "TMLR"},
                "landing_page_url": "https://example.org/w1",
            },
            "abstract_inverted_index": {"Linear": [0], "attention": [1], "wins.": [2]},
        }
    ]
}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("10.1234/abc.5", ("10.1234/abc.5", None)),
        ("https://doi.org/10.1234/abc.5", ("10.1234/abc.5", None)),
        ("arXiv:2001.04451", (None, "2001.04451")),
        ("https://arxiv.org/abs/2001.04451v2", (None, "2001.04451")),
        ("10.48550/arXiv.2001.04451", (None, "2001.04451")),
        ("just words", (None, None)),
    ],
)
def test_parse_identifier(query, expected):
    assert resolver.parse_identifier(query) == expected


def test_parse_openalex():
    items = discovery.parse_openalex(OPENALEX_PAYLOAD)
    assert items == [
        {
            "title": "Linear Attention Revisited",
            "authors": ["Ada Lovelace"],
            "year": 2026,
            "venue": "TMLR",
            "doi": "10.5555/linear",
            "arxiv_id": None,
            "abstract": "Linear attention wins.",
            "url": "https://example.org/w1",
            "source": "openalex",
            "reason": "",
        }
    ]


def _stub_arxiv_fetch(monkeypatch):
    class FakeResponse:
        text = ARXIV_ATOM

        def raise_for_status(self):
            pass

    use_real_fetcher(monkeypatch, resolver, "_arxiv_metadata")
    monkeypatch.setattr(resolver.httpx, "get", lambda *a, **kw: FakeResponse())
    monkeypatch.setattr(resolver, "_download_pdf", lambda url, timeout=60: pdf_bytes("Reformer"))


def test_resolve_arxiv_id_adds_paper(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    _stub_arxiv_fetch(monkeypatch)
    library_id = create_library(client, admin_token, library_dir)

    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "https://arxiv.org/abs/2001.04451"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    paper = resp.json()
    assert paper["title"] == "Reformer: The Efficient Transformer"
    assert paper["authors"] == ["Nikita Kitaev"]
    assert paper["arxiv_id"] == "2001.04451"
    assert paper["metadata_source"] == "resolver"
    assert (library_dir / paper["file_path"]).is_file()

    # Resolving the same paper again reports the duplicate.
    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "arXiv:2001.04451"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 409


def test_resolve_rejects_garbage_and_paywalled(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    library_id = create_library(client, admin_token, library_dir)
    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "not an identifier"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422

    # DOI resolves metadata but has no OA location → friendly 404.
    monkeypatch.setattr(
        resolver, "_crossref_metadata",
        lambda doi, timeout, **kw: {"title": "Paywalled", "authors": [], "year": 2024,
                              "venue": None, "doi": doi, "arxiv_id": None, "abstract": None},
    )
    monkeypatch.setattr(resolver, "_unpaywall_pdf_url", lambda doi, email, timeout: None)
    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "10.9999/closed"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 404
    assert "open-access" in resp.json()["detail"]


def test_refresh_merges_openalex_and_arxiv(
    client: TestClient, admin_token: str, monkeypatch
):
    monkeypatch.setattr(
        discovery, "fetch_arxiv",
        lambda keywords, **kw: [{"title": "From arXiv", "authors": [], "year": 2026,
                                 "venue": "arXiv", "doi": None, "arxiv_id": "2601.11111",
                                 "abstract": None, "url": None, "source": "arxiv", "reason": ""}],
    )
    monkeypatch.setattr(
        discovery, "fetch_openalex",
        lambda keywords, email="", **kw: discovery.parse_openalex(OPENALEX_PAYLOAD),
    )
    project = client.post(
        "/api/projects", json={"name": "P", "keywords": "attention"}, headers=auth(admin_token)
    ).json()
    result = client.post(
        f"/api/projects/{project['id']}/refresh", headers=auth(admin_token)
    ).json()
    assert result["added"] == 2
    sources = {
        s["source"]
        for s in client.get(
            f"/api/projects/{project['id']}/suggestions", headers=auth(admin_token)
        ).json()
    }
    assert sources == {"arxiv", "openalex"}


def test_notes_export_includes_highlights(
    client: TestClient, admin_token: str, library_dir: Path
):
    from test_annotations import seed_paper

    paper = seed_paper(client, admin_token, library_dir)
    client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 3, "rects": [[0, 0, 1, 0.1]],
              "quote": "the scaling factor matters",
              "comment": "check against T5"},
        headers=auth(admin_token),
    )
    export = client.get(
        f"/api/libraries/{paper['library_id']}/notes/export.md", headers=auth(admin_token)
    ).text
    assert "## Shared Paper" in export
    assert "> the scaling factor matters (p.3)" in export
    assert "**Admin:** check against T5" in export


def test_parse_openalex_tolerates_null_fields():
    payload = {
        "results": [
            None,
            {
                "title": "Sparse Everything",
                "authorships": None,
                "primary_location": None,
                "abstract_inverted_index": {"Sparse": [0], "wins.": None},
            },
            {
                "title": "Two Authors",
                "authorships": [
                    None,
                    {"author": None},
                    {"author": {"display_name": None}},
                    {"author": {"display_name": "Grace Hopper"}},
                ],
            },
        ]
    }
    items = discovery.parse_openalex(payload)
    assert [i["title"] for i in items] == ["Sparse Everything", "Two Authors"]
    assert items[0]["authors"] == []
    assert items[0]["abstract"] == "Sparse"
    assert items[1]["authors"] == ["Grace Hopper"]
    assert discovery.parse_openalex({"results": None}) == []


def test_crossref_work_treats_null_message_as_failure(monkeypatch):
    use_real_fetcher(monkeypatch, metadata, "crossref_work")

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"status": "ok", "message": None}

    monkeypatch.setattr(metadata.httpx, "get", lambda *a, **kw: FakeResponse())
    assert metadata.crossref_work("10.1/x", 5, enabled=True) is None
