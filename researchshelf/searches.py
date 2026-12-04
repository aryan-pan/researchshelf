"""The review's search log (PRISMA-S): one row per database, register or
other source searched, and importing a search's export straight into the
review.

An import files the export's records into a library and the project,
removing exact duplicates of records already in the review (DOI, arXiv id
or normalized title) and holding probable duplicates (``dedupe.FuzzyIndex``)
for a person to decide. The search row keeps the counts PRISMA reports:
records found, duplicates removed, records added.
"""

import dataclasses
import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import dedupe
from .ingest import find_by_identifier
from .models import (
    Library,
    Paper,
    ProjectPaper,
    ReviewDuplicateCandidate,
    ReviewSearch,
)
from .refimport import RefEntry, file_entry

KINDS = {"database": "Database", "register": "Register", "other": "Other source"}


def search_out(row: ReviewSearch, pending: int = 0) -> dict:
    return {
        "id": row.id, "kind": row.kind, "source": row.source, "platform": row.platform,
        "query": row.query, "searched_on": row.searched_on, "limits": row.limits,
        "records": row.records, "duplicates": row.duplicates, "imported": row.imported,
        "pending": pending, "notes": row.notes, "created_at": row.created_at,
    }


def pending_counts(db: Session, project_id: int) -> dict[int, int]:
    counts: dict[int, int] = {}
    for search_id in db.scalars(select(ReviewDuplicateCandidate.search_id).where(
            ReviewDuplicateCandidate.project_id == project_id,
            ReviewDuplicateCandidate.status == "pending")):
        counts[search_id] = counts.get(search_id, 0) + 1
    return counts


def searches(db: Session, project_id: int) -> list[ReviewSearch]:
    return list(db.scalars(select(ReviewSearch).where(ReviewSearch.project_id == project_id)
                           .order_by(ReviewSearch.id)))


def prisma_parts(db: Session, project_id: int) -> dict:
    """What the search log adds to the PRISMA counts: records per source,
    the duplicates its imports removed, and how they were found."""
    rows = searches(db, project_id)
    pending = sum(pending_counts(db, project_id).values())
    return {
        "sources": [{"source": r.source, "kind": r.kind, "records": r.records} for r in rows],
        "duplicates": sum(r.duplicates for r in rows),
        "pending_duplicates": pending,
        "dedupe_method": dedupe.FUZZY_METHOD if any(r.imported or r.duplicates for r in rows)
        else "",
    }


def _keys(title: str, doi: str | None, arxiv_id: str | None) -> list[str]:
    keys = []
    if doi:
        keys.append("doi:" + doi.lower())
    if arxiv_id:
        keys.append("arxiv:" + arxiv_id.lower())
    norm = dedupe.normalized_title(title or "")
    if norm:
        keys.append("title:" + norm)
    return keys


def _library_paper(db: Session, library_id: int, entry: RefEntry) -> Paper | None:
    paper = find_by_identifier(db, library_id, entry.doi, entry.arxiv_id)
    if paper is not None:
        return paper
    norm = dedupe.normalized_title(entry.title)
    if len(norm) < dedupe.FUZZY_MIN_TITLE_LENGTH:
        return None
    for candidate in db.scalars(select(Paper).where(
            Paper.library_id == library_id, Paper.year == entry.year)):
        if dedupe.normalized_title(candidate.title) == norm:
            return candidate
    return None


def _link(db: Session, project_id: int, paper_id: int) -> None:
    if db.scalar(select(ProjectPaper.id).where(ProjectPaper.project_id == project_id,
                                               ProjectPaper.paper_id == paper_id)) is None:
        db.add(ProjectPaper(project_id=project_id, paper_id=paper_id))


def import_search(db: Session, search: ReviewSearch, library: Library,
                  entries: list[RefEntry], user_id: int) -> dict:
    """File a search's records into ``library`` and the project. Returns
    the counts; the search row is updated and committed."""
    project_id = search.project_id
    known: set[str] = set()
    index = dedupe.FuzzyIndex()
    paper_ids = list(db.scalars(select(ProjectPaper.paper_id).where(
        ProjectPaper.project_id == project_id)))
    for paper in db.scalars(select(Paper).where(Paper.id.in_(paper_ids))):
        known.update(_keys(paper.title, paper.doi, paper.arxiv_id))
        index.add(paper.id, paper.title, paper.year, paper.authors, paper.doi)

    duplicates = imported = skipped = held = 0
    for entry in entries:
        if not entry.title and not entry.doi and not entry.arxiv_id:
            skipped += 1
            continue
        keys = _keys(entry.title, entry.doi, entry.arxiv_id)
        if any(k in known for k in keys):
            duplicates += 1
            continue
        match = index.match(entry.title, entry.year, entry.authors, entry.doi)
        if match is not None:
            paper_id, score, reasons = match
            db.add(ReviewDuplicateCandidate(
                project_id=project_id, search_id=search.id, library_id=library.id,
                entry_json=json.dumps(dataclasses.asdict(entry)), match_paper_id=paper_id,
                score=score, reasons=reasons))
            held += 1
            known.update(keys)
            continue
        paper = _library_paper(db, library.id, entry) or file_entry(
            db, library, entry, user_id, source="review-search")
        if paper is None:
            skipped += 1
            continue
        _link(db, project_id, paper.id)
        known.update(keys)
        index.add(paper.id, entry.title, entry.year, entry.authors, entry.doi)
        imported += 1
        if imported % 200 == 0:
            db.commit()

    search.records = len(entries)
    search.duplicates += duplicates
    search.imported += imported
    db.commit()
    return {"records": len(entries), "duplicates": duplicates, "imported": imported,
            "held": held, "skipped": skipped}


def candidate_out(db: Session, row: ReviewDuplicateCandidate, readable) -> dict:
    entry = json.loads(row.entry_json or "{}")
    match = db.get(Paper, row.match_paper_id) if row.match_paper_id else None
    visible = match is not None and readable(match.library_id)
    search = db.get(ReviewSearch, row.search_id)
    return {
        "id": row.id, "search_id": row.search_id,
        "search": search.source if search else "",
        "score": round(row.score, 3), "reasons": row.reasons,
        "record": {k: entry.get(k) for k in ("title", "authors", "year", "venue", "doi")},
        "match": {
            "paper_id": match.id, "title": match.title, "authors": match.authors,
            "year": match.year, "venue": match.venue, "doi": match.doi,
        } if visible else None,
    }


def decide(db: Session, row: ReviewDuplicateCandidate, decision: str, user_id: int) -> None:
    """A duplicate is counted as removed by its search; a separate record is
    filed and added to the project. Commits."""
    search = db.get(ReviewSearch, row.search_id)
    if decision == "duplicate":
        if search is not None:
            search.duplicates += 1
    else:
        fields = {f.name for f in dataclasses.fields(RefEntry)}
        entry = RefEntry(**{k: v for k, v in json.loads(row.entry_json or "{}").items()
                            if k in fields})
        library = db.get(Library, row.library_id)
        paper = _library_paper(db, row.library_id, entry) if library else None
        if paper is None and library is not None:
            paper = file_entry(db, library, entry, user_id, source="review-search")
        if paper is not None:
            _link(db, row.project_id, paper.id)
            if search is not None:
                search.imported += 1
    row.status = decision
    row.decided_by = user_id
    row.decided_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()


def remove_project(db: Session, project_id: int) -> None:
    for model in (ReviewDuplicateCandidate, ReviewSearch):
        for row in db.scalars(select(model).where(model.project_id == project_id)):
            db.delete(row)
