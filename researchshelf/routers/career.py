"""Grants and funding search in projects, a member's calendar feed, and
ORCID publications with a publication list. See ``career``."""

from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import career, funding, orcid, resolver, teamwork
from ..config import Settings
from ..deps import (
    get_current_user,
    get_db,
    get_library_with_role,
    get_project_with_role,
    get_settings_dep,
)
from ..models import CalendarFeed, Grant, Library, Project, Role, User, UserOrcid
from ..notify import project_member_ids
from ..refimport import import_entries
from ..schemas import GrantIn, GrantPatch, JobOut, OrcidIn
from ..security import hash_token, new_token
from ..server_settings import effective_settings, get_bool, get_float, get_str

router = APIRouter(prefix="/api", tags=["career"])


# ------------------------------------------------------------------ grants


def _grant(db: Session, user: User, grant_id: int, minimum: Role) -> Grant:
    grant = db.get(Grant, grant_id)
    if grant is None:
        raise HTTPException(404, "Grant not found")
    get_project_with_role(db, user, grant.project_id, minimum)
    return grant


def _check_lead(db: Session, project: Project, lead_id: int | None) -> None:
    if lead_id is not None and lead_id not in project_member_ids(db, project):
        raise HTTPException(422, "The lead must be a member of the project")


@router.get("/projects/{project_id}/grants")
def list_grants(project_id: int, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    grants = db.scalars(select(Grant).where(Grant.project_id == project.id)).all()
    order = {s: i for i, s in enumerate(career.GRANT_STATUSES)}
    grants = sorted(grants, key=lambda g: (order.get(g.status, 9), g.deadline or "9999", g.id))
    names = teamwork.Names(db)
    return {
        "grants": [career.grant_out(g, names) for g in grants],
        "summary": career.summary(grants),
        "statuses": [{"id": s, "label": career.STATUS_LABELS[s]} for s in career.GRANT_STATUSES],
        "funding_search": get_bool(db, "funding_search_enabled"),
        "keywords": project.keywords or "",
    }


@router.post("/projects/{project_id}/grants", status_code=201)
def create_grant(project_id: int, req: GrantIn, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    _check_lead(db, project, req.lead_id)
    grant = Grant(project_id=project.id, created_by=user.id, **req.model_dump())
    db.add(grant)
    db.commit()
    db.refresh(grant)
    return career.grant_out(grant, teamwork.Names(db))


@router.patch("/grants/{grant_id}")
def update_grant(grant_id: int, req: GrantPatch, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    grant = _grant(db, user, grant_id, Role.editor)
    changes = req.model_dump(exclude_unset=True)
    if "lead_id" in changes:
        _check_lead(db, db.get(Project, grant.project_id), changes["lead_id"])
    for key, value in changes.items():
        setattr(grant, key, value)
    grant.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(grant)
    return career.grant_out(grant, teamwork.Names(db))


@router.delete("/grants/{grant_id}", status_code=204)
def delete_grant(grant_id: int, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    grant = _grant(db, user, grant_id, Role.editor)
    db.delete(grant)
    db.commit()
    return Response(status_code=204)


@router.get("/projects/{project_id}/funding")
def search_funding(project_id: int, q: str, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    """Funded awards like the project's work, from NIH RePORTER and NSF."""
    get_project_with_role(db, user, project_id, Role.viewer)
    if not get_bool(db, "funding_search_enabled"):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Funding search is turned off on this server (an admin can "
                            "enable it under Settings → Server → External services & "
                            "privacy).")
    return funding.search(q, ["nih", "nsf"], timeout=get_float(db, "external_timeout"))


# ------------------------------------------------------------------ calendar


def _base(db: Session, request: Request) -> str:
    return get_str(db, "public_url").strip().rstrip("/") or str(request.base_url).rstrip("/")


@router.get("/me/calendar")
def calendar_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.user_id == user.id))
    return {"active": feed is not None,
            "created_at": feed.created_at if feed else None,
            "last_fetched_at": feed.last_fetched_at if feed else None}


@router.post("/me/calendar")
def calendar_create(request: Request, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """A new private feed address (replacing any earlier one, which stops
    working). The address is shown once."""
    raw, hashed = new_token()
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.user_id == user.id))
    if feed is None:
        feed = CalendarFeed(user_id=user.id, token_hash=hashed)
        db.add(feed)
    else:
        feed.token_hash = hashed
        feed.created_at = datetime.now(timezone.utc)
        feed.last_fetched_at = None
    db.commit()
    return {"url": f"{_base(db, request)}/api/calendar/{raw}.ics"}


@router.delete("/me/calendar", status_code=204)
def calendar_delete(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.user_id == user.id))
    if feed is not None:
        db.delete(feed)
        db.commit()
    return Response(status_code=204)


@router.get("/calendar/{token}.ics", include_in_schema=False)
def calendar_feed(token: str, request: Request, db: Session = Depends(get_db)):
    """The feed itself: calendar apps can't send headers, so the address is
    the credential (a hashed secret, revocable and rotatable)."""
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.token_hash == hash_token(token)))
    user = db.get(User, feed.user_id) if feed else None
    if feed is None or user is None:
        raise HTTPException(404, "Not found")
    feed.last_fetched_at = datetime.now(timezone.utc)
    db.commit()
    base = _base(db, request)
    body = career.ics(career.events(db, user, base), urlparse(base).hostname or "researchshelf")
    return PlainTextResponse(body, media_type="text/calendar; charset=utf-8",
                             headers={"Cache-Control": "private, max-age=900"})


