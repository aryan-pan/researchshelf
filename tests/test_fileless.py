from pathlib import Path

from conftest import auth, use_real_fetcher
from fastapi.testclient import TestClient
from test_api import create_library
from test_uploads import pdf_bytes

from researchshelf import publishers, resolver

ELSEVIER_PAYLOAD = {
    "abstracts-retrieval-response": {
        "coredata": {
            "dc:title": "A Paywalled Classic",
            "dc:creator": [{"$": "Grace Hopper"}, {"$": "Katherine Johnson"}],
            "prism:coverDate": "2019-03-01",
            "prism:publicationName": "Journal of Closed Access",
            "dc:description": "  The abstract publishers keep behind keys.  ",
        }
    }
}


def test_metadata_only_entry_and_attach_later(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    resp = client.post(
        f"/api/libraries/{library_id}/papers",
        json={
            "title": "A Paywalled Classic",
            "authors": ["Grace Hopper"],
            "year": 2019,
            "doi": "10.9999/closed",
            "tags": ["classics"],
        },
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    paper = resp.json()
    assert paper["file_path"] == ""
    assert paper["file_size"] == 0

    # No PDF yet: the file endpoint says so, and the entry is searchable.
    resp = client.get(f"/api/papers/{paper['id']}/file", headers=auth(admin_token))
    assert resp.status_code == 404
    assert "no PDF" in resp.json()["detail"]
    titles = [
        p["title"]
        for p in client.get(
            f"/api/libraries/{library_id}/papers?q=Paywalled", headers=auth(admin_token)
        ).json()
    ]
    assert "A Paywalled Classic" in titles

    # Same DOI again → duplicate.
    resp = client.post(
        f"/api/libraries/{library_id}/papers",
        json={"title": "Same Paper", "doi": "10.9999/CLOSED"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 409

    # Attach the PDF later; entry becomes a normal paper.
    resp = client.post(
        f"/api/papers/{paper['id']}/file",
        files={"file": ("classic.pdf", pdf_bytes("A Paywalled Classic"), "application/pdf")},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["file_path"]
    assert (library_dir / updated["file_path"]).is_file()
    resp = client.get(f"/api/papers/{paper['id']}/file", headers=auth(admin_token))
    assert resp.status_code == 200

    # A second attach is rejected.
    resp = client.post(
        f"/api/papers/{paper['id']}/file",
        files={"file": ("again.pdf", pdf_bytes("Again"), "application/pdf")},
        headers=auth(admin_token),
    )
    assert resp.status_code == 409


def test_resolver_keeps_paywalled_paper_as_fileless(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    library_id = create_library(client, admin_token, library_dir)
    meta = {
        "title": "Paywalled", "authors": ["A"], "year": 2024,
        "venue": None, "doi": "10.9999/closed", "arxiv_id": None, "abstract": None,
    }
    monkeypatch.setattr(
        resolver, "_crossref_metadata", lambda doi, timeout, **kw: dict(meta)
    )
    monkeypatch.setattr(resolver, "_unpaywall_pdf_url", lambda doi, email, timeout: None)

    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "10.9999/closed"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 404
    assert "attach one later" in resp.json()["detail"]

    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "10.9999/closed", "allow_fileless": True},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    paper = resp.json()
    assert paper["file_path"] == ""
    assert paper["doi"] == "10.9999/closed"
    assert paper["metadata_source"] == "resolver"

    # Resolving the same DOI again reports the duplicate up front.
    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "10.9999/closed"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 409


def test_publisher_metadata_fallback(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    library_id = create_library(client, admin_token, library_dir)
    client.put(
        "/api/server-settings",
        json={"elsevier_api_key": "k-123"},
        headers=auth(admin_token),
    )

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return ELSEVIER_PAYLOAD

    use_real_fetcher(monkeypatch, publishers, "_elsevier")
    monkeypatch.setattr(publishers.httpx, "get", lambda *a, **kw: FakeResponse())
    monkeypatch.setattr(resolver, "_crossref_metadata", lambda doi, timeout, **kw: None)
    monkeypatch.setattr(resolver, "_unpaywall_pdf_url", lambda doi, email, timeout: None)

    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "10.1016/j.paywalled.2019.03.001", "allow_fileless": True},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    paper = resp.json()
    assert paper["title"] == "A Paywalled Classic"
    assert paper["authors"] == ["Grace Hopper", "Katherine Johnson"]
    assert paper["year"] == 2019
    assert paper["venue"] == "Journal of Closed Access"
    assert paper["abstract"] == "The abstract publishers keep behind keys."


def test_publisher_parsers(monkeypatch):
    use_real_fetcher(monkeypatch, publishers, "_springer")
    use_real_fetcher(monkeypatch, publishers, "_ieee")
    springer = {
        "records": [
            {
                "title": "Springer Paper",
                "creators": [{"creator": "Ada Lovelace"}],
                "publicationName": "Nature Something",
                "publicationDate": "2021-07-01",
                "abstract": "Springer abstract.",
            }
        ]
    }
    ieee = {
        "articles": [
            {
                "title": "IEEE Paper",
                "authors": {"authors": [{"full_name": "Alan Turing"}]},
                "publication_year": 2020,
                "publication_title": "IEEE TPAMI",
                "abstract": "IEEE abstract.",
            }
        ]
    }

    class FakeResponse:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    import researchshelf.publishers as pub

    orig_get = pub.httpx.get
    try:
        pub.httpx.get = lambda url, **kw: FakeResponse(
            springer if "springernature" in url else ieee
        )
        meta = pub.fetch_metadata("10.1007/x", {"springer_api_key": "k"})
        assert meta["title"] == "Springer Paper"
        assert meta["authors"] == ["Ada Lovelace"]
        assert meta["year"] == 2021

        meta = pub.fetch_metadata("10.1109/x", {"ieee_api_key": "k"})
        assert meta["title"] == "IEEE Paper"
        assert meta["venue"] == "IEEE TPAMI"
        assert meta["abstract"] == "IEEE abstract."

        assert pub.fetch_metadata("10.1109/x", {}) is None  # no keys configured
    finally:
        pub.httpx.get = orig_get


def test_springer_parser_tolerates_null_creators(monkeypatch):
    use_real_fetcher(monkeypatch, publishers, "_springer")

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"records": [{"title": "No Creators Listed", "creators": None}]}

    monkeypatch.setattr(publishers.httpx, "get", lambda *a, **kw: FakeResponse())
    meta = publishers.fetch_metadata("10.1007/x", {"springer_api_key": "k"})
    assert meta["title"] == "No Creators Listed"
    assert meta["authors"] == []
