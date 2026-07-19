import json
from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_library
from test_uploads import pdf_bytes


def seed(client: TestClient, token: str, folder: Path, title="Attention Is All You Need"):
    library_id = create_library(client, token, folder)
    upload = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", ("a.pdf", pdf_bytes(title), "application/pdf"))],
        headers=auth(token),
    ).json()
    paper = upload["added"][0]
    client.patch(
        f"/api/papers/{paper['id']}",
        json={"title": title, "authors": ["Ashish Vaswani"], "year": 2017,
              "venue": "NeurIPS", "doi": "10.5555/attention"},
        headers=auth(token),
    )
    return library_id, paper


def test_csl_json_and_ris_export(client: TestClient, admin_token: str, library_dir: Path):
    library_id, _ = seed(client, admin_token, library_dir)
    csl = json.loads(
        client.get(f"/api/libraries/{library_id}/export.csl.json", headers=auth(admin_token)).text
    )
    assert csl == [
        {
            "id": "vaswani2017attention",
            "type": "article-journal",
            "title": "Attention Is All You Need",
            "author": [{"family": "Vaswani", "given": "Ashish"}],
            "issued": {"date-parts": [[2017]]},
            "container-title": "NeurIPS",
            "DOI": "10.5555/attention",
        }
    ]
    ris = client.get(f"/api/libraries/{library_id}/export.ris", headers=auth(admin_token)).text
    assert "TY  - JOUR" in ris
    assert "AU  - Ashish Vaswani" in ris
    assert "DO  - 10.5555/attention" in ris
    assert ris.rstrip().endswith("ER  -")


def test_collection_crud_and_membership(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id, paper = seed(client, admin_token, library_dir)
    parent = client.post(
        f"/api/libraries/{library_id}/collections",
        json={"name": "Transformers"},
        headers=auth(admin_token),
    ).json()
    child = client.post(
        f"/api/libraries/{library_id}/collections",
        json={"name": "Attention", "parent_id": parent["id"]},
        headers=auth(admin_token),
    ).json()
    assert child["parent_id"] == parent["id"]

    assert (
        client.put(
            f"/api/collections/{child['id']}/papers/{paper['id']}", headers=auth(admin_token)
        ).status_code
        == 204
    )
    assert client.get(
        f"/api/papers/{paper['id']}/collections", headers=auth(admin_token)
    ).json() == [child["id"]]
    filtered = client.get(
        f"/api/libraries/{library_id}/papers?collection_id={child['id']}",
        headers=auth(admin_token),
    ).json()
    assert [p["id"] for p in filtered] == [paper["id"]]

    renamed = client.patch(
        f"/api/collections/{child['id']}", json={"name": "Self-Attention"},
        headers=auth(admin_token),
    ).json()
    assert renamed["name"] == "Self-Attention"

    # Deleting the parent re-parents the child upward; papers stay.
    client.delete(f"/api/collections/{parent['id']}", headers=auth(admin_token))
    remaining = client.get(
        f"/api/libraries/{library_id}/collections", headers=auth(admin_token)
    ).json()
    assert [(c["name"], c["parent_id"]) for c in remaining] == [("Self-Attention", None)]
    client.delete(f"/api/collections/{child['id']}", headers=auth(admin_token))
    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    assert len(papers) == 1


def test_duplicate_detection_and_merge(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id, published = seed(client, admin_token, library_dir)
    # The preprint: a fileless entry matched by title (create-time dedup
    # only blocks DOI/arXiv matches), carrying its own state.
    preprint = client.post(
        f"/api/libraries/{library_id}/papers",
        json={"title": "Attention is all you need", "arxiv_id": "1706.03762",
              "tags": ["to-read"]},
        headers=auth(admin_token),
    ).json()
    client.put(
        f"/api/papers/{preprint['id']}/note",
        json={"content_md": "Preprint-era note."},
        headers=auth(admin_token),
    )
    # A second full-text copy, matched by normalized title.
    copy = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", ("copy.pdf", pdf_bytes("Attention Copy"), "application/pdf"))],
        headers=auth(admin_token),
    ).json()["added"][0]
    client.patch(
        f"/api/papers/{copy['id']}", json={"title": "Attention Is All You Need!"},
        headers=auth(admin_token),
    )

    groups = client.get(
        f"/api/libraries/{library_id}/duplicates", headers=auth(admin_token)
    ).json()
    assert len(groups) == 1
    assert {p["id"] for p in groups[0]} == {published["id"], preprint["id"], copy["id"]}

    merged = client.post(
        f"/api/libraries/{library_id}/duplicates/merge",
        json={"keep_id": published["id"],
              "merge_ids": [preprint["id"], copy["id"]]},
        headers=auth(admin_token),
    ).json()
    assert merged["arxiv_id"] == "1706.03762"  # gap filled from the preprint

    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    assert [p["id"] for p in papers] == [published["id"]]
    keeper = papers[0]
    assert keeper["tags"] == ["to-read"]
    note = client.get(
        f"/api/papers/{published['id']}/note", headers=auth(admin_token)
    ).json()
    assert note["content_md"] == "Preprint-era note."
    # The distinct PDF survived as an attachment.
    attachments = client.get(
        f"/api/papers/{published['id']}/attachments", headers=auth(admin_token)
    ).json()
    assert len(attachments) == 1

    assert (
        client.get(f"/api/libraries/{library_id}/duplicates", headers=auth(admin_token)).json()
        == []
    )
