"""Global paper search: query arXiv and OpenAlex by free text and return
combined results to add to a library. This keeps discovery inside
ResearchShelf — the one workflow step that used to mean leaving for a
publisher or Google Scholar tab. External calls fail soft (empty list)."""

import re
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import discovery, fts, integrity, notebook, retractionwatch
from ..deps import (
    accessible_library_ids,
    accessible_project_ids,
    get_current_user,
    get_db,
)
from ..models import (
    Annotation,
    Manuscript,
    Note,
    NotebookEntry,
    Paper,
    Project,
    User,
)
from ..schemas import MineHit, SearchResult
from ..server_settings import get_bool, get_float, get_int, get_setting

router = APIRouter(prefix="/api", tags=["search"])

_NORM = re.compile(r"[^a-z0-9]")
MINE_PER_KIND = 6
MINE_MAX_PER_KIND = 40


def _key(result: dict) -> str:
    if result.get("arxiv_id"):
        return f"arxiv:{result['arxiv_id']}"
    if result.get("doi"):
        return f"doi:{result['doi'].lower()}"
    return "title:" + _NORM.sub("", (result.get("title") or "").lower())[:60]


def _trim(value: str, limit: int = 160) -> str:
    value = " ".join((value or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


@router.get("/search/mine", response_model=list[MineHit])
def search_mine(
    q: str,
    limit: int = MINE_PER_KIND,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Search everything the caller owns or can see — papers (metadata and
    full text), their own notes, highlights, projects, and manuscripts — so
    one box finds anything on the shelf. Scoped by the same access rules as
    the individual endpoints."""
    q = q.strip()
    if len(q) < 2:
        return []
    per_kind = max(1, min(limit, MINE_MAX_PER_KIND))
    pattern = f"%{q}%"
    library_ids = accessible_library_ids(db, user)
    hits: list[MineHit] = []

    papers = select(Paper)
    if library_ids is not None:
        if not library_ids:
            papers = None
        else:
            papers = papers.where(Paper.library_id.in_(library_ids))
    if papers is not None:
        fts_hits = fts.search(db, q)
        rows = db.scalars(
            papers.where(
                or_(
                    Paper.title.ilike(pattern),
                    Paper.authors_json.ilike(pattern),
                    Paper.venue.ilike(pattern),
                    Paper.doi.ilike(pattern),
                    Paper.id.in_(fts_hits.keys()) if fts_hits else False,
                )
            )
            .order_by(Paper.added_at.desc())
            .limit(per_kind)
        ).all()
        retracted = integrity.retracted_ids(db, [paper.id for paper in rows])
        for paper in rows:
            hits.append(
                MineHit(
                    kind="paper", id=paper.id, title=paper.title,
                    subtitle=_trim(", ".join(paper.authors[:3]) or paper.venue or "", 90),
                    snippet=_trim(fts_hits.get(paper.id, "")),
                    path=f"/papers/{paper.id}",
                    retracted=paper.id in retracted,
                )
            )

        notes = db.execute(
            select(Note, Paper.title)
            .join(Paper, Paper.id == Note.paper_id)
            .where(
                Note.user_id == user.id,
                Note.content_md.ilike(pattern),
                *([] if library_ids is None else [Paper.library_id.in_(library_ids)]),
            )
            .order_by(Note.updated_at.desc())
            .limit(per_kind)
        ).all()
        for note, paper_title in notes:
            hits.append(
                MineHit(
                    kind="note", id=note.paper_id, title=f"Note on {paper_title}",
                    snippet=_trim(note.content_md), path=f"/papers/{note.paper_id}",
                )
            )

        highlights = db.execute(
            select(Annotation, Paper.title)
            .join(Paper, Paper.id == Annotation.paper_id)
            .where(
                Annotation.quote.ilike(pattern),
                *([] if library_ids is None else [Paper.library_id.in_(library_ids)]),
            )
            .order_by(Annotation.created_at.desc())
            .limit(per_kind)
        ).all()
        for annotation, paper_title in highlights:
            hits.append(
                MineHit(
                    kind="highlight", id=annotation.paper_id,
                    title=_trim(annotation.quote, 90) or "Highlight",
                    subtitle=f"{paper_title} · page {annotation.page}",
                    path=f"/papers/{annotation.paper_id}/read?page={annotation.page}",
                )
            )

    my_projects = accessible_project_ids(db, user)
    projects = db.scalars(
        select(Project)
        .where(
            Project.id.in_(my_projects),
            or_(
                Project.name.ilike(pattern),
                Project.keywords.ilike(pattern),
                Project.description_md.ilike(pattern),
            ),
        )
        .order_by(Project.created_at.desc())
        .limit(per_kind)
    ).all()
    for project in projects:
        hits.append(
            MineHit(
                kind="project", id=project.id, title=project.name,
                subtitle=_trim(project.keywords, 90), path=f"/projects/{project.id}",
            )
        )

    entries = db.scalars(
        notebook.readable_entries(db, user)
        .where(
            or_(NotebookEntry.title.ilike(pattern), NotebookEntry.body_md.ilike(pattern))
        )
        .order_by(NotebookEntry.entry_date.desc(), NotebookEntry.id.desc())
        .limit(per_kind)
    ).all()
    for entry in entries:
        body = entry.body_md
        at = body.lower().find(q.lower())
        hits.append(
            MineHit(
                kind="notebook", id=entry.id,
                title=entry.title or notebook.KIND_LABELS.get(entry.kind, "Note"),
                subtitle=f"notebook · {entry.entry_date}",
                snippet=_trim(body[max(0, at - 60):] if at >= 0 else body),
                path=f"/notebook?entry={entry.id}",
            )
        )

    manuscripts = db.scalars(
        select(Manuscript)
        .where(
            (Manuscript.owner_id == user.id) | Manuscript.project_id.in_(my_projects),
            or_(Manuscript.name.ilike(pattern), Manuscript.content.ilike(pattern)),
        )
        .order_by(Manuscript.updated_at.desc())
        .limit(per_kind)
    ).all()
    for manuscript in manuscripts:
        hits.append(
            MineHit(
                kind="manuscript", id=manuscript.id, title=manuscript.name,
                subtitle="manuscript", path=f"/manuscripts/{manuscript.id}",
            )
        )
    return hits


@router.get("/search", response_model=list[SearchResult])
def search_papers(
    q: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Search arXiv and OpenAlex; interleave and de-duplicate by identifier
    or title so both sources show near the top. Short queries return
    nothing rather than flooding the services."""
    if not get_bool(db, "external_search_enabled"):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Searching arXiv and OpenAlex is turned off on this server "
            "(an admin can enable Find papers under Settings → Server → External "
            "services & privacy).",
        )
    use_arxiv = get_bool(db, "discovery_arxiv_enabled")
    use_openalex = get_bool(db, "discovery_openalex_enabled")
    if not (use_arxiv or use_openalex):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Both search sources (arXiv and OpenAlex) are turned off on this server "
            "(an admin can enable them under Settings → Server → External services "
            "& privacy).",
        )
    q = q.strip()
    if len(q) < 3:
        return []
    email = get_setting(db, "contact_email")
    per_source = get_int(db, "search_max_results")
    timeout = get_float(db, "external_timeout")
    # Independent services: searching them back-to-back doubles the wait on
    # the most interactive action in the app.
    with ThreadPoolExecutor(max_workers=2) as pool:
        arxiv_future = (
            pool.submit(discovery.fetch_arxiv, [q], max_results=per_source, timeout=timeout)
            if use_arxiv
            else None
        )
        openalex_future = (
            pool.submit(
                discovery.fetch_openalex, [q], email=email, max_results=per_source,
                timeout=timeout,
            )
            if use_openalex
            else None
        )
        arxiv = arxiv_future.result() if arxiv_future else []
        openalex = openalex_future.result() if openalex_future else []

    seen: set[str] = set()
    merged: list[dict] = []
    for pair in zip_longest(arxiv, openalex):
        for result in pair:
            if result is None or not result.get("title"):
                continue
            key = _key(result)
            if key in seen:
                continue
            seen.add(key)
            merged.append(result)
    merged = merged[: 2 * per_source]
    flagged = retractionwatch.retracted_dois(db, [r["doi"] for r in merged if r.get("doi")])
    for result in merged:
        result["retracted"] = (result.get("doi") or "").lower() in flagged
    return merged
