"""Minimal BibTeX generation for library export."""

import re
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import itemtypes
from .models import Paper

_ESCAPES = {"&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_"}


def _escape(value: str) -> str:
    return "".join(_ESCAPES.get(ch, ch) for ch in value)


def _citekey(paper: Paper, used: set[str]) -> str:
    authors = paper.authors
    first = authors[0].split()[-1].lower() if authors and authors[0].split() else "anon"
    first = re.sub(r"[^a-z0-9]", "", first) or "anon"
    year = str(paper.year) if paper.year else ""
    title_word = ""
    for word in re.findall(r"[a-zA-Z]{4,}", paper.title):
        title_word = word.lower()
        break
    base = f"{first}{year}{title_word}" or f"paper{paper.id}"
    key, suffix = base, ord("a")
    while key in used:
        key = f"{base}{chr(suffix)}"
        suffix += 1
    used.add(key)
    return key


def paper_to_bibtex(paper: Paper, used_keys: set[str], detail=None) -> str:
    """One BibTeX entry. ``detail`` (the paper's ``PaperDetail`` row, if
    any) decides the entry type and adds type-specific fields; without one
    the entry is the plain @article every export has always produced."""
    item_type, extra = itemtypes.type_and_fields(detail)
    entry, typed = itemtypes.bibtex_entry(item_type, extra, paper.venue)
    fields = {
        "title": paper.title,
        "author": " and ".join(paper.authors),
        "year": str(paper.year) if paper.year else "",
        **typed,
        "doi": paper.doi or "",
        "eprint": paper.arxiv_id or "",
    }
    if paper.arxiv_id and item_type == "preprint":
        fields["archiveprefix"] = "arXiv"
    body = ",\n".join(
        f"  {name} = {{{_escape(value)}}}" for name, value in fields.items() if value
    )
    return f"@{entry}{{{_citekey(paper, used_keys)},\n{body}\n}}"


def library_to_bibtex(papers: list[Paper]) -> str:
    used_keys: set[str] = set()
    details = itemtypes.details_by_paper(papers)
    return "\n\n".join(
        paper_to_bibtex(p, used_keys, details.get(p.id)) for p in papers
    ) + "\n"


def subset_to_bibtex(papers: list[Paper], include_ids: set[int]) -> str:
    """BibTeX for a subset of `papers`, with citekeys still assigned by
    walking the whole list. Narrowing an export must never shift a key: the
    collision suffixes depend on everything seen before, so the papers left
    out still consume their keys."""
    used_keys: set[str] = set()
    details = itemtypes.details_by_paper([p for p in papers if p.id in include_ids])
    entries = []
    for paper in papers:
        entry = paper_to_bibtex(paper, used_keys, details.get(paper.id))
        if paper.id in include_ids:
            entries.append(entry)
    return "\n\n".join(entries) + "\n"


def scoped_bibtex(db: Session, paper_ids: Iterable[int]) -> str:
    """BibTeX for exactly these papers, with the citekeys they get in their
    libraries' full export — computed over every paper of the libraries
    involved, in the canonical (library_id, id) order."""
    wanted = set(paper_ids)
    if not wanted:
        return "\n"
    library_ids = set(
        db.scalars(select(Paper.library_id).where(Paper.id.in_(wanted))).all()
    )
    papers = db.scalars(
        select(Paper)
        .where(Paper.library_id.in_(library_ids))
        .order_by(Paper.library_id, Paper.id)
    ).all()
    return subset_to_bibtex(papers, wanted)
