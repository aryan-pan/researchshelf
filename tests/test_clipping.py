from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_library, create_member

CLIP = {
    "url": "https://blog.example.org/posts/attention-explained",
    "title": "Attention, explained",
    "authors": ["Ada Lovelace"],
    "year": 2025,
    "site": "Example Blog",
    "description": "A gentle walk through attention.",
    "selection": "Queries meet keys.\nValues carry content.",
    "text": "Attention lets every token look at every other. Queries meet keys.",
    "tags": ["explainer"],
}


def test_save_clip(client: TestClient, admin_token: str, tmp_path: Path):
    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    resp = client.post(f"/api/libraries/{library_id}/clips", json=CLIP, headers=auth(admin_token))
    assert resp.status_code == 201, resp.text
    paper = resp.json()
    assert paper["item_type"] == "webpage" and paper["details"]["url"] == CLIP["url"]
    assert paper["details"]["accessed"] and paper["venue"] == "Example Blog"
    assert paper["file_path"] == "" and paper["authors"] == ["Ada Lovelace"]

    [snapshot] = client.get(f"/api/papers/{paper['id']}/attachments",
                            headers=auth(admin_token)).json()
    assert snapshot["filename"].startswith("snapshot-") and snapshot["filename"].endswith(".md")
    [stored_path] = (folder / "attachments" / f"paper-{paper['id']}").glob("snapshot-*.md")
    stored = stored_path.read_text()
    assert stored.startswith("# Attention, explained") and CLIP["url"] in stored

    hits = client.get("/api/search/mine?q=queries", headers=auth(admin_token)).json()
    assert paper["id"] in [h["id"] for h in hits]
    note = client.get(f"/api/papers/{paper['id']}/note", headers=auth(admin_token)).json()
    assert note["content_md"].startswith("> Queries meet keys.\n> Values carry content.")
    tags = client.get(f"/api/papers/{paper['id']}/tags", headers=auth(admin_token)).json()
    assert tags == ["explainer"]

    again = client.post(f"/api/libraries/{library_id}/clips", json=CLIP, headers=auth(admin_token))
    assert again.status_code == 409 and "Already saved" in again.json()["detail"]

    bad = client.post(f"/api/libraries/{library_id}/clips",
                      json={**CLIP, "url": "javascript:alert(1)"}, headers=auth(admin_token))
    assert bad.status_code == 422

    outsider = create_member(client, admin_token, "out@lab.edu")
    resp = client.post(f"/api/libraries/{library_id}/clips",
                       json={**CLIP, "url": "https://example.org/x"}, headers=auth(outsider))
    assert resp.status_code == 404
