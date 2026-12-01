"""Search a researcher's own highlights and notes as citable evidence.

The shelf indexes the literature; this indexes the reading of it. Each hit
carries the passage, the paper it came from, the page, and the citekey the
generated bibliography gives that paper — everything a sentence in a draft
needs, so a highlight becomes a quotation plus a citation without going back
to the PDF to look any of it up.

Scope is the caller's own evidence: their highlights (`Annotation` rows they
created) and their private notes, over the papers they can access. The paper
set and the citekeys both come from `latex.papers_with_citekeys`, so an
inserted ``\\cite{key}`` always matches the generated references.bib.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .latex import papers_with_citekeys
from .models import Annotation, Note, Paper, User
from .server_settings import get_int
from .settings_registry import default_value

DEFAULT_LIMIT = 20
MAX_LIMIT = default_value("evidence_max_results")
MIN_QUERY = 2
SNIPPET_CHARS = default_value("evidence_snippet_chars")


def _like(q: str) -> str:
    """A LIKE pattern matching `q` literally — user text may contain the
    wildcards % and _, which would otherwise widen the search."""
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _collapse(value: str) -> str:
    return " ".join((value or "").split())


def _excerpt(content: str, q: str, size: int = SNIPPET_CHARS) -> str:
    """The part of a note worth quoting: a window around the match rather
    than the whole document, trimmed to word boundaries."""
    text = _collapse(content)
    if len(text) <= size:
        return text
    found = text.lower().find(q.lower())
    start = max(0, found - size // 3) if found >= 0 else 0
    end = min(len(text), start + size)
    if start:
        space = text.find(" ", start)
        start = space + 1 if 0 <= space < end else start
    if end < len(text):
        space = text.rfind(" ", start, end)
        end = space if space > start else end
    return ("… " if start else "") + text[start:end] + (" …" if end < len(text) else "")


def _hit(kind: str, paper: Paper, citekey: str, page: int | None, passage: str) -> dict:
    return {
        "kind": kind,
        "paper_id": paper.id,
        "title": paper.title or "Untitled",
        "authors": paper.authors,
        "year": paper.year,
        "citekey": citekey,
        "page": page,
        "passage": passage,
    }


def search_evidence(
    db: Session, user: User, q: str, limit: int = DEFAULT_LIMIT
) -> list[dict]:
    """The caller's own highlights and notes whose text matches `q`, newest
    first, each paired with its paper and citekey.

    Matching is a LIKE over the passage text: annotation quotes and note
    bodies are not in the FTS index (`fts.py` indexes extracted PDF text
    keyed by paper), and highlights are short enough that substring matching
    over a personal corpus is both adequate and exact.
    """
    q = q.strip()
    limit = max(1, min(limit, get_int(db, "evidence_max_results")))
    snippet = get_int(db, "evidence_snippet_chars")
    if len(q) < MIN_QUERY:
        return []

    pairs = papers_with_citekeys(db, user)
    if not pairs:
        return []
    keys = {paper.id: (paper, citekey) for paper, citekey in pairs}
    library_ids = {paper.library_id for paper, _ in pairs}
    pattern = _like(q)

    highlights = db.execute(
        select(Annotation)
        .join(Paper, Paper.id == Annotation.paper_id)
        .where(
            Annotation.user_id == user.id,
            Annotation.quote.ilike(pattern, escape="\\"),
            Paper.library_id.in_(library_ids),
        )
        .order_by(Annotation.created_at.desc(), Annotation.id.desc())
        .limit(limit)
    ).scalars()

    notes = db.execute(
        select(Note)
        .join(Paper, Paper.id == Note.paper_id)
        .where(
            Note.user_id == user.id,
            Note.content_md.ilike(pattern, escape="\\"),
            Paper.library_id.in_(library_ids),
        )
        .order_by(Note.updated_at.desc(), Note.id.desc())
        .limit(limit)
    ).scalars()

    hits: list[tuple] = []
    for annotation in highlights:
        entry = keys.get(annotation.paper_id)
        if entry is None:
            continue
        paper, citekey = entry
        passage = _collapse(annotation.quote)
        if not passage:
            continue
        hit = _hit("highlight", paper, citekey, annotation.page, passage)
        hit["annotation_id"] = annotation.id
        hits.append((annotation.created_at, hit))
    for note in notes:
        entry = keys.get(note.paper_id)
        if entry is None:
            continue
        paper, citekey = entry
        passage = _excerpt(note.content_md, q, snippet)
        if not passage:
            continue
        hits.append((note.updated_at, _hit("note", paper, citekey, None, passage)))

    hits.sort(key=lambda row: row[0], reverse=True)
    return [hit for _, hit in hits[:limit]]
