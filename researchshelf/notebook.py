"""Research notebook: dated Markdown entries, private or shared with a
project, linking papers by their ``/papers/<id>`` path.

Readable by the author and, for a project entry, by every project member;
editable only by the author; deletable by the author or the project's
owner. A linked paper is shown to a reader only when they could open it
anyway (its library is theirs, or it is one of the entry's project
papers) — the same redaction the claim ledger applies.
"""

import re
from collections.abc import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .deps import accessible_library_ids, accessible_project_ids, project_role
from .models import (
    NotebookEntry,
    NotebookPaper,
    Paper,
    Project,
    ProjectPaper,
    Role,
    User,
)

PAPER_LINK = re.compile(r"\]\(/papers/(\d+)(?:/read)?(?:[?#][^)\s]*)?\)")
KIND_LABELS = {
    "note": "Note",
    "reading": "Reading log",
    "experiment": "Experiment",
    "meeting": "Meeting",
    "idea": "Idea",
}


def readable_entries(db: Session, user: User):
    """Select of the entries the caller can read: their own, and every
    entry in a project they own or collaborate on."""
    return select(NotebookEntry).where(
        or_(
            NotebookEntry.user_id == user.id,
            NotebookEntry.project_id.in_(accessible_project_ids(db, user)),
        )
    )


def can_read(db: Session, user: User, entry: NotebookEntry) -> bool:
    if entry.user_id == user.id:
        return True
    if entry.project_id is None:
        return False
    project = db.get(Project, entry.project_id)
    return project is not None and project_role(db, user, project) is not None


def can_delete(db: Session, user: User, entry: NotebookEntry) -> bool:
    if entry.user_id == user.id:
        return True
    if entry.project_id is None:
        return False
    project = db.get(Project, entry.project_id)
    return project is not None and project_role(db, user, project) == Role.owner


def linked_ids(body: str) -> list[int]:
    seen: list[int] = []
    for match in PAPER_LINK.finditer(body or ""):
        paper_id = int(match.group(1))
        if paper_id not in seen:
            seen.append(paper_id)
    return seen


def sync_links(db: Session, user: User, entry: NotebookEntry) -> None:
    """Make the entry's paper links match its body, keeping only papers the
    author can read (a link to anything else is just text)."""
    wanted = set(linked_ids(entry.body_md))
    if wanted:
        query = select(Paper.id).where(Paper.id.in_(wanted))
        library_ids = accessible_library_ids(db, user)
        if library_ids is not None:
            query = query.where(Paper.library_id.in_(library_ids))
        wanted = set(db.scalars(query))
    current = {
        link.paper_id: link
        for link in db.scalars(select(NotebookPaper).where(NotebookPaper.entry_id == entry.id))
    }
    for paper_id, link in current.items():
        if paper_id not in wanted:
            db.delete(link)
    for paper_id in wanted - current.keys():
        db.add(NotebookPaper(entry_id=entry.id, paper_id=paper_id))


def _visible_papers(
    db: Session, user: User, entries: Iterable[NotebookEntry]
) -> dict[int, list[Paper]]:
    entries = list(entries)
    if not entries:
        return {}
    rows = db.execute(
        select(NotebookPaper.entry_id, Paper)
        .join(Paper, Paper.id == NotebookPaper.paper_id)
        .where(NotebookPaper.entry_id.in_([e.id for e in entries]))
        .order_by(NotebookPaper.id)
    ).all()
    library_ids = accessible_library_ids(db, user)
    project_of = {e.id: e.project_id for e in entries}
    project_papers: dict[int, set[int]] = {}
    for project_id in {p for p in project_of.values() if p is not None}:
        project_papers[project_id] = set(
            db.scalars(select(ProjectPaper.paper_id).where(ProjectPaper.project_id == project_id))
        )
    out: dict[int, list[Paper]] = {}
    for entry_id, paper in rows:
        project_id = project_of[entry_id]
        visible = (
            library_ids is None
            or paper.library_id in library_ids
            or paper.id in project_papers.get(project_id, set())
        )
        if visible:
            out.setdefault(entry_id, []).append(paper)
    return out


def entries_out(db: Session, user: User, entries: list[NotebookEntry]) -> list[dict]:
    papers = _visible_papers(db, user, entries)
    authors = {
        u.id: u.name
        for u in db.scalars(select(User).where(User.id.in_({e.user_id for e in entries})))
    } if entries else {}
    projects = {
        p.id: p.name
        for p in db.scalars(
            select(Project).where(
                Project.id.in_({e.project_id for e in entries if e.project_id})
            )
        )
    } if entries else {}
    return [
        {
            "id": e.id,
            "kind": e.kind,
            "title": e.title,
            "body_md": e.body_md,
            "entry_date": e.entry_date,
            "project_id": e.project_id,
            "project_name": projects.get(e.project_id),
            "author_id": e.user_id,
            "author_name": authors.get(e.user_id, "Former member"),
            "can_edit": e.user_id == user.id,
            "papers": [{"id": p.id, "title": p.title} for p in papers.get(e.id, [])],
            "created_at": e.created_at,
            "updated_at": e.updated_at,
        }
        for e in entries
    ]


def entries_markdown(db: Session, user: User, entries: list[NotebookEntry]) -> str:
    """Entries as one Markdown document, newest first."""
    parts = ["# Research notebook\n"]
    for entry in entries:
        heading = entry.title or KIND_LABELS.get(entry.kind, "Note")
        parts.append(f"## {entry.entry_date} — {heading}\n")
        parts.append(f"_{KIND_LABELS.get(entry.kind, entry.kind)}_\n")
        if entry.body_md.strip():
            parts.append(entry.body_md.strip() + "\n")
    return "\n".join(parts)


def detach_project(db: Session, project_id: int) -> None:
    """A deleted project's entries go back to being private to their
    authors (never lost, never readable through a reused project id)."""
    for entry in db.scalars(select(NotebookEntry).where(NotebookEntry.project_id == project_id)):
        entry.project_id = None


def repoint_paper(db: Session, keep_id: int, merged_id: int) -> None:
    """After a duplicate merge, links to the merged paper point at the
    keeper — in the link table and in the entries' Markdown."""
    pattern = re.compile(rf"(\]\(/papers/){merged_id}(?=[/?#)])")
    entry_ids = set(
        db.scalars(select(NotebookPaper.entry_id).where(NotebookPaper.paper_id == merged_id))
    )
    for entry in db.scalars(select(NotebookEntry).where(NotebookEntry.id.in_(entry_ids))):
        entry.body_md = pattern.sub(rf"\g<1>{keep_id}", entry.body_md)
    keep_entries = set(
        db.scalars(select(NotebookPaper.entry_id).where(NotebookPaper.paper_id == keep_id))
    )
    for link in db.scalars(select(NotebookPaper).where(NotebookPaper.paper_id == merged_id)):
        if link.entry_id in keep_entries:
            db.delete(link)
        else:
            link.paper_id = keep_id
