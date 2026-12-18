"""Research notebook endpoints (see ``notebook.py`` for the access rules)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import notebook
from ..deps import get_current_user, get_db, get_paper_with_role, get_project_with_role
from ..models import NotebookEntry, NotebookPaper, Project, Role, User
from ..notify import notify, project_member_ids
from ..schemas import NotebookEntryIn, NotebookEntryOut, NotebookEntryPatch

router = APIRouter(prefix="/api/notebook", tags=["notebook"])
paper_router = APIRouter(prefix="/api/papers", tags=["notebook"])

PAGE_LIMIT = 200


def _entry(db: Session, user: User, entry_id: int) -> NotebookEntry:
    entry = db.get(NotebookEntry, entry_id)
    if entry is None or not notebook.can_read(db, user, entry):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry not found")
    return entry


def _one(db: Session, user: User, entry: NotebookEntry) -> dict:
    return notebook.entries_out(db, user, [entry])[0]


def _check_project(db: Session, user: User, project_id: int | None) -> int | None:
    """Writing into a project takes editor rights on it."""
    if not project_id:
        return None
    return get_project_with_role(db, user, project_id, Role.editor).id


def _announce(db: Session, user: User, entry: NotebookEntry) -> None:
    project = db.get(Project, entry.project_id)
    count = db.scalar(
        select(func.count(NotebookEntry.id)).where(NotebookEntry.project_id == project.id)
    )
    title = entry.title or notebook.KIND_LABELS.get(entry.kind, "Note")
    notify(
        db, project_member_ids(db, project), "notebook",
        f"{user.name} added “{title}” to the {project.name} notebook",
        body=f"{count} entries in this project's notebook.",
        link=f"/notebook?entry={entry.id}",
        key=f"notebook:project:{project.id}",
        actor_id=user.id,
    )


def _filtered(
    db: Session,
    user: User,
    project_id: int | None,
    scope: str | None,
    q: str | None,
    kind: str | None,
):
    query = notebook.readable_entries(db, user)
    if project_id is not None:
        get_project_with_role(db, user, project_id, Role.viewer)
        query = query.where(NotebookEntry.project_id == project_id)
    elif scope == "private":
        query = query.where(
            NotebookEntry.user_id == user.id, NotebookEntry.project_id.is_(None)
        )
    elif scope == "mine":
        query = query.where(NotebookEntry.user_id == user.id)
    if kind:
        query = query.where(NotebookEntry.kind == kind)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(
            or_(NotebookEntry.title.ilike(pattern), NotebookEntry.body_md.ilike(pattern))
        )
    return query.order_by(NotebookEntry.entry_date.desc(), NotebookEntry.id.desc())


@router.get("", response_model=list[NotebookEntryOut])
def list_entries(
    project_id: int | None = None,
    scope: str | None = None,
    q: str | None = None,
    kind: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Entries the caller can read, newest first: ``scope=private`` (only
    their private ones), ``scope=mine`` (everything they wrote), or one
    project's with ``project_id``."""
    rows = db.scalars(_filtered(db, user, project_id, scope, q, kind).limit(PAGE_LIMIT)).all()
    return notebook.entries_out(db, user, list(rows))


@router.get("/export.md", response_class=PlainTextResponse)
def export_entries(
    project_id: int | None = None,
    scope: str | None = None,
    q: str | None = None,
    kind: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = db.scalars(_filtered(db, user, project_id, scope, q, kind)).all()
    return PlainTextResponse(
        notebook.entries_markdown(db, user, list(rows)), media_type="text/markdown"
    )


@router.post("", response_model=NotebookEntryOut, status_code=201)
def create_entry(
    req: NotebookEntryIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    entry = NotebookEntry(
        user_id=user.id,
        project_id=_check_project(db, user, req.project_id),
        kind=req.kind,
        title=req.title.strip(),
        body_md=req.body_md,
        entry_date=(req.entry_date or date.today()).isoformat(),
    )
    db.add(entry)
    db.flush()
    notebook.sync_links(db, user, entry)
    if entry.project_id is not None:
        _announce(db, user, entry)
    db.commit()
    db.refresh(entry)
    return _one(db, user, entry)


@router.get("/{entry_id}", response_model=NotebookEntryOut)
def get_entry(
    entry_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return _one(db, user, _entry(db, user, entry_id))


@router.patch("/{entry_id}", response_model=NotebookEntryOut)
def update_entry(
    entry_id: int,
    req: NotebookEntryPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    entry = _entry(db, user, entry_id)
    if entry.user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the author can edit an entry")
    updates = req.model_dump(exclude_unset=True)
    if "project_id" in updates:
        before = entry.project_id
        entry.project_id = _check_project(db, user, updates.pop("project_id"))
        if entry.project_id is not None and entry.project_id != before:
            _announce(db, user, entry)
    if "entry_date" in updates:
        value = updates.pop("entry_date")
        if value is not None:
            entry.entry_date = value.isoformat()
    for field, value in updates.items():
        if value is not None:
            setattr(entry, field, value.strip() if field == "title" else value)
    if "body_md" in updates:
        notebook.sync_links(db, user, entry)
    db.commit()
    db.refresh(entry)
    return _one(db, user, entry)


@router.delete("/{entry_id}", status_code=204)
def delete_entry(
    entry_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    entry = _entry(db, user, entry_id)
    if not notebook.can_delete(db, user, entry):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the author can delete an entry")
    for link in db.scalars(select(NotebookPaper).where(NotebookPaper.entry_id == entry.id)):
        db.delete(link)
    db.delete(entry)
    db.commit()


@paper_router.get("/{paper_id}/notebook", response_model=list[NotebookEntryOut])
def paper_backlinks(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Notebook entries the caller can read that link this paper."""
    get_paper_with_role(db, user, paper_id, Role.viewer)
    linking = select(NotebookPaper.entry_id).where(NotebookPaper.paper_id == paper_id)
    rows = db.scalars(
        notebook.readable_entries(db, user)
        .where(NotebookEntry.id.in_(linking))
        .order_by(NotebookEntry.entry_date.desc(), NotebookEntry.id.desc())
        .limit(PAGE_LIMIT)
    ).all()
    return notebook.entries_out(db, user, list(rows))
