"""Personal alerts feed (For you): followed authors, citation watches,
recommendations (see ``alerts.py``)."""

import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import alerts
from ..config import Settings
from ..deps import (
    get_current_user,
    get_db,
    get_library_with_role,
    get_paper_with_role,
    get_settings_dep,
)
from ..ingest import create_fileless
from ..models import AlertCheck, AlertItem, AuthorFollow, CitationWatch, Paper, Role, User
from ..resolver import ResolveError, resolve_and_add
from ..schemas import (
    AlertAddIn,
    AlertItemOut,
    AlertItemPatch,
    AlertsStatus,
    AuthorCandidate,
    CitationWatchOut,
    FollowIn,
    FollowOut,
    JobOut,
    PaperOut,
)
from ..server_settings import all_settings, effective_settings
from .papers import paper_out

router = APIRouter(prefix="/api", tags=["alerts"])


def _require_enabled(db: Session) -> None:
    if all_settings(db).get("alerts_enabled") != "1":
        raise HTTPException(
            422, "Author and citation alerts are turned off on this server."
        )


@router.get("/me/alerts/status", response_model=AlertsStatus)
def alerts_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conf = all_settings(db)
    counts = dict(db.execute(
        select(AlertItem.kind, func.count())
        .where(AlertItem.user_id == user.id, AlertItem.state == "new")
        .group_by(AlertItem.kind)
    ).all())
    check = db.scalar(select(AlertCheck).where(AlertCheck.user_id == user.id))
    return {
        "enabled": conf.get("alerts_enabled") == "1",
        "recommendations": conf.get("alerts_enabled") == "1"
        and conf.get("alerts_recommendations_enabled") == "1",
        "follows": db.scalar(
            select(func.count()).select_from(AuthorFollow).where(AuthorFollow.user_id == user.id)
        ),
        "watches": db.scalar(
            select(func.count()).select_from(CitationWatch)
            .where(CitationWatch.user_id == user.id)
        ),
        "new": {kind: counts.get(kind, 0) for kind in alerts.KINDS},
        "checked_at": check.checked_at if check else None,
    }


