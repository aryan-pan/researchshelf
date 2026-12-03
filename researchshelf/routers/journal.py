"""Edit history for a library: undo, redo and batch edits."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import itemtypes, journal
from ..deps import get_current_user, get_db, get_library_with_role
from ..models import Collection, Operation, Paper, Role, User

router = APIRouter(prefix="/api", tags=["journal"])


class OperationOut(BaseModel):
    id: int
    kind: str
    summary: str
    user_name: str
    created_at: datetime
    undone_at: datetime | None
    can_undo: bool
    can_redo: bool
    papers: int


class BatchEdit(BaseModel):
    paper_ids: list[int] = Field(min_length=1, max_length=5000)
    # venue, year or item_type; an empty venue or year clears it.
    set: dict[str, str | int | None] = {}
    add_tags: list[str] = Field(default=[], max_length=50)
    remove_tags: list[str] = Field(default=[], max_length=50)
    add_to_collection: int | None = None
    remove_from_collection: int | None = None


class BatchResult(BaseModel):
    changed: int
    operation: OperationOut | None


def _out(db: Session, op: Operation) -> OperationOut:
    user = db.get(User, op.user_id) if op.user_id else None
    changes = journal.changes(op)
    return OperationOut(
        id=op.id, kind=op.kind, summary=op.summary,
        user_name=(user.name or user.email) if user else "",
        created_at=op.created_at, undone_at=op.undone_at,
        can_undo=op.undoable and op.undone_at is None,
        can_redo=op.undoable and op.undone_at is not None,
        papers=len({c["paper_id"] for c in changes}),
    )


@router.get("/libraries/{library_id}/operations", response_model=list[OperationOut])
def list_operations(
    library_id: int,
    limit: int = 50,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The library's recent edits, newest first."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    ops = db.scalars(
        select(Operation).where(Operation.library_id == library.id)
        .order_by(Operation.id.desc()).limit(max(1, min(limit, 200)))
    )
    return [_out(db, op) for op in ops]


def _run(db: Session, op: Operation | None, action) -> OperationOut:
    if op is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing to do")
    try:
        action(db, op)
    except journal.Conflict as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    db.commit()
    return _out(db, op)


@router.post("/libraries/{library_id}/undo", response_model=OperationOut)
def undo_last(
    library_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Undo the caller's latest edit in this library."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    return _run(db, journal.last_undoable(db, user, library.id), journal.undo)


@router.post("/libraries/{library_id}/redo", response_model=OperationOut)
def redo_last(
    library_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Redo the caller's latest undone edit, if they haven't edited since."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    return _run(db, journal.last_redoable(db, user, library.id), journal.redo)


def _operation(db: Session, user: User, operation_id: int) -> Operation:
    op = db.get(Operation, operation_id)
    if op is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_library_with_role(db, user, op.library_id, Role.editor)
    return op


@router.post("/operations/{operation_id}/undo", response_model=OperationOut)
def undo_operation(
    operation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    return _run(db, _operation(db, user, operation_id), journal.undo)


@router.post("/operations/{operation_id}/redo", response_model=OperationOut)
def redo_operation(
    operation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    return _run(db, _operation(db, user, operation_id), journal.redo)


def _clean_tags(names: list[str]) -> list[str]:
    return [n for n in (" ".join(x.split())[:100] for x in names) if n]


@router.post("/libraries/{library_id}/papers/batch", response_model=BatchResult)
def batch_edit(
    library_id: int,
    req: BatchEdit,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Change a field, tags or a collection on many papers at once, as one
    edit that undoes together."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    unknown = set(req.set) - set(journal.BATCH_FIELDS)
    if unknown:
        raise HTTPException(422, f"Can't batch-edit {', '.join(sorted(unknown))}")
    values = dict(req.set)
    if "year" in values:
        year = values["year"]
        if year in (None, ""):
            values["year"] = None
        else:
            try:
                values["year"] = int(year)
            except (TypeError, ValueError) as exc:
                raise HTTPException(422, "Year must be a number") from exc
            if not 0 < values["year"] < 3000:
                raise HTTPException(422, "Year must be a number")
    if "venue" in values:
        values["venue"] = str(values["venue"] or "").strip()[:500] or None
    if "item_type" in values and values["item_type"] not in itemtypes.TYPES:
        raise HTTPException(422, "Unknown item type")
    add_tags, remove_tags = _clean_tags(req.add_tags), _clean_tags(req.remove_tags)
    collections = {}
    for key in ("add_to_collection", "remove_from_collection"):
        cid = getattr(req, key)
        if cid is not None:
            collection = db.get(Collection, cid)
            if collection is None or collection.library_id != library.id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not in this library")
            collections[key] = collection
    if not (values or add_tags or remove_tags or collections):
        raise HTTPException(422, "Nothing to change")
    papers = list(db.scalars(select(Paper).where(Paper.id.in_(set(req.paper_ids)))))
    if len(papers) != len(set(req.paper_ids)) or any(p.library_id != library.id for p in papers):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not in this library")

    fields = [f for f in ("venue", "year") if f in values]
    if "item_type" in values:
        fields.append("details")
    if add_tags or remove_tags:
        fields.append("tags")
    fields += [f"collection:{c.id}" for c in collections.values()]
    before = journal.snapshot(db, papers, fields)
    drop = {t.lower() for t in remove_tags}
    for paper in papers:
        for field in ("venue", "year"):
            if field in values:
                setattr(paper, field, values[field])
        if "item_type" in values:
            itemtypes.set_details(db, paper, values["item_type"])
        if "tags" in fields:
            current = [t for t in before[(paper.id, "tags")] if t.lower() not in drop]
            journal.write(db, paper, "tags", current + add_tags)
        if "add_to_collection" in collections:
            journal.write(db, paper, f"collection:{collections['add_to_collection'].id}", True)
        if "remove_from_collection" in collections:
            journal.write(
                db, paper, f"collection:{collections['remove_from_collection'].id}", False
            )
    op = journal.record(db, user, library.id, "batch", "", before, papers)
    if op is None:
        db.commit()
        return BatchResult(changed=0, operation=None)
    changed = len({c["paper_id"] for c in journal.changes(op)})
    parts = []
    if "venue" in values:
        parts.append(f"set the venue to “{values['venue']}”" if values["venue"]
                     else "cleared the venue")
    if "year" in values:
        parts.append(f"set the year to {values['year']}" if values["year"]
                     else "cleared the year")
    if "item_type" in values:
        parts.append(f"set the type to {itemtypes.TYPES[values['item_type']].label.lower()}")
    if add_tags:
        parts.append("tagged " + ", ".join(f"“{t}”" for t in add_tags))
    if remove_tags:
        parts.append("removed the tag " + ", ".join(f"“{t}”" for t in remove_tags))
    if "add_to_collection" in collections:
        parts.append(f"added to “{collections['add_to_collection'].name}”")
    if "remove_from_collection" in collections:
        parts.append(f"removed from “{collections['remove_from_collection'].name}”")
    text = "; ".join(parts)
    op.summary = f"{text[0].upper()}{text[1:]} on {changed} paper{'s' if changed != 1 else ''}"
    db.commit()
    return BatchResult(changed=changed, operation=_out(db, op))
