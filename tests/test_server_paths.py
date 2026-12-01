"""Only server admins may point ResearchShelf at a path on the server:
otherwise any member could scan, import or serve files from anywhere the
server process can read."""

import io
import sqlite3
import zipfile
from pathlib import Path

from conftest import auth, make_pdf, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member
from test_zotero_import import build_zotero_dir


def _private_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "someone-elses-pdfs"
    folder.mkdir()
    make_pdf(folder / "private.pdf", title="Private Server Document")
    return folder


def test_member_cannot_create_library_on_a_server_path(
    client: TestClient, admin_token: str, tmp_path: Path
):
    member = create_member(client, admin_token, "member@lab.edu")
    folder = _private_folder(tmp_path)

    for body in (
        {"name": "Peek", "folder_path": str(folder)},
        {"name": "Peek", "folder_path": str(tmp_path / "new"), "create_folder": True},
    ):
        resp = client.post("/api/libraries", json=body, headers=auth(member))
        assert resp.status_code == 403, resp.text
        assert "server admin" in resp.json()["detail"]
    assert not (tmp_path / "new").exists()
    assert client.get("/api/libraries", headers=auth(member)).json() == []

    managed = client.post(
        "/api/libraries", json={"name": "Mine", "folder_path": "  "}, headers=auth(member)
    )
    assert managed.status_code == 201
    managed_folder = Path(managed.json()["folder_path"])
    assert managed_folder.is_relative_to((tmp_path / "data").resolve())

    admin_lib = client.post(
        "/api/libraries", json={"name": "Shared", "folder_path": str(folder)},
        headers=auth(admin_token),
    )
    assert admin_lib.status_code == 201


def test_member_cannot_move_library_to_a_server_path(
    client: TestClient, admin_token: str, tmp_path: Path
):
    member = create_member(client, admin_token, "owner@lab.edu")
    folder = _private_folder(tmp_path)
    library = client.post(
        "/api/libraries", json={"name": "Mine"}, headers=auth(member)
    ).json()

    moved = client.patch(
        f"/api/libraries/{library['id']}",
        json={"folder_path": str(folder)},
        headers=auth(member),
    )
    assert moved.status_code == 403, moved.text
    assert scan(client, member, library["id"])["added"] == 0

    # Renaming while echoing the current folder back (what the settings
    # form sends) still works.
    renamed = client.patch(
        f"/api/libraries/{library['id']}",
        json={"name": "Renamed", "folder_path": library["folder_path"]},
        headers=auth(member),
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Renamed"
    assert renamed.json()["folder_path"] == library["folder_path"]

    by_admin = client.patch(
        f"/api/libraries/{library['id']}",
        json={"folder_path": str(folder)},
        headers=auth(admin_token),
    )
    assert by_admin.status_code == 200


def test_member_cannot_import_or_sync_zotero_from_a_server_path(
    client: TestClient, admin_token: str, tmp_path: Path
):
    member = create_member(client, admin_token, "zot@lab.edu")
    zotero_dir = build_zotero_dir(tmp_path)
    library_id = create_library(client, member, tmp_path / "empty")

    resp = client.post(
        f"/api/libraries/{library_id}/import/zotero",
        json={"zotero_dir": str(zotero_dir)},
        headers=auth(member),
    )
    assert resp.status_code == 403, resp.text
    resp = client.put(
        f"/api/libraries/{library_id}/sync",
        json={"zotero_dir": str(zotero_dir), "interval_minutes": 60},
        headers=auth(member),
    )
    assert resp.status_code == 403, resp.text
    assert client.get(f"/api/libraries/{library_id}/sync", headers=auth(member)).json() is None
    assert client.get(f"/api/libraries/{library_id}/papers", headers=auth(member)).json() == []


def _crafted_archive(tmp_path: Path, outside: Path) -> bytes:
    """A Zotero archive whose attachments point outside the archive: one
    absolute linked file and one storage path climbing out with ../."""
    zotero_dir = build_zotero_dir(tmp_path)
    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    conn.execute(
        "UPDATE itemAttachments SET path = ? WHERE itemID = 10", (str(outside),)
    )
    conn.execute("INSERT INTO items VALUES (12, 2, 'ATT12KEY')")
    conn.execute(
        "INSERT INTO itemAttachments VALUES (12, 2, 'application/pdf', ?)",
        ("storage:../../../../../../../../.." + str(outside),),
    )
    conn.commit()
    conn.close()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for file in zotero_dir.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(zotero_dir.parent).as_posix())
    return buffer.getvalue()


def test_zotero_archive_cannot_pull_in_server_files(
    client: TestClient, admin_token: str, tmp_path: Path
):
    member = create_member(client, admin_token, "uploader@lab.edu")
    outside = tmp_path / "server-only" / "secret.pdf"
    make_pdf(outside, title="Server Only Secret")
    (tmp_path / "zot").mkdir()
    archive = _crafted_archive(tmp_path / "zot", outside)
    library_id = create_library(client, member, tmp_path / "empty")

    resp = client.post(
        f"/api/libraries/{library_id}/import/zotero-archive",
        files={"archive": ("zotero.zip", archive, "application/zip")},
        headers=auth(member),
    )
    assert resp.status_code == 202, resp.text
    report = wait_job(client, member, resp.json())
    assert report["imported"] == 0
    assert report["missing_files"] == 2
    assert client.get(f"/api/libraries/{library_id}/papers", headers=auth(member)).json() == []
