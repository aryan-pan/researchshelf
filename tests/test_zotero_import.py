import sqlite3
from pathlib import Path

from conftest import auth, make_pdf, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library

SCHEMA = """
CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
CREATE TABLE items (itemID INTEGER PRIMARY KEY, itemTypeID INT, key TEXT);
CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);
CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE itemData (itemID INT, fieldID INT, valueID INT);
CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT);
CREATE TABLE itemCreators (itemID INT, creatorID INT, creatorTypeID INT, orderIndex INT);
CREATE TABLE itemAttachments (itemID INTEGER PRIMARY KEY, parentItemID INT,
    contentType TEXT, path TEXT);
CREATE TABLE itemNotes (itemID INTEGER PRIMARY KEY, parentItemID INT, note TEXT);
CREATE TABLE collections (collectionID INTEGER PRIMARY KEY, collectionName TEXT,
    parentCollectionID INT);
CREATE TABLE collectionItems (collectionID INT, itemID INT);
"""


def build_zotero_dir(root: Path) -> Path:
    zotero_dir = root / "Zotero"
    storage = zotero_dir / "storage"
    zotero_dir.mkdir()

    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    conn.executescript(SCHEMA)
    conn.executemany(
        "INSERT INTO itemTypes VALUES (?, ?)",
        [(1, "journalArticle"), (2, "attachment"), (3, "note")],
    )
    # item 1: full paper with PDF, note, collection; attachment item 10; note item 20
    # item 2: paper without any PDF attachment
    # item 3: deleted paper with PDF
    conn.executemany(
        "INSERT INTO items VALUES (?, ?, ?)",
        [(1, 1, "AAAA1111"), (2, 1, "BBBB2222"), (3, 1, "CCCC3333"),
         (10, 2, "ATT10KEY"), (11, 2, "ATT11KEY"), (20, 3, "NOTE20KY")],
    )
    conn.execute("INSERT INTO deletedItems VALUES (3)")
    fields = {1: "title", 2: "date", 3: "DOI", 4: "abstractNote",
              5: "publicationTitle", 6: "extra"}
    conn.executemany("INSERT INTO fields VALUES (?, ?)", fields.items())
    values = {
        1: "Scaling Laws for Neural Language Models",
        2: "2020-01-23",
        3: "10.5555/scaling",
        4: "We study empirical scaling laws for language model performance.",
        5: "arXiv",
        6: "arXiv:2001.08361",
        7: "Ghost Paper Without PDF",
        8: "Deleted Paper",
    }
    conn.executemany("INSERT INTO itemDataValues VALUES (?, ?)", values.items())
    conn.executemany(
        "INSERT INTO itemData VALUES (?, ?, ?)",
        [(1, 1, 1), (1, 2, 2), (1, 3, 3), (1, 4, 4), (1, 5, 5), (1, 6, 6),
         (2, 1, 7), (3, 1, 8)],
    )
    conn.executemany(
        "INSERT INTO creators VALUES (?, ?, ?)",
        [(1, "Jared", "Kaplan"), (2, "Sam", "McCandlish")],
    )
    conn.executemany(
        "INSERT INTO itemCreators VALUES (?, ?, ?, ?)",
        [(1, 1, 1, 0), (1, 2, 1, 1)],
    )
    conn.executemany(
        "INSERT INTO itemAttachments VALUES (?, ?, ?, ?)",
        [(10, 1, "application/pdf", "storage:scaling-laws.pdf"),
         (11, 3, "application/pdf", "storage:deleted.pdf")],
    )
    conn.execute(
        "INSERT INTO itemNotes VALUES (20, 1, ?)",
        ("<p>Loss scales as a <b>power law</b>.</p><p>Compare with Chinchilla.</p>",),
    )
    conn.executemany(
        "INSERT INTO collections VALUES (?, ?, ?)",
        [(1, "ML Theory", None), (2, "Scaling", 1)],
    )
    conn.execute("INSERT INTO collectionItems VALUES (2, 1)")
    conn.commit()
    conn.close()

    make_pdf(storage / "ATT10KEY" / "scaling-laws.pdf", title="Scaling Laws")
    make_pdf(storage / "ATT11KEY" / "deleted.pdf", title="Deleted")
    return zotero_dir


