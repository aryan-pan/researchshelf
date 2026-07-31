"""Pre-submission audit: what a draft cites, and what is wrong with it.

Everything here is answered from data the server already holds — no
network, no job. The citekeys come from ``latex.papers_with_citekeys`` so
the audit and the generated ``references.bib`` always agree: a key this
module calls unresolved is exactly a key that renders as ``[?]`` in the
compiled PDF.
"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .latex import papers_with_citekeys
from .models import (
    Manuscript,
    Paper,
    PaperPublishedUpdate,
    PaperRetraction,
    ProjectPaper,
    RetractionStatus,
    SuggestionStatus,
    User,
)
from .richtext import MODE_RICH, get_mode, markdown_to_latex

WILDCARD = "*"

# natbib's citation family plus plain \cite, with the starred forms and any
# number of optional arguments (\citep[see][p.~4]{a,b}).
_CITE_RE = re.compile(
    r"\\(?:[Cc]ite(?:alp|alt|author|yearpar|year|p|t)?|nocite)"
    r"(?![a-zA-Z])\*?(?:\s*\[[^\]]*\])*\s*\{([^}]*)\}"
)

# A commented-out citation never reaches the PDF, so it never reaches here.
_COMMENT_RE = re.compile(r"(?<!\\)%[^\n]*")


def _key_lists(source: str) -> list[list[str]]:
    stripped = _COMMENT_RE.sub("", source or "")
    return [
        [key.strip() for key in group.split(",") if key.strip()]
        for group in _CITE_RE.findall(stripped)
    ]


def cited_keys(source: str) -> list[str]:
    """Every citekey a LaTeX source references, in first-appearance order.
    The ``\\nocite{*}`` wildcard is not a key — see ``cites_everything``."""
    keys: list[str] = []
    for group in _key_lists(source):
        for key in group:
            if key != WILDCARD and key not in keys:
                keys.append(key)
    return keys


def cites_everything(source: str) -> bool:
    """True when the draft carries ``\\nocite{*}``, which pulls the whole
    shelf into the bibliography rather than naming any one paper."""
    return any(WILDCARD in group for group in _key_lists(source))


def manuscript_source(db: Session, manuscript: Manuscript) -> str:
    """The LaTeX this manuscript compiles to — rich-text drafts store
    Markdown, so they take the same conversion the compile endpoint does."""
    if get_mode(db, manuscript.id) == MODE_RICH:
        return markdown_to_latex(manuscript.content, manuscript.name)
    return manuscript.content


def _entry(paper: Paper, citekey: str, **extra) -> dict:
    return {
        "paper_id": paper.id,
        "library_id": paper.library_id,
        "title": paper.title,
        "authors": paper.authors,
        "year": paper.year,
        "citekey": citekey,
        **extra,
    }


def audit(db: Session, manuscript: Manuscript, user: User) -> dict:
    """Everything worth fixing before this draft goes out."""
    source = manuscript_source(db, manuscript)
    keys = cited_keys(source)
    citable = papers_with_citekeys(db, user)
    by_key = {key: paper for paper, key in citable}

    cited: list[tuple[Paper, str]] = []
    unresolved: list[str] = []
    for key in keys:
        paper = by_key.get(key)
        if paper is None:
            unresolved.append(key)
        else:
            cited.append((paper, key))

    cited_ids = {paper.id for paper, _ in cited}
    retractions = _retractions(db, cited_ids)
    updates = _published_updates(db, cited_ids)

    retracted = [
        _entry(
            paper,
            key,
            source=retractions[paper.id].source,
            source_url=retractions[paper.id].source_url,
            checked_at=retractions[paper.id].checked_at,
        )
        for paper, key in cited
        if paper.id in retractions
    ]
    superseded = [
        _entry(
            paper,
            key,
            published_doi=updates[paper.id].doi,
            published_venue=updates[paper.id].venue,
            published_year=updates[paper.id].year,
        )
        for paper, key in cited
        if paper.id in updates
    ]

    return {
        "manuscript_id": manuscript.id,
        "cited_count": len(cited_ids),
        "cites_everything": cites_everything(source),
        "unresolved": unresolved,
        "retracted": retracted,
        "superseded": superseded,
        "uncited_project_papers": _uncited_project_papers(
            db, manuscript, citable, cited_ids
        ),
    }


def _retractions(db: Session, paper_ids: set[int]) -> dict[int, PaperRetraction]:
    if not paper_ids:
        return {}
    rows = db.scalars(
        select(PaperRetraction).where(
            PaperRetraction.paper_id.in_(paper_ids),
            PaperRetraction.status == RetractionStatus.retracted,
        )
    ).all()
    return {row.paper_id: row for row in rows}


def _published_updates(
    db: Session, paper_ids: set[int]
) -> dict[int, PaperPublishedUpdate]:
    """Only pending updates: accepted ones already rewrote the paper's DOI,
    dismissed ones were the user's answer."""
    if not paper_ids:
        return {}
    rows = db.scalars(
        select(PaperPublishedUpdate).where(
            PaperPublishedUpdate.paper_id.in_(paper_ids),
            PaperPublishedUpdate.status == SuggestionStatus.pending,
        )
    ).all()
    return {row.paper_id: row for row in rows}


def _uncited_project_papers(
    db: Session,
    manuscript: Manuscript,
    citable: list[tuple[Paper, str]],
    cited_ids: set[int],
) -> list[dict]:
    """Papers gathered for this manuscript's project that the draft never
    cites — the reading you did and may have meant to use."""
    if manuscript.project_id is None:
        return []
    member_ids = set(
        db.scalars(
            select(ProjectPaper.paper_id).where(
                ProjectPaper.project_id == manuscript.project_id
            )
        )
    )
    if not member_ids:
        return []
    return [
        _entry(paper, key)
        for paper, key in citable
        if paper.id in member_ids and paper.id not in cited_ids
    ]
