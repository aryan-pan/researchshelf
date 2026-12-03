"""The operation journal: every edit to a library's records (metadata, item
type and fields, tags, collection membership, batch edits, merges) is kept
as the fields it changed, before and after, so it can be undone, redone and
read back as history.

An undo restores the "before" values only if every field still holds its
"after" value; when someone has changed one since, nothing is undone (409).
Merges are recorded for the history but can't be undone.
"""

import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import itemtypes
from .ingest import set_paper_tags
from .models import Collection, CollectionPaper, Operation, Paper, PaperTag, Tag, User

METADATA = ("title", "authors", "year", "venue", "doi", "arxiv_id", "abstract")
# What a batch edit may set on many papers at once.
BATCH_FIELDS = ("venue", "year", "item_type")
LABELS = {
    "title": "title", "authors": "authors", "year": "year", "venue": "venue",
    "doi": "DOI", "arxiv_id": "arXiv id", "abstract": "abstract", "details": "type and fields",
    "tags": "tags",
}


class Conflict(Exception):
    """A field changed after the operation; the message names it."""


def _collection_id(field: str) -> int | None:
    if field.startswith("collection:"):
        try:
            return int(field.split(":", 1)[1])
        except ValueError:
            return None
    return None


def read(db: Session, paper: Paper, field: str):
    if field in METADATA:
        return getattr(paper, field)
    if field == "details":
        item_type, fields = itemtypes.type_and_fields(
            itemtypes.details_for(db, [paper.id]).get(paper.id)
        )
        return {"item_type": item_type, "fields": fields}
    if field == "tags":
        return sorted(db.scalars(
            select(Tag.name).join(PaperTag, PaperTag.tag_id == Tag.id)
            .where(PaperTag.paper_id == paper.id)
        ), key=str.lower)
    collection_id = _collection_id(field)
    if collection_id is not None:
        return db.scalar(select(CollectionPaper.id).where(
            CollectionPaper.collection_id == collection_id,
            CollectionPaper.paper_id == paper.id,
        )) is not None
    raise ValueError(f"unknown field {field}")


def write(db: Session, paper: Paper, field: str, value) -> None:
    if field in METADATA:
        setattr(paper, field, value)
    elif field == "details":
        itemtypes.set_details(db, paper, value["item_type"], value["fields"], replace=True)
    elif field == "tags":
        set_paper_tags(db, paper, value)
    elif (collection_id := _collection_id(field)) is not None:
        collection = db.get(Collection, collection_id)
        if collection is None or collection.library_id != paper.library_id:
            raise Conflict("The collection no longer exists")
        link = db.scalar(select(CollectionPaper).where(
            CollectionPaper.collection_id == collection_id,
            CollectionPaper.paper_id == paper.id,
        ))
        if value and link is None:
            db.add(CollectionPaper(collection_id=collection_id, paper_id=paper.id))
        elif not value and link is not None:
            db.delete(link)
    else:
        raise ValueError(f"unknown field {field}")
    db.flush()


def snapshot(db: Session, papers: list[Paper], fields: list[str]) -> dict:
    return {(p.id, f): read(db, p, f) for p in papers for f in fields}


def _same(field: str, a, b) -> bool:
    if field == "tags":
        return sorted(x.lower() for x in a or []) == sorted(x.lower() for x in b or [])
    return a == b


def record(
    db: Session, user: User | None, library_id: int, kind: str, summary: str,
    before: dict, papers: list[Paper], undoable: bool = True,
) -> Operation | None:
    """Journal what changed between ``before`` (from ``snapshot``) and now.
    None when nothing changed. Flushes; the caller commits."""
    db.flush()
    by_id = {p.id: p for p in papers}
    changes = []
    for (paper_id, field), old in before.items():
        new = read(db, by_id[paper_id], field)
        if not _same(field, old, new):
            changes.append({"paper_id": paper_id, "field": field, "before": old, "after": new})
    if not changes and kind != "merge":
        return None
    op = Operation(library_id=library_id, user_id=user.id if user else None, kind=kind,
                   summary=summary[:300], changes_json=json.dumps(changes), undoable=undoable)
    db.add(op)
    db.flush()
    return op


def changes(op: Operation) -> list[dict]:
    try:
        return json.loads(op.changes_json or "[]")
    except ValueError:
        return []


def _apply(db: Session, op: Operation, expect: str, put: str) -> None:
    papers = {
        p.id: p for p in db.scalars(
            select(Paper).where(Paper.id.in_({c["paper_id"] for c in changes(op)}))
        )
    }
    for change in changes(op):
        paper = papers.get(change["paper_id"])
        if paper is None:
            raise Conflict("A paper in this change no longer exists")
        if not _same(change["field"], read(db, paper, change["field"]), change[expect]):
            label = LABELS.get(change["field"], "collections")
            raise Conflict(f"The {label} of “{paper.title[:60]}” changed since")
    for change in changes(op):
        write(db, papers[change["paper_id"]], change["field"], change[put])


def undo(db: Session, op: Operation) -> None:
    if not op.undoable or op.undone_at is not None:
        raise Conflict("This change can't be undone")
    _apply(db, op, "after", "before")
    op.undone_at = datetime.now(timezone.utc).replace(tzinfo=None)


def redo(db: Session, op: Operation) -> None:
    if op.undone_at is None:
        raise Conflict("This change isn't undone")
    if not op.undoable:
        raise Conflict("This change can't be redone")
    _apply(db, op, "before", "after")
    op.undone_at = None


def forget_paper(db: Session, library_id: int, paper_id: int) -> None:
    """A paper was deleted: changes that touched it can no longer be undone
    or redone (its id may be reused by another paper). History keeps them."""
    for op in db.scalars(
        select(Operation).where(
            Operation.library_id == library_id,
            Operation.undoable.is_(True),
            Operation.changes_json.contains(f'"paper_id": {paper_id},'),
        )
    ):
        if any(c.get("paper_id") == paper_id for c in changes(op)):
            op.undoable = False


def last_undoable(db: Session, user: User, library_id: int) -> Operation | None:
    return db.scalar(
        select(Operation)
        .where(Operation.library_id == library_id, Operation.user_id == user.id,
               Operation.undone_at.is_(None), Operation.undoable.is_(True))
        .order_by(Operation.id.desc())
        .limit(1)
    )


def last_redoable(db: Session, user: User, library_id: int) -> Operation | None:
    """The caller's most recently undone change, unless they have made
    another since (a new edit ends the redo chain, as in an editor)."""
    newest = db.scalar(
        select(Operation)
        .where(Operation.library_id == library_id, Operation.user_id == user.id)
        .order_by(Operation.id.desc()).limit(1)
    )
    undone = db.scalar(
        select(Operation)
        .where(Operation.library_id == library_id, Operation.user_id == user.id,
               Operation.undone_at.is_not(None))
        .order_by(Operation.undone_at.desc(), Operation.id.desc()).limit(1)
    )
    if undone is None or newest is None:
        return None
    if newest.undone_at is None and newest.id > undone.id:
        return None
    return undone


def paper_title(paper: Paper) -> str:
    title = paper.title.strip() or "Untitled"
    return f"“{title[:70]}{'…' if len(title) > 70 else ''}”"


def describe_fields(fields: list[str]) -> str:
    names = [LABELS.get(f, f) for f in fields]
    return ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
