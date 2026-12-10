"""Import a Zotero library from its data directory (zotero.sqlite + storage/).

Reads the same on-disk data that Zotero itself (and tools like zotsite) use,
so an import needs no export step: point it at the Zotero data folder, and
items with PDF attachments become papers with their metadata, child notes
become the importing user's notes, and collections are preserved.
"""

import hashlib
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import fts
from .ingest import set_paper_tags
from .models import Collection, CollectionPaper, Library, Note, Paper
from .removal import removed_hashes

ARXIV_RE = re.compile(r"ar[xX]iv[:./\s]+(\d{4}\.\d{4,5})", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
TAG_RE = re.compile(r"<[^>]+>")

VENUE_FIELDS = ("publicationTitle", "proceedingsTitle", "conferenceName", "bookTitle")


@dataclass
class ZoteroItem:
    item_id: int
    key: str
    fields: dict[str, str] = field(default_factory=dict)
    creators: list[str] = field(default_factory=list)
    pdf_path: Path | None = None
    notes: list[str] = field(default_factory=list)
    collection_ids: list[int] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


def import_zotero(
    db: Session, library: Library, zotero_dir: Path, user_id: int, confine: bool = False
) -> dict:
    """Import from a Zotero data directory. ``confine`` keeps every copied
    PDF inside ``zotero_dir`` (uploaded archives): a crafted zotero.sqlite
    can otherwise name linked files or ``storage:../`` paths anywhere on the
    server."""
    zotero_dir = zotero_dir.expanduser().resolve()
    sqlite_file = zotero_dir / "zotero.sqlite"
    if not sqlite_file.is_file():
        raise FileNotFoundError(f"no zotero.sqlite in {zotero_dir}")

    items, collections = _read_zotero_data(sqlite_file, zotero_dir / "storage")

    library_root = Path(library.folder_path).resolve()
    dest_root = library_root / "zotero"
    known_hashes = removed_hashes(db, library.id) | set(
        db.scalars(select(Paper.file_sha256).where(Paper.library_id == library.id)).all()
    )

    imported = duplicates = no_pdf = missing_files = notes_imported = 0
    collection_map: dict[int, Collection] = {}

    for item in items:
        if item.pdf_path is None:
            no_pdf += 1
            continue
        if not item.pdf_path.is_file() or (
            confine and not item.pdf_path.resolve().is_relative_to(zotero_dir)
        ):
            missing_files += 1
            continue
        file_hash = _sha256(item.pdf_path)
        if file_hash in known_hashes:
            duplicates += 1
            continue

        dest_root.mkdir(parents=True, exist_ok=True)
        dest = _unique_destination(dest_root, item.pdf_path.name)
        shutil.copy2(item.pdf_path, dest)

        extra = item.fields.get("extra", "")
        arxiv_match = ARXIV_RE.search(extra) or ARXIV_RE.search(item.fields.get("url", ""))
        year_match = YEAR_RE.search(item.fields.get("date", ""))

        paper = Paper(
            library_id=library.id,
            title=item.fields.get("title", "") or dest.stem,
            year=int(year_match.group()) if year_match else None,
            venue=next((item.fields[f] for f in VENUE_FIELDS if item.fields.get(f)), None),
            doi=item.fields.get("DOI") or None,
            arxiv_id=arxiv_match.group(1) if arxiv_match else None,
            abstract=item.fields.get("abstractNote") or None,
            file_path=dest.relative_to(library_root).as_posix(),
            file_sha256=file_hash,
            file_size=dest.stat().st_size,
            metadata_source="zotero",
        )
        paper.authors = item.creators
        db.add(paper)
        db.flush()
        known_hashes.add(file_hash)
        imported += 1

        fts.index_pdf(db, paper.id, dest)
        if item.tags:
            set_paper_tags(db, paper, item.tags)

        note_text = "\n\n---\n\n".join(_html_to_text(n) for n in item.notes if n.strip())
        if note_text.strip():
            db.add(Note(user_id=user_id, paper_id=paper.id, content_md=note_text))
            notes_imported += 1

        for zotero_cid in item.collection_ids:
            collection = _ensure_collection(
                db, library, zotero_cid, collections, collection_map
            )
            if collection:
                db.add(CollectionPaper(collection_id=collection.id, paper_id=paper.id))

        # Commit in batches so progress survives interruption and write
        # locks stay short during large imports.
        if imported % 20 == 0:
            db.commit()

    db.commit()
    return {
        "imported": imported,
        "duplicates": duplicates,
        "no_pdf": no_pdf,
        "missing_files": missing_files,
        "notes_imported": notes_imported,
        "collections_created": len(collection_map),
    }


def _read_zotero_data(
    sqlite_file: Path, storage_dir: Path
) -> tuple[list[ZoteroItem], dict[int, tuple[str, int | None]]]:
    # Zotero holds a lock on its live database, so query a snapshot copy.
    # A TemporaryDirectory (not NamedTemporaryFile) so the copy can be opened
    # by name on Windows; as_uri() so drive letters survive the sqlite URI.
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "zotero.sqlite"
        shutil.copyfile(sqlite_file, snapshot)
        conn = sqlite3.connect(f"{snapshot.as_uri()}?mode=ro", uri=True)
        try:
            items = _query_items(conn, storage_dir)
            collections = {
                cid: (name, parent)
                for cid, name, parent in conn.execute(
                    "SELECT collectionID, collectionName, parentCollectionID FROM collections"
                )
            }
        finally:
            conn.close()
    return items, collections


def _query_items(conn: sqlite3.Connection, storage_dir: Path) -> list[ZoteroItem]:
    deleted = {row[0] for row in conn.execute("SELECT itemID FROM deletedItems")}

    items: dict[int, ZoteroItem] = {}
    for item_id, key in conn.execute(
        """SELECT i.itemID, i.key FROM items i
           JOIN itemTypes t ON t.itemTypeID = i.itemTypeID
           WHERE t.typeName NOT IN ('attachment', 'note', 'annotation')"""
    ):
        if item_id not in deleted:
            items[item_id] = ZoteroItem(item_id=item_id, key=key)

    for item_id, name, value in conn.execute(
        """SELECT d.itemID, f.fieldName, v.value FROM itemData d
           JOIN fields f ON f.fieldID = d.fieldID
           JOIN itemDataValues v ON v.valueID = d.valueID"""
    ):
        if item_id in items:
            items[item_id].fields[name] = value

    for item_id, first, last in conn.execute(
        """SELECT ic.itemID, c.firstName, c.lastName FROM itemCreators ic
           JOIN creators c ON c.creatorID = ic.creatorID
           ORDER BY ic.itemID, ic.orderIndex"""
    ):
        if item_id in items:
            name = " ".join(part for part in (first, last) if part)
            if name:
                items[item_id].creators.append(name)

    for parent_id, att_key, path, att_id in conn.execute(
        """SELECT a.parentItemID, i.key, a.path, a.itemID FROM itemAttachments a
           JOIN items i ON i.itemID = a.itemID
           WHERE a.contentType = 'application/pdf' AND a.parentItemID IS NOT NULL"""
    ):
        item = items.get(parent_id)
        if item is None or item.pdf_path is not None or att_id in deleted:
            continue
        if path and path.startswith("storage:"):
            item.pdf_path = storage_dir / att_key / path.removeprefix("storage:")
        elif path and Path(path).is_absolute():
            item.pdf_path = Path(path)

    for parent_id, note in conn.execute(
        "SELECT parentItemID, note FROM itemNotes WHERE parentItemID IS NOT NULL"
    ):
        if parent_id in items and note:
            items[parent_id].notes.append(note)

    for collection_id, item_id in conn.execute(
        "SELECT collectionID, itemID FROM collectionItems"
    ):
        if item_id in items:
            items[item_id].collection_ids.append(collection_id)

    try:
        tag_rows = conn.execute(
            """SELECT it.itemID, t.name FROM itemTags it
               JOIN tags t ON t.tagID = it.tagID"""
        ).fetchall()
    except sqlite3.OperationalError:
        tag_rows = []
    for item_id, tag_name in tag_rows:
        if item_id in items and tag_name:
            items[item_id].tags.append(tag_name)

    return list(items.values())


def _ensure_collection(
    db: Session,
    library: Library,
    zotero_cid: int,
    zotero_collections: dict[int, tuple[str, int | None]],
    cache: dict[int, Collection],
) -> Collection | None:
    if zotero_cid in cache:
        return cache[zotero_cid]
    entry = zotero_collections.get(zotero_cid)
    if entry is None:
        return None
    name, parent_cid = entry
    parent = (
        _ensure_collection(db, library, parent_cid, zotero_collections, cache)
        if parent_cid
        else None
    )
    existing = db.scalar(
        select(Collection).where(
            Collection.library_id == library.id,
            Collection.name == name,
            Collection.parent_id == (parent.id if parent else None),
        )
    )
    collection = existing or Collection(
        library_id=library.id, name=name, parent_id=parent.id if parent else None
    )
    if existing is None:
        db.add(collection)
        db.flush()
    cache[zotero_cid] = collection
    return collection


def _unique_destination(dest_root: Path, filename: str) -> Path:
    dest = dest_root / filename
    counter = 2
    while dest.exists():
        dest = dest_root / f"{Path(filename).stem}-{counter}{Path(filename).suffix}"
        counter += 1
    return dest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _html_to_text(html: str) -> str:
    text = re.sub(r"</(p|div|li|h[1-6])>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = TAG_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
