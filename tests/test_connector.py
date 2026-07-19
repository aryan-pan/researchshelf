from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_uploads import pdf_bytes

from researchshelf import connector
from researchshelf.config import Settings
from researchshelf.main import create_app

ITEM = {
    "id": "item-1",
    "itemType": "journalArticle",
    "title": "Reformer: The Efficient Transformer",
    "creators": [
        {"firstName": "Nikita", "lastName": "Kitaev", "creatorType": "author"},
        {"firstName": "Lukasz", "lastName": "Kaiser", "creatorType": "author"},
    ],
    "date": "2020-04-26",
    "DOI": "10.5555/reformer",
    "url": "https://arxiv.org/abs/2001.04451",
    "abstractNote": "LSH attention reduces attention cost.",
    "publicationTitle": "ICLR",
    "tags": [{"tag": "attention"}],
    "attachments": [{"title": "Full Text PDF", "mimeType": "application/pdf"}],
}


@pytest.fixture
def relay_setup(tmp_path: Path):
    server_app = create_app(Settings(data_dir=tmp_path / "data", crossref_enabled=False))
    server = TestClient(server_app)
    server.post(
        "/api/auth/register",
        json={"email": "a@lab.edu", "name": "A", "password": "secret123"},
    )
    token = server.post(
        "/api/auth/login", json={"email": "a@lab.edu", "password": "secret123"}
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    folder = tmp_path / "papers"
    folder.mkdir()
    library = server.post(
        "/api/libraries",
        json={"name": "Capture Library", "folder_path": str(folder)},
        headers=headers,
    ).json()

    relay_app = connector.build_app(
        "http://testserver",
        token,
        library["id"],
        transport=httpx.ASGITransport(app=server_app),
    )
    return TestClient(relay_app), server, headers, library["id"]


def test_ping_and_collection(relay_setup):
    relay, _, _, library_id = relay_setup
    resp = relay.get("/connector/ping")
    assert resp.status_code == 200
    assert resp.headers["X-Zotero-Version"]

    resp = relay.post("/connector/ping", json={})
    assert "prefs" in resp.json()

    resp = relay.post("/connector/getSelectedCollection", json={})
    body = resp.json()
    assert body["libraryName"] == "Capture Library"
    assert body["libraryID"] == library_id
    assert body["editable"] is True


def test_capture_flow_saves_paper_with_metadata(relay_setup):
    relay, server, headers, library_id = relay_setup

    resp = relay.post(
        "/connector/saveItems", json={"items": [ITEM], "sessionID": "s1"}
    )
    assert resp.status_code == 201

    resp = relay.post(
        "/connector/saveAttachment",
        content=pdf_bytes("Reformer"),
        headers={
            "Content-Type": "application/pdf",
            "X-Metadata": '{"sessionID": "s1", "parentItemID": "item-1", '
            '"title": "Full Text PDF", "url": "https://arxiv.org/pdf/2001.04451"}',
        },
    )
    assert resp.status_code == 201

    papers = server.get(f"/api/libraries/{library_id}/papers", headers=headers).json()
    assert len(papers) == 1
    paper = papers[0]
    assert paper["title"] == "Reformer: The Efficient Transformer"
    assert paper["authors"] == ["Nikita Kitaev", "Lukasz Kaiser"]
    assert paper["year"] == 2020
    assert paper["doi"] == "10.5555/reformer"
    assert paper["arxiv_id"] == "2001.04451"
    assert paper["venue"] == "ICLR"
    assert paper["tags"] == ["attention"]

    # Tag added in the connector popup lands on the saved paper.
    relay.post("/connector/updateSession", json={"sessionID": "s1", "tags": "to-read"})
    tags = server.get(f"/api/papers/{paper['id']}/tags", headers=headers).json()
    assert tags == ["attention", "to-read"]

    progress = relay.post("/connector/sessionProgress", json={"sessionID": "s1"}).json()
    assert progress["done"] is True
    assert progress["items"][0]["progress"] == 100

    # A page snapshot lands as an attachment on the captured paper.
    resp = relay.post(
        "/connector/saveSnapshot",
        json={"sessionID": "s1", "url": ITEM["url"],
              "snapshotContent": "<html><body>the page as captured</body></html>"},
    )
    assert resp.status_code == 201
    assert (
        len(server.get(f"/api/libraries/{library_id}/papers", headers=headers).json())
        == 1
    )
    attachments = server.get(
        f"/api/papers/{paper['id']}/attachments", headers=headers
    ).json()
    assert [a["filename"] for a in attachments] == ["snapshot.html"]


def test_capture_without_pdf_becomes_fileless_entry(relay_setup):
    relay, server, headers, library_id = relay_setup
    item = {
        **ITEM,
        "id": "item-2",
        "title": "Abstract-Only Capture",
        "DOI": "10.5555/abstract-only",
        "attachments": [],  # the page offered no PDF
    }
    relay.post("/connector/saveItems", json={"items": [item], "sessionID": "s2"})
    progress = relay.post("/connector/sessionProgress", json={"sessionID": "s2"}).json()
    assert progress["done"] is True

    papers = server.get(f"/api/libraries/{library_id}/papers", headers=headers).json()
    assert len(papers) == 1
    paper = papers[0]
    assert paper["title"] == "Abstract-Only Capture"
    assert paper["doi"] == "10.5555/abstract-only"
    assert paper["file_path"] == ""
    assert paper["tags"] == ["attention"]

    # Polling again must not duplicate the entry.
    relay.post("/connector/sessionProgress", json={"sessionID": "s2"})
    assert (
        len(server.get(f"/api/libraries/{library_id}/papers", headers=headers).json())
        == 1
    )


def test_standalone_pdf_capture(relay_setup):
    relay, server, headers, library_id = relay_setup
    resp = relay.post(
        "/connector/saveStandaloneAttachment",
        content=pdf_bytes("Direct PDF Capture"),
        headers={
            "Content-Type": "application/pdf",
            "X-Metadata": '{"url": "https://example.org/x.pdf", "title": "Direct PDF Capture"}',
        },
    )
    assert resp.status_code == 201
    papers = server.get(f"/api/libraries/{library_id}/papers", headers=headers).json()
    assert [p["title"] for p in papers] == ["Direct PDF Capture"]