def test_zotero_import(client: TestClient, admin_token: str, tmp_path: Path):
    zotero_dir = build_zotero_dir(tmp_path)
    library_dir = tmp_path / "papers"
    library_dir.mkdir()
    library_id = create_library(client, admin_token, library_dir)

    resp = client.post(
        f"/api/libraries/{library_id}/import/zotero",
        json={"zotero_dir": str(zotero_dir), "include_fileless": False},
        headers=auth(admin_token),
    )
    assert resp.status_code == 202
    report = wait_job(client, admin_token, resp.json())
    assert report == {
        "imported": 1,
        "duplicates": 0,
        "no_pdf": 1,
        "missing_files": 0,
        "notes_imported": 1,
        "collections_created": 2,
        "imported_without_pdf": 0,
    }

    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    assert len(papers) == 1
    paper = papers[0]
    assert paper["title"] == "Scaling Laws for Neural Language Models"
    assert paper["authors"] == ["Jared Kaplan", "Sam McCandlish"]
    assert paper["year"] == 2020
    assert paper["doi"] == "10.5555/scaling"
    assert paper["arxiv_id"] == "2001.08361"
    assert paper["venue"] == "arXiv"
    assert paper["metadata_source"] == "zotero"
    assert paper["has_note"] is True

    note = client.get(
        f"/api/papers/{paper['id']}/note", headers=auth(admin_token)
    ).json()
    assert "power law" in note["content_md"]
    assert "<p>" not in note["content_md"]

    # The copied file streams back, and it landed inside the library folder.
    resp = client.get(f"/api/papers/{paper['id']}/file", headers=auth(admin_token))
    assert resp.status_code == 200 and resp.content.startswith(b"%PDF")
    assert (library_dir / paper["file_path"]).is_file()

    # Re-import is a no-op thanks to hash dedup.
    resp = client.post(
        f"/api/libraries/{library_id}/import/zotero",
        json={"zotero_dir": str(zotero_dir)},
        headers=auth(admin_token),
    )
    report = wait_job(client, admin_token, resp.json())
    assert report["imported"] == 0 and report["duplicates"] == 1

    # A scan afterwards doesn't re-add the imported file either.
    report = scan(client, admin_token, library_id)
    assert report == {"added": 0, "skipped": 1, "errors": []}


def test_zotero_import_requires_valid_dir(
    client: TestClient, admin_token: str, tmp_path: Path
):
    library_dir = tmp_path / "papers"
    library_dir.mkdir()
    library_id = create_library(client, admin_token, library_dir)
    resp = client.post(
        f"/api/libraries/{library_id}/import/zotero",
        json={"zotero_dir": str(tmp_path / "nope")},
        headers=auth(admin_token),
    )
    assert resp.status_code == 400


def test_zotero_auto_sync(client: TestClient, admin_token: str, tmp_path: Path):
    from conftest import wait_job

    from researchshelf import sync as sync_module

    zotero_dir = build_zotero_dir(tmp_path)
    folder = tmp_path / "papers"
    folder.mkdir()
    library = client.post(
        "/api/libraries",
        json={"name": "Synced", "folder_path": str(folder)},
        headers=auth(admin_token),
    ).json()

    # Bad path is rejected with guidance.
    resp = client.put(
        f"/api/libraries/{library['id']}/sync",
        json={"zotero_dir": str(tmp_path / "nope")},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422

    configured = client.put(
        f"/api/libraries/{library['id']}/sync",
        json={"zotero_dir": str(zotero_dir), "interval_minutes": 30},
        headers=auth(admin_token),
    ).json()
    assert configured["interval_minutes"] == 30

    job = client.post(
        f"/api/libraries/{library['id']}/sync/run", headers=auth(admin_token)
    )
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["imported"] >= 1

    info = client.get(f"/api/libraries/{library['id']}/sync", headers=auth(admin_token)).json()
    assert info["last_synced_at"] is not None

    # The scheduler pass respects the interval: nothing is due right now.
    assert sync_module.run_due_syncs(client.app.state.sessionmaker) == 0

    # A second manual run is idempotent — everything counts as duplicate.
    job = client.post(
        f"/api/libraries/{library['id']}/sync/run", headers=auth(admin_token)
    ).json()
    report = wait_job(client, admin_token, job)
    assert report["imported"] == 0
    assert report["duplicates"] >= 1

    client.delete(f"/api/libraries/{library['id']}/sync", headers=auth(admin_token))
    assert (
        client.get(f"/api/libraries/{library['id']}/sync", headers=auth(admin_token)).json()
        is None
    )
