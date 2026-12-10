"""Library folder scanning: find PDFs, dedup by hash, extract + enrich metadata."""

import hashlib
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import fts
from .config import Settings
from .metadata import enrich_from_crossref, extract_local
from .models import Library, Paper
from .removal import removed_hashes

logger = logging.getLogger(__name__)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_library(db: Session, library: Library, settings: Settings) -> dict:
    """Scan the library folder for PDFs and index anything new.

    Idempotent: files already indexed (same sha256 in this library) are
    skipped, so renames/moves inside the folder don't duplicate papers.
    """
    root = Path(library.folder_path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"library folder does not exist: {root}")

    known_hashes = set(
        db.scalars(select(Paper.file_sha256).where(Paper.library_id == library.id)).all()
    ) | removed_hashes(db, library.id)
    added, skipped, errors = 0, 0, []
    indexed_now: set[int] = set()

    # The attachments tree holds supplementary files tied to existing papers,
    # so it must not be indexed as new papers.
    attachments_root = root / "attachments"
    pdf_paths = sorted(
        p
        for p in root.rglob("*")
        if p.is_file()
        and p.suffix.lower() == ".pdf"
        and not p.is_relative_to(attachments_root)
    )
    for pdf_path in pdf_paths:
        try:
            file_hash = sha256_file(pdf_path)
        except OSError as exc:
            errors.append(f"{pdf_path.name}: {exc}")
            continue
        if file_hash in known_hashes:
            skipped += 1
            continue

        meta = extract_local(pdf_path)
        meta = enrich_from_crossref(meta, settings)

        paper = Paper(
            library_id=library.id,
            title=meta.title or pdf_path.stem,
            year=meta.year,
            venue=meta.venue,
            doi=meta.doi,
            arxiv_id=meta.arxiv_id,
            abstract=meta.abstract,
            file_path=pdf_path.relative_to(root).as_posix(),
            file_sha256=file_hash,
            file_size=pdf_path.stat().st_size,
            metadata_source=meta.source,
        )
        paper.authors = meta.authors
        db.add(paper)
        db.flush()
        fts.index_pdf(db, paper.id, pdf_path)
        indexed_now.add(paper.id)
        known_hashes.add(file_hash)
        added += 1
        # Commit in batches so the write lock stays short. A single
        # transaction spanning the whole scan blocks every other writer in
        # the process — a teammate saving a note during a long scan (or an
        # unattended watch scan) would 500 with "database is locked" and lose
        # what they typed. Same reasoning as the Zotero importer.
        if added % 20 == 0:
            db.commit()

    _backfill_fts(db, library, skip_ids=indexed_now)
    db.commit()
    return {"added": added, "skipped": skipped, "errors": errors}


def _backfill_fts(db: Session, library: Library, skip_ids: set[int] | None = None) -> None:
    """Index full text for papers that predate the search index.

    `skip_ids` are papers this scan just indexed — re-extracting them would
    double the work of every scan.
    """
    indexed = fts.indexed_paper_ids(db) | (skip_ids or set())
    root = Path(library.folder_path).resolve()
    rows = db.execute(
        select(Paper.id, Paper.file_path).where(Paper.library_id == library.id)
    ).all()
    for paper_id, file_path in rows:
        if paper_id in indexed:
            continue
        pdf_path = root / file_path
        if pdf_path.is_file():
            fts.index_pdf(db, paper_id, pdf_path)
