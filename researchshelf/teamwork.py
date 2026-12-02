"""Project team tools: a task board, milestones with sign-off, a reading
group (journal club) and a wiki. Each is optional and appears in a project
once someone starts using it. Serialization (with per-reader redaction of
linked papers), the wiki's slugs and revisions, and lifecycle hooks for
project delete and duplicate merge."""

import re
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .deps import accessible_library_ids
from .models import (
    Paper,
    ProjectMilestone,
    ProjectTask,
    ReadingSession,
    SessionRsvp,
    User,
    WikiPage,
    WikiRevision,
)

TASK_STATUSES = ("todo", "doing", "done")
MILESTONE_STATUSES = ("planned", "submitted", "approved", "changes")
RSVP_ANSWERS = ("going", "maybe", "no")
KEEP_REVISIONS = 50
TOOLS = ("tasks", "milestones", "sessions", "wiki")


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:100] or "page"


def valid_date(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    date.fromisoformat(value)
    return value


class Papers:
    """Titles of linked papers, shown only to members who can read them."""

    def __init__(self, db: Session, user: User):
        self.db = db
        self.libraries = accessible_library_ids(db, user)
        self.cache: dict[int, dict | None] = {}

    def get(self, paper_id: int | None) -> dict | None:
        if not paper_id:
            return None
        if paper_id not in self.cache:
            paper = self.db.get(Paper, paper_id)
            readable = paper is not None and (
                self.libraries is None or paper.library_id in self.libraries
            )
            self.cache[paper_id] = (
                {"id": paper.id, "title": paper.title} if readable else None
            )
        return self.cache[paper_id]


class Names:
    def __init__(self, db: Session):
        self.db = db
        self.cache: dict[int, str] = {}

    def get(self, user_id: int | None) -> str:
        if not user_id:
            return ""
        if user_id not in self.cache:
            user = self.db.get(User, user_id)
            self.cache[user_id] = user.name if user else ""
        return self.cache[user_id]


def counts(db: Session, project_id: int) -> dict[str, int]:
    def count(model) -> int:
        return db.scalar(select(func.count()).select_from(model).where(
            model.project_id == project_id)) or 0

    return {
        "tasks": count(ProjectTask),
        "milestones": count(ProjectMilestone),
        "sessions": count(ReadingSession),
        "wiki": count(WikiPage),
    }


def task_out(task: ProjectTask, names: Names, papers: Papers) -> dict:
    return {
        "id": task.id, "title": task.title, "notes": task.notes, "status": task.status,
        "assignee_id": task.assignee_id, "assignee_name": names.get(task.assignee_id),
        "due": task.due, "paper": papers.get(task.paper_id), "position": task.position,
        "updated_at": task.updated_at,
    }


def milestone_out(m: ProjectMilestone, names: Names) -> dict:
    return {
        "id": m.id, "title": m.title, "notes": m.notes, "due": m.due, "status": m.status,
        "owner_id": m.owner_id, "owner_name": names.get(m.owner_id),
        "reviewer_id": m.reviewer_id, "reviewer_name": names.get(m.reviewer_id),
        "feedback": m.feedback, "decided_by_name": names.get(m.decided_by),
        "decided_at": m.decided_at, "position": m.position,
    }


def session_out(db: Session, s: ReadingSession, user: User, names: Names, papers: Papers) -> dict:
    rsvps = list(db.scalars(select(SessionRsvp).where(SessionRsvp.session_id == s.id)))
    return {
        "id": s.id, "title": s.title, "starts_at": s.starts_at, "place": s.place,
        "paper": papers.get(s.paper_id), "presenter_id": s.presenter_id,
        "presenter_name": names.get(s.presenter_id), "agenda": s.agenda,
        "takeaways": s.takeaways,
        "going": [names.get(r.user_id) for r in rsvps if r.answer == "going"],
        "maybe": [names.get(r.user_id) for r in rsvps if r.answer == "maybe"],
        "my_answer": next((r.answer for r in rsvps if r.user_id == user.id), ""),
    }


def save_page(
    db: Session, project_id: int, slug: str, title: str, body: str, user_id: int,
    pinned: bool | None,
) -> WikiPage:
    page = db.scalar(select(WikiPage).where(
        WikiPage.project_id == project_id, WikiPage.slug == slug))
    if page is None:
        page = WikiPage(project_id=project_id, slug=slug, title=title, body_md=body,
                        pinned=bool(pinned), updated_by=user_id)
        db.add(page)
        db.flush()
        return page
    if page.body_md != body or page.title != title:
        db.add(WikiRevision(page_id=page.id, title=page.title, body_md=page.body_md,
                            edited_by=page.updated_by, edited_at=page.updated_at))
        db.flush()
        old = list(db.scalars(
            select(WikiRevision.id).where(WikiRevision.page_id == page.id)
            .order_by(WikiRevision.edited_at.desc(), WikiRevision.id.desc())
            .offset(KEEP_REVISIONS)
        ))
        if old:
            db.execute(delete(WikiRevision).where(WikiRevision.id.in_(old)))
    page.title, page.body_md, page.updated_by = title, body, user_id
    if pinned is not None:
        page.pinned = pinned
    from .models import utcnow

    page.updated_at = utcnow()
    return page


def delete_page(db: Session, page: WikiPage) -> None:
    db.execute(delete(WikiRevision).where(WikiRevision.page_id == page.id))
    db.delete(page)


def delete_session(db: Session, session: ReadingSession) -> None:
    db.execute(delete(SessionRsvp).where(SessionRsvp.session_id == session.id))
    db.delete(session)


def remove_project(db: Session, project_id: int) -> None:
    """Project delete: its tasks, milestones, sessions and wiki go with it."""
    for page in db.scalars(select(WikiPage).where(WikiPage.project_id == project_id)):
        delete_page(db, page)
    for session in db.scalars(
        select(ReadingSession).where(ReadingSession.project_id == project_id)
    ):
        delete_session(db, session)
    db.execute(delete(ProjectTask).where(ProjectTask.project_id == project_id))
    db.execute(delete(ProjectMilestone).where(ProjectMilestone.project_id == project_id))


def remove_paper(db: Session, paper_id: int, into: int | None) -> None:
    """Duplicate merge: links follow the surviving paper."""
    for model in (ProjectTask, ReadingSession):
        for row in db.scalars(select(model).where(model.paper_id == paper_id)):
            row.paper_id = into
