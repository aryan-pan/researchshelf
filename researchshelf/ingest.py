"""Shared ingestion for PDFs that arrive as uploaded bytes."""

import hashlib
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import fts
from .config import Settings
from .metadata import enrich_from_crossref, extract_local
from .models import Library, Paper, PaperTag, Tag

UPLOADS_DIR = "uploads"
ATTACHMENTS_DIR = "attachments"


def safe_filename(name: str | None, default: str = "upload.pdf") -> str:
    name = Path(name or default).name
    name = re.sub(r"[^\w.\-() \[\]]", "_", name).strip().strip(".") or default
    return name[:150]


def unique_destination(dest_root: Path, filename: str) -> Path:
    dest = dest_root / filename
    counter = 2
    while dest.exists():
        dest = dest_root / f"{Path(filename).stem}-{counter}{Path(filename).suffix}"
        counter += 1
    return dest


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def set_paper_tags(db: Session, paper: Paper, names: list[str]) -> None:
    """Replace a paper's tags, creating library tags as needed."""
    wanted = []
    seen = set()
    for name in names:
        name = " ".join(name.split())[:100]
        if name and name.lower() not in seen:
            seen.add(name.lower())
            wanted.append(name)
    for link in db.scalars(select(PaperTag).where(PaperTag.paper_id == paper.id)):
        db.delete(link)
    db.flush()
    for name in wanted:
        tag = db.scalar(
            select(Tag).where(Tag.library_id == paper.library_id, Tag.name == name)
        )
        if tag is None:
            tag = Tag(library_id=paper.library_id, name=name)
            db.add(tag)
            db.flush()
        db.add(PaperTag(paper_id=paper.id, tag_id=tag.id))


def ingest_pdf(
    db: Session,
    library: Library,
    content: bytes,
    filename: str | None,
    settings: Settings,
) -> Paper | None:
    """Store an uploaded PDF in the library folder and index it through the
    same extract/enrich pipeline as a scan. Returns None for a duplicate
    (same content already in the library)."""
    file_hash = sha256_bytes(content)
    exists = db.scalar(
        select(Paper.id).where(
            Paper.library_id == library.id, Paper.file_sha256 == file_hash
        )
    )
    if exists:
        return None

    library_root = Path(library.folder_path).resolve()
    dest_root = library_root / UPLOADS_DIR
    dest_root.mkdir(parents=True, exist_ok=True)
    dest = unique_destination(dest_root, safe_filename(filename))
    dest.write_bytes(content)

    meta = extract_local(dest)
    meta = enrich_from_crossref(meta, settings)
    paper = Paper(
        library_id=library.id,
        title=meta.title or dest.stem,
        year=meta.year,
        venue=meta.venue,
        doi=meta.doi,
        arxiv_id=meta.arxiv_id,
        abstract=meta.abstract,
        file_path=dest.relative_to(library_root).as_posix(),
        file_sha256=file_hash,
        file_size=dest.stat().st_size,
        metadata_source=meta.source if meta.source != "scan" else "upload",
    )
    paper.authors = meta.authors
    db.add(paper)
    db.flush()
    fts.index_pdf(db, paper.id, dest)
    return paper