@router.get("/me/alerts", response_model=list[AlertItemOut])
def list_alerts(
    kind: str | None = None,
    state: str = "inbox",
    limit: int = 100,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The feed, newest first. ``state=inbox`` (default) is new and seen
    items; ``added`` and ``dismissed`` list those."""
    query = select(AlertItem).where(AlertItem.user_id == user.id)
    if kind:
        query = query.where(AlertItem.kind == kind)
    if state == "inbox":
        query = query.where(AlertItem.state.in_(["new", "seen"]))
    else:
        query = query.where(AlertItem.state == state)
    query = query.order_by(
        AlertItem.found_at.desc(), AlertItem.published.desc(), AlertItem.id.desc()
    ).limit(max(1, min(limit, 500)))
    return [alerts.item_out(i) for i in db.scalars(query)]


def _get_item(db: Session, user: User, item_id: int) -> AlertItem:
    item = db.get(AlertItem, item_id)
    if item is None or item.user_id != user.id:
        raise HTTPException(404, "Not found")
    return item


@router.patch("/me/alerts/{item_id}", response_model=AlertItemOut)
def update_alert(
    item_id: int,
    req: AlertItemPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    item = _get_item(db, user, item_id)
    item.state = req.state
    db.commit()
    return alerts.item_out(item)


@router.post("/me/alerts/seen", status_code=204)
def mark_all_seen(
    kind: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = select(AlertItem).where(AlertItem.user_id == user.id, AlertItem.state == "new")
    if kind:
        query = query.where(AlertItem.kind == kind)
    for item in db.scalars(query):
        item.state = "seen"
    db.commit()
    return Response(status_code=204)


@router.post("/me/alerts/{item_id}/add", response_model=PaperOut, status_code=201)
def add_alert_to_library(
    item_id: int,
    req: AlertAddIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """File the work in a library: by DOI/arXiv id through the resolver (open
    PDF where legal), or as a metadata-only entry from the alert itself."""
    item = _get_item(db, user, item_id)
    library = get_library_with_role(db, user, req.library_id, Role.editor)
    paper = None
    identifier = item.arxiv_id or item.doi
    if identifier:
        try:
            paper = resolve_and_add(
                db, library, identifier, effective_settings(db, settings), all_settings(db),
                allow_fileless=True,
            )
        except ResolveError as exc:
            if exc.status_code == 409:
                raise HTTPException(409, str(exc)) from exc
    if paper is None:
        paper = create_fileless(db, library, {
            "title": item.title, "authors": json.loads(item.authors_json or "[]"),
            "year": item.year, "venue": item.venue or None, "doi": item.doi or None,
            "arxiv_id": item.arxiv_id or None, "abstract": item.abstract or None,
            "url": item.url or None,
        }, source="alert")
        if paper is None:
            raise HTTPException(409, "Already in this library")
    item.state = "added"
    item.added_paper_id = paper.id
    db.commit()
    db.refresh(paper)
    return paper_out(db, paper)


@router.post("/me/alerts/refresh", response_model=JobOut, status_code=202)
def refresh_alerts(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Check followed authors, watched papers and recommendations now."""
    _require_enabled(db)
    user_id = user.id

    def work(job_db: Session) -> dict:
        return alerts.refresh_user(job_db, job_db.get(User, user_id))

    return request.app.state.jobs.start("alerts", 0, work, user_id=user.id)


# ------------------------------------------------------------------ follows


@router.get("/authors/search", response_model=list[AuthorCandidate])
def search_authors(
    q: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Find an author to follow (OpenAlex author search)."""
    _require_enabled(db)
    if len(q.strip()) < 2:
        return []
    try:
        return alerts.search_authors(db, q.strip())
    except alerts.Unavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/me/follows", response_model=list[FollowOut])
def list_follows(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return list(db.scalars(
        select(AuthorFollow).where(AuthorFollow.user_id == user.id).order_by(AuthorFollow.name)
    ))


@router.post("/me/follows", response_model=FollowOut, status_code=201)
def follow_author(
    req: FollowIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_enabled(db)
    existing = db.scalar(select(AuthorFollow).where(
        AuthorFollow.user_id == user.id, AuthorFollow.openalex_id == req.openalex_id.upper()
    ))
    if existing is not None:
        return existing
    follow = AuthorFollow(
        user_id=user.id, openalex_id=req.openalex_id.upper(), name=req.name.strip(),
        orcid=req.orcid.strip(), institution=req.institution.strip(),
    )
    db.add(follow)
    db.commit()
    db.refresh(follow)
    return follow


@router.delete("/me/follows/{follow_id}", status_code=204)
def unfollow_author(
    follow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    follow = db.get(AuthorFollow, follow_id)
    if follow is None or follow.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(follow)
    db.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ citation watches


def _watch_out(watch: CitationWatch, paper: Paper) -> dict:
    return {
        "id": watch.id, "paper_id": paper.id, "title": paper.title,
        "found": bool(watch.openalex_id) or watch.checked_at is None,
        "checked_at": watch.checked_at,
    }


@router.get("/me/citation-watches", response_model=list[CitationWatchOut])
def list_watches(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.execute(
        select(CitationWatch, Paper)
        .join(Paper, Paper.id == CitationWatch.paper_id)
        .where(CitationWatch.user_id == user.id)
        .order_by(Paper.title)
    ).all()
    return [_watch_out(w, p) for w, p in rows]


@router.put("/papers/{paper_id}/citation-watch", response_model=CitationWatchOut)
def watch_citations(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Alert me when new work cites this paper (needs a DOI or arXiv id)."""
    _require_enabled(db)
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    if not (paper.doi or paper.arxiv_id):
        raise HTTPException(
            422, "Citation alerts need the paper's DOI or arXiv id — add one first."
        )
    watch = db.scalar(select(CitationWatch).where(
        CitationWatch.user_id == user.id, CitationWatch.paper_id == paper.id
    ))
    if watch is None:
        watch = CitationWatch(user_id=user.id, paper_id=paper.id)
        db.add(watch)
        db.commit()
        db.refresh(watch)
    return _watch_out(watch, paper)


@router.get("/papers/{paper_id}/citation-watch", response_model=CitationWatchOut | None)
def get_citation_watch(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    watch = db.scalar(select(CitationWatch).where(
        CitationWatch.user_id == user.id, CitationWatch.paper_id == paper.id
    ))
    return _watch_out(watch, paper) if watch else None


@router.delete("/papers/{paper_id}/citation-watch", status_code=204)
def unwatch_citations(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    watch = db.scalar(select(CitationWatch).where(
        CitationWatch.user_id == user.id, CitationWatch.paper_id == paper.id
    ))
    if watch is not None:
        db.delete(watch)
        db.commit()
    return Response(status_code=204)