# ------------------------------------------------------------------ ORCID


def _orcid_row(db: Session, user: User) -> UserOrcid | None:
    return db.scalar(select(UserOrcid).where(UserOrcid.user_id == user.id))


def _orcid_out(db: Session, user: User) -> dict:
    row = _orcid_row(db, user)
    library = db.get(Library, row.library_id) if row and row.library_id else None
    return {
        "enabled": get_bool(db, "orcid_enabled"),
        "orcid": row.orcid if row else "",
        "name": row.name if row else "",
        "library_id": library.id if library else None,
        "library_name": library.name if library else "",
        "imported_at": row.imported_at if row else None,
        "count": len(career.publications(db, row)),
    }


@router.get("/me/orcid")
def get_orcid(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _orcid_out(db, user)


@router.put("/me/orcid")
def set_orcid(req: OrcidIn, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    normalized = orcid.normalize(req.orcid)
    if normalized is None:
        raise HTTPException(422, "That isn't a valid ORCID iD (0000-0000-0000-0000).")
    get_library_with_role(db, user, req.library_id, Role.editor)
    row = _orcid_row(db, user)
    if row is None:
        row = UserOrcid(user_id=user.id, orcid=normalized)
        db.add(row)
    if row.orcid != normalized:
        row.name = ""
    row.orcid, row.library_id = normalized, req.library_id
    db.commit()
    return _orcid_out(db, user)


@router.delete("/me/orcid", status_code=204)
def delete_orcid(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Forget the ORCID link; the papers it filed stay in their library."""
    row = _orcid_row(db, user)
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=204)


@router.post("/me/orcid/import", response_model=JobOut, status_code=202)
def import_orcid(request: Request, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user),
                 settings: Settings = Depends(get_settings_dep)):
    """File the works on the member's public ORCID record into their chosen
    library (metadata only, tagged my-publications); authors come from
    Crossref when it is on. A background job."""
    if not get_bool(db, "orcid_enabled"):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "ORCID import is turned off on this server.")
    row = _orcid_row(db, user)
    if row is None or row.library_id is None:
        raise HTTPException(422, "Add your ORCID iD and pick a library first.")
    get_library_with_role(db, user, row.library_id, Role.editor)
    timeout = get_float(db, "external_timeout")
    crossref = effective_settings(db, settings)
    user_id, row_id = user.id, row.id

    def work(job_db: Session) -> dict:
        link = job_db.get(UserOrcid, row_id)
        fetched = orcid.fetch(link.orcid, timeout)
        if fetched is None:
            return {"ok": False, "error": "ORCID didn't answer; try again later."}
        name, entries = fetched
        for entry in entries:
            if entry.doi and crossref.crossref_enabled:
                meta = resolver._crossref_metadata(entry.doi, crossref.crossref_timeout,
                                                   enabled=True)
                if meta:
                    entry.authors = meta.get("authors") or []
                    entry.venue = entry.venue or meta.get("venue")
                    entry.abstract = meta.get("abstract")
            if not entry.authors and name:
                entry.authors = [name]
        library = job_db.get(Library, link.library_id)
        counts = import_entries(job_db, library, entries, user_id, "orcid")
        link.name = name or link.name
        link.imported_at = datetime.now(timezone.utc)
        job_db.commit()
        return {"ok": True, "total": len(entries), "added": counts["added"],
                "duplicates": counts["duplicates"], "skipped": counts["skipped"]}

    return request.app.state.jobs.start("orcid", 0, work, user_id=user.id)


@router.get("/me/cv.md", response_class=PlainTextResponse)
def cv_markdown(style: str = "apa", db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    row = _orcid_row(db, user)
    papers = career.publications(db, row)
    return PlainTextResponse(career.cv_markdown(papers, style, (row.name if row else "")
                                                or user.name),
                             media_type="text/markdown; charset=utf-8")


@router.get("/me/cv.bib", response_class=PlainTextResponse)
def cv_bibtex(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return PlainTextResponse(career.cv_bibtex(db, career.publications(db, _orcid_row(db, user))),
                             media_type="application/x-bibtex; charset=utf-8")
