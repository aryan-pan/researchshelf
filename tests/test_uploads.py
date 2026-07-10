import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from conftest import auth, make_pdf
from test_api import create_library, create_member
from test_zotero_import import build_zotero_dir


def pdf_bytes(title: str) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata({"/Title": title})
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_upload_creates_papers_and_dedups(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    content = pdf_bytes("Uploaded Paper")

    report = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[
            ("files", ("my paper.pdf", content, "application/pdf")),
            ("files", ("notes.txt", b"not a pdf", "text/plain")),
        ],
        headers=auth(admin_token),
    ).json()
    assert len(report["added"]) == 1
    assert report["added"][0]["title"] == "Uploaded Paper"
    assert report["added"][0]["metadata_source"] == "upload"
    assert report["added"][0]["file_path"].startswith("uploads/")
    assert report["invalid"] == ["notes.txt"]

    # Same bytes again: duplicate, and no second file left behind.
    report = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", ("my paper.pdf", content, "application/pdf"))],
        headers=auth(admin_token),
    ).json()
    assert report["added"] == [] and report["duplicates"] == 1
    assert len(list((library_dir / "uploads").iterdir())) == 1

    # The uploaded file streams back and survives a rescan without doubling.
    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    assert len(papers) == 1
    resp = client.get(f"/api/papers/{papers[0]['id']}/file", headers=auth(admin_token))
    assert resp.status_code == 200 and resp.content.startswith(b"%PDF")
    scan = client.post(f"/api/libraries/{library_id}/scan", headers=auth(admin_token)).json()
    assert scan == {"added": 0, "skipped": 1, "errors": []}


def test_upload_requires_editor(client: TestClient, admin_token: str, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)
    viewer_token = create_member(client, admin_token, "viewer@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    resp = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", ("x.pdf", pdf_bytes("X"), "application/pdf"))],
        headers=auth(viewer_token),
    )
    assert resp.status_code == 403


def test_attachments_roundtrip(client: TestClient, admin_token: str, library_dir: Path):
    make_pdf(library_dir / "paper.pdf", title="Main Paper")
    library_id = create_library(client, admin_token, library_dir)
    client.post(f"/api/libraries/{library_id}/scan", headers=auth(admin_token))
    paper = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]

    created = client.post(
        f"/api/papers/{paper['id']}/attachments",
        files=[
            ("files", ("supplement.pdf", pdf_bytes("Supplement"), "application/pdf")),
            ("files", ("data.csv", b"a,b\n1,2\n", "text/csv")),
        ],
        headers=auth(admin_token),
    ).json()
    assert [a["filename"] for a in created] == ["supplement.pdf", "data.csv"]

    # Duplicate content on the same paper is skipped.
    again = client.post(
        f"/api/papers/{paper['id']}/attachments",
        files=[("files", ("data-copy.csv", b"a,b\n1,2\n", "text/csv"))],
        headers=auth(admin_token),
    ).json()
    assert again == []

    listed = client.get(
        f"/api/papers/{paper['id']}/attachments", headers=auth(admin_token)
    ).json()
    assert len(listed) == 2

    csv = next(a for a in listed if a["filename"] == "data.csv")
    resp = client.get(f"/api/attachments/{csv['id']}/file", headers=auth(admin_token))
    assert resp.status_code == 200 and resp.content == b"a,b\n1,2\n"

    # Attachment PDFs must not be indexed as papers by a rescan.
    scan = client.post(f"/api/libraries/{library_id}/scan", headers=auth(admin_token)).json()
    assert scan["added"] == 0

    assert (
        client.delete(f"/api/attachments/{csv['id']}", headers=auth(admin_token)).status_code
        == 204
    )
    listed = client.get(
        f"/api/papers/{paper['id']}/attachments", headers=auth(admin_token)
    ).json()
    assert [a["filename"] for a in listed] == ["supplement.pdf"]
    assert not (library_dir / "attachments" / f"paper-{paper['id']}" / "data.csv").exists()


def test_attachment_permissions(client: TestClient, admin_token: str, library_dir: Path):
    make_pdf(library_dir / "paper.pdf", title="Main Paper")
    library_id = create_library(client, admin_token, library_dir)
    client.post(f"/api/libraries/{library_id}/scan", headers=auth(admin_token))
    paper = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]
    attachment = client.post(
        f"/api/papers/{paper['id']}/attachments",
        files=[("files", ("s.pdf", pdf_bytes("S"), "application/pdf"))],
        headers=auth(admin_token),
    ).json()[0]

    viewer_token = create_member(client, admin_token, "viewer@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    assert (
        client.get(
            f"/api/attachments/{attachment['id']}/file", headers=auth(viewer_token)
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/papers/{paper['id']}/attachments",
            files=[("files", ("x.pdf", pdf_bytes("X"), "application/pdf"))],
            headers=auth(viewer_token),
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/attachments/{attachment['id']}", headers=auth(viewer_token)
        ).status_code
        == 403
    )


def test_zotero_archive_upload_and_collections(
    client: TestClient, admin_token: str, tmp_path: Path
):
    zotero_dir = build_zotero_dir(tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for path in zotero_dir.rglob("*"):
            if path.is_file():
                zf.write(path, f"Zotero/{path.relative_to(zotero_dir)}")

    library_dir = tmp_path / "papers"
    library_dir.mkdir()
    library_id = create_library(client, admin_token, library_dir)

    report = client.post(
        f"/api/libraries/{library_id}/import/zotero-archive",
        files=[("archive", ("zotero.zip", buffer.getvalue(), "application/zip"))],
        headers=auth(admin_token),
    ).json()
    assert report["imported"] == 1
    assert report["collections_created"] == 2

    collections = client.get(
        f"/api/libraries/{library_id}/collections", headers=auth(admin_token)
    ).json()
    by_name = {c["name"]: c for c in collections}
    assert set(by_name) == {"ML Theory", "Scaling"}
    assert by_name["Scaling"]["parent_id"] == by_name["ML Theory"]["id"]
    assert by_name["Scaling"]["paper_count"] == 1

    papers = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"collection_id": by_name["Scaling"]["id"]},
        headers=auth(admin_token),
    ).json()
    assert [p["title"] for p in papers] == ["Scaling Laws for Neural Language Models"]
    papers = client.get(
        f"/api/libraries/{library_id}/papers",
        params={"collection_id": by_name["ML Theory"]["id"]},
        headers=auth(admin_token),
    ).json()
    assert papers == []


def test_zotero_archive_rejects_garbage(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    resp = client.post(
        f"/api/libraries/{library_id}/import/zotero-archive",
        files=[("archive", ("junk.zip", b"not a zip", "application/zip"))],
        headers=auth(admin_token),
    )
    assert resp.status_code == 400
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("readme.txt", "no zotero here")
    resp = client.post(
        f"/api/libraries/{library_id}/import/zotero-archive",
        files=[("archive", ("z.zip", buffer.getvalue(), "application/zip"))],
        headers=auth(admin_token),
    )
    assert resp.status_code == 400
    assert "zotero.sqlite" in resp.json()["detail"]
