from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_library
from test_citations import refresh_citations
from test_uploads import pdf_bytes

from researchshelf import citations, grobid

TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <text><back><div><listBibl>
    <biblStruct>
      <analytic>
        <title level="a" type="main">Attention Is All You Need</title>
        <idno type="DOI">10.5555/attention</idno>
        <idno type="arXiv">arXiv:1706.03762</idno>
      </analytic>
      <monogr>
        <title level="j">NeurIPS</title>
        <imprint><date when="2017-06-12" /></imprint>
      </monogr>
    </biblStruct>
    <biblStruct>
      <monogr>
        <title level="m">A Book With No Identifiers</title>
        <imprint><date>1998</date></imprint>
      </monogr>
    </biblStruct>
  </listBibl></div></back></text>
</TEI>
"""


def test_parse_tei_references():
    refs = grobid.parse_tei_references(TEI)
    assert refs == [
        {
            "doi": "10.5555/attention",
            "arxiv_id": "1706.03762",
            "title": "Attention Is All You Need",
            "year": 2017,
        },
        {"doi": None, "arxiv_id": None, "title": "A Book With No Identifiers", "year": 1998},
    ]


def test_refresh_falls_back_to_grobid(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    library_id = create_library(client, admin_token, library_dir)
    files = [
        ("files", ("citing.pdf", pdf_bytes("A Survey"), "application/pdf")),
        ("files", ("cited.pdf", pdf_bytes("Attention"), "application/pdf")),
    ]
    upload = client.post(
        f"/api/libraries/{library_id}/upload", files=files, headers=auth(admin_token)
    ).json()
    citing, cited = upload["added"]
    client.patch(
        f"/api/papers/{cited['id']}",
        json={"doi": "10.5555/attention"},
        headers=auth(admin_token),
    )

    client.put(
        "/api/server-settings",
        json={"grobid_url": "http://grobid:8070"},
        headers=auth(admin_token),
    )
    monkeypatch.setattr(citations, "fetch_references_s2", lambda *a, **kw: None)
    monkeypatch.setattr(
        citations.grobid,
        "extract_references",
        lambda pdf, url, timeout=120: grobid.parse_tei_references(TEI),
    )

    report = refresh_citations(
        client, admin_token, f"/api/libraries/{library_id}/citations/refresh"
    )
    # Both papers went through GROBID (neither had an id for S2).
    assert report["papers_updated"] == 2
    assert report["failed"] == 0

    graph = client.get(
        f"/api/libraries/{library_id}/graph", headers=auth(admin_token)
    ).json()
    assert {"source": citing["id"], "target": cited["id"]} in graph["edges"]

    refs = client.get(
        f"/api/papers/{citing['id']}/references", headers=auth(admin_token)
    ).json()
    assert any(r["doi"] == "10.5555/attention" for r in refs)


def test_refresh_without_grobid_skips_unidentified_papers(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    library_id = create_library(client, admin_token, library_dir)
    client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", ("p.pdf", pdf_bytes("No Ids Here"), "application/pdf"))],
        headers=auth(admin_token),
    )
    monkeypatch.setattr(citations, "fetch_references_s2", lambda *a, **kw: None)
    report = refresh_citations(
        client, admin_token, f"/api/libraries/{library_id}/citations/refresh"
    )
    assert report == {"papers_updated": 0, "references_added": 0, "failed": 0}
