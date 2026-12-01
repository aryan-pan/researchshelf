"""Full-text search over paper PDFs, backed by SQLite FTS5.

Text is extracted at ingest time (scan, upload, Zotero import) and stored in
a virtual table; searches AND together quoted terms so user input can never
break the FTS query syntax.
"""

import logging
import re
from pathlib import Path

from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .server_settings import get_int
from .settings_registry import default_value

logger = logging.getLogger(__name__)

MAX_CHARS = default_value("fts_max_chars")

# pypdf can emit lone UTF-16 surrogates and NUL bytes from malformed PDFs;
# SQLite refuses to store either, so scrub before indexing.
_UNSTORABLE = re.compile(r"[\ud800-\udfff\x00]")


def ensure_fts(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS paper_fts "
                "USING fts5(content, paper_id UNINDEXED)"
            )
        )


def scrub(content: str, max_chars: int = MAX_CHARS) -> str:
    """Strip characters SQLite can't store and cap length. Any text headed
    into the FTS index (extracted or OCR'd) must go through this."""
    return _UNSTORABLE.sub("", content)[:max_chars]


def extract_text(pdf_path: Path, max_chars: int = MAX_CHARS) -> str:
    try:
        reader = PdfReader(pdf_path)
    except Exception as exc:
        logger.info("fts: unreadable PDF %s: %s", pdf_path, exc)
        return ""
    chunks: list[str] = []
    total = 0
    for page in reader.pages:
        try:
            chunk = page.extract_text() or ""
        except Exception:
            continue
        chunks.append(chunk)
        total += len(chunk)
        if total >= max_chars:
            break
    return scrub("\n".join(chunks), max_chars)


def index_paper(db: Session, paper_id: int, content: str) -> None:
    db.execute(text("DELETE FROM paper_fts WHERE paper_id = :p"), {"p": paper_id})
    if content.strip():
        db.execute(
            text("INSERT INTO paper_fts (content, paper_id) VALUES (:c, :p)"),
            {"c": content, "p": paper_id},
        )


def index_pdf(db: Session, paper_id: int, pdf_path: Path) -> None:
    """Index a paper's text; indexing failures must never break ingestion."""
    try:
        index_paper(db, paper_id, extract_text(pdf_path, get_int(db, "fts_max_chars")))
    except Exception as exc:
        logger.warning("fts: could not index paper %s: %s", paper_id, exc)


def remove(db: Session, paper_id: int) -> None:
    """Drop a paper's indexed text. Deleting a paper anywhere must go
    through here rather than reaching into the FTS table directly."""
    db.execute(text("DELETE FROM paper_fts WHERE paper_id = :p"), {"p": paper_id})


def indexed_paper_ids(db: Session) -> set[int]:
    return {row[0] for row in db.execute(text("SELECT paper_id FROM paper_fts"))}


def search(db: Session, query: str) -> dict[int, str]:
    """Return {paper_id: snippet} for papers whose text matches all terms."""
    terms = [t.replace('"', '""') for t in query.split() if t.strip()]
    if not terms:
        return {}
    match = " ".join(f'"{t}"' for t in terms)
    try:
        rows = db.execute(
            text(
                "SELECT paper_id, snippet(paper_fts, 0, '', '', ' … ', 14) "
                "FROM paper_fts WHERE paper_fts MATCH :q"
            ),
            {"q": match},
        )
        return {row[0]: row[1] for row in rows}
    except Exception as exc:
        logger.info("fts query failed for %r: %s", query, exc)
        return {}
