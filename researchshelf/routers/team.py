"""Project team tools: tasks, milestones, reading group and wiki (see
``teamwork.py``). Members read; editors change; anyone on the project may
answer a reading-group invitation, and the assignee may move their task."""

from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import career, synthesis, teamwork
from ..deps import get_current_user, get_db, get_project_with_role, project_role
from ..models import (
    Project,
    ProjectMilestone,
    ProjectTask,
    ReadingSession,
    Role,
    SessionRsvp,
    User,
    WikiPage,
    WikiRevision,
    utcnow,
)
from ..notify import notify, project_member_ids
from ..schemas import (
    MilestoneDecision,
    MilestoneIn,
    MilestonePatch,
    ReadingSessionIn,
    ReadingSessionPatch,
    RsvpIn,
    TaskIn,
    TaskPatch,
    WikiPageIn,
)

router = APIRouter(prefix="/api", tags=["team"])
EDITORS = (Role.editor, Role.owner)


def _member_check(db: Session, project: Project, user_id: int | None) -> None:
    if user_id is not None and user_id not in project_member_ids(db, project):
        raise HTTPException(422, "That person isn't a member of this project.")


def _distinct_reviewer(
    db: Session, project: Project, owner_id: int | None, reviewer_id: int | None
) -> None:
    if owner_id is not None and owner_id == reviewer_id and not _solo(db, project):
        raise HTTPException(422, "A milestone's owner can't be its own reviewer.")


def _date(value: str) -> str:
    try:
        return teamwork.valid_date(value)
    except ValueError as exc:
        raise HTTPException(422, "Dates look like 2026-03-31.") from exc


def _project_of(db: Session, user: User, row, minimum: Role) -> Project:
    if row is None:
        raise HTTPException(404, "Not found")
    return get_project_with_role(db, user, row.project_id, minimum)


@router.get("/projects/{project_id}/team")
def team_overview(project_id: int, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """Which team tools the project uses, and its members for pickers."""
    project = get_project_with_role(db, user, project_id, Role.viewer)
    members = [
        {"id": u.id, "name": u.name}
        for u in (db.get(User, uid) for uid in project_member_ids(db, project)) if u
    ]
    counts = {**teamwork.counts(db, project.id), **synthesis.counts(db, project.id),
              **career.counts(db, project.id)}
    return {"counts": counts, "members": members}


# ------------------------------------------------------------------ tasks


@router.get("/projects/{project_id}/tasks")
def list_tasks(project_id: int, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    names, papers = teamwork.Names(db), teamwork.Papers(db, user)
    rows = db.scalars(select(ProjectTask).where(ProjectTask.project_id == project.id)
                      .order_by(ProjectTask.position, ProjectTask.id))
    return [teamwork.task_out(t, names, papers) for t in rows]


@router.post("/projects/{project_id}/tasks", status_code=201)
def create_task(project_id: int, body: TaskIn, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    _member_check(db, project, body.assignee_id)
    last = db.scalar(select(ProjectTask.position).where(ProjectTask.project_id == project.id)
                     .order_by(ProjectTask.position.desc()).limit(1)) or 0
    task = ProjectTask(project_id=project.id, title=body.title.strip(), notes=body.notes,
                       status=body.status, assignee_id=body.assignee_id, due=_date(body.due),
                       paper_id=body.paper_id, position=last + 1, created_by=user.id)
    db.add(task)
    db.flush()
    if body.assignee_id:
        notify(db, [body.assignee_id], "team", f"Task for you: {task.title}",
               body=project.name, link=f"/projects/{project.id}?tab=tasks",
               actor_id=user.id)
    db.commit()
    return teamwork.task_out(task, teamwork.Names(db), teamwork.Papers(db, user))


@router.patch("/project-tasks/{task_id}")
def update_task(task_id: int, body: TaskPatch, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    task = db.get(ProjectTask, task_id)
    project = _project_of(db, user, task, Role.viewer)
    fields = body.model_dump(exclude_unset=True)
    is_editor = project_role(db, user, project) in EDITORS
    if not is_editor and not (task.assignee_id == user.id and set(fields) <= {"status"}):
        raise HTTPException(403, "Requires editor role")
    if "assignee_id" in fields:
        _member_check(db, project, fields["assignee_id"])
        if fields["assignee_id"] and fields["assignee_id"] != task.assignee_id:
            notify(db, [fields["assignee_id"]], "team", f"Task for you: {task.title}",
                   body=project.name, link=f"/projects/{project.id}?tab=tasks",
                   actor_id=user.id)
    if "due" in fields:
        fields["due"] = _date(fields["due"] or "")
    for key, value in fields.items():
        if key == "title":
            value = value.strip()
        setattr(task, key, value)
    task.updated_at = utcnow()
    db.commit()
    return teamwork.task_out(task, teamwork.Names(db), teamwork.Papers(db, user))


@router.delete("/project-tasks/{task_id}", status_code=204)
def delete_task(task_id: int, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    task = db.get(ProjectTask, task_id)
    _project_of(db, user, task, Role.editor)
    db.delete(task)
    db.commit()


# ------------------------------------------------------------------ milestones


@router.get("/projects/{project_id}/milestones")
def list_milestones(project_id: int, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    names = teamwork.Names(db)
    rows = db.scalars(select(ProjectMilestone).where(ProjectMilestone.project_id == project.id)
                      .order_by(ProjectMilestone.position, ProjectMilestone.id))
    out = []
    for m in rows:
        item = teamwork.milestone_out(m, names)
        item["can_decide"] = _can_decide(db, user, project, m)
        out.append(item)
    return out


def _solo(db: Session, project: Project) -> bool:
    return len(set(project_member_ids(db, project))) <= 1


def _can_decide(db: Session, user: User, project: Project, m: ProjectMilestone) -> bool:
    if m.owner_id == user.id and not _solo(db, project):
        return False
    return m.reviewer_id == user.id or project_role(db, user, project) == Role.owner


@router.post("/projects/{project_id}/milestones", status_code=201)
def create_milestone(project_id: int, body: MilestoneIn, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    for uid in (body.owner_id, body.reviewer_id):
        _member_check(db, project, uid)
    _distinct_reviewer(db, project, body.owner_id or user.id, body.reviewer_id)
    last = db.scalar(select(ProjectMilestone.position)
                     .where(ProjectMilestone.project_id == project.id)
                     .order_by(ProjectMilestone.position.desc()).limit(1)) or 0
    m = ProjectMilestone(project_id=project.id, title=body.title.strip(), notes=body.notes,
                         due=_date(body.due), owner_id=body.owner_id or user.id,
                         reviewer_id=body.reviewer_id, position=last + 1)
    db.add(m)
    db.commit()
    return teamwork.milestone_out(m, teamwork.Names(db))


@router.patch("/project-milestones/{milestone_id}")
def update_milestone(milestone_id: int, body: MilestonePatch, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    m = db.get(ProjectMilestone, milestone_id)
    project = _project_of(db, user, m, Role.editor)
    fields = body.model_dump(exclude_unset=True)
    for key in ("owner_id", "reviewer_id"):
        if key in fields:
            _member_check(db, project, fields[key])
    _distinct_reviewer(
        db, project, fields.get("owner_id", m.owner_id), fields.get("reviewer_id", m.reviewer_id)
    )
    if "due" in fields:
        fields["due"] = _date(fields["due"] or "")
    for key, value in fields.items():
        setattr(m, key, value.strip() if key == "title" else value)
    db.commit()
    return teamwork.milestone_out(m, teamwork.Names(db))


@router.post("/project-milestones/{milestone_id}/submit")
def submit_milestone(milestone_id: int, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """The milestone's owner (or an editor) hands it in for sign-off."""
    m = db.get(ProjectMilestone, milestone_id)
    project = _project_of(db, user, m, Role.viewer)
    if m.owner_id != user.id and project_role(db, user, project) not in EDITORS:
        raise HTTPException(403, "Only the milestone's owner or an editor can submit it.")
    m.status, m.feedback = "submitted", ""
    reviewers = [m.reviewer_id] if m.reviewer_id else [
        uid for uid in project_member_ids(db, project)
        if (u := db.get(User, uid)) and project_role(db, u, project) == Role.owner
    ]
    notify(db, reviewers, "team", f"Ready for sign-off: {m.title}",
           body=f"{user.name} · {project.name}",
           link=f"/projects/{project.id}?tab=milestones", actor_id=user.id)
    db.commit()
    return teamwork.milestone_out(m, teamwork.Names(db))


@router.post("/project-milestones/{milestone_id}/decision")
def decide_milestone(milestone_id: int, body: MilestoneDecision,
                     db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The reviewer (or a project owner) signs the milestone off or sends it back."""
    m = db.get(ProjectMilestone, milestone_id)
    project = _project_of(db, user, m, Role.viewer)
    if not _can_decide(db, user, project, m):
        raise HTTPException(403, "Only the reviewer or a project owner can sign this off.")
    if not body.approve and not body.feedback.strip():
        raise HTTPException(422, "Say what needs to change.")
    m.status = "approved" if body.approve else "changes"
    m.feedback = body.feedback.strip()
    m.decided_by, m.decided_at = user.id, utcnow()
    if m.owner_id:
        verdict = "Signed off" if body.approve else "Changes requested"
        notify(db, [m.owner_id], "team", f"{verdict}: {m.title}", body=m.feedback[:300],
               link=f"/projects/{project.id}?tab=milestones", actor_id=user.id)
    db.commit()
    return teamwork.milestone_out(m, teamwork.Names(db))


@router.delete("/project-milestones/{milestone_id}", status_code=204)
def delete_milestone(milestone_id: int, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    m = db.get(ProjectMilestone, milestone_id)
    _project_of(db, user, m, Role.editor)
    db.delete(m)
    db.commit()


# ------------------------------------------------------------------ reading group


def _naive_utc(value):
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


@router.get("/projects/{project_id}/sessions")
def list_sessions(project_id: int, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    names, papers = teamwork.Names(db), teamwork.Papers(db, user)
    rows = db.scalars(select(ReadingSession).where(ReadingSession.project_id == project.id)
                      .order_by(ReadingSession.starts_at))
    return [teamwork.session_out(db, s, user, names, papers) for s in rows]


@router.post("/projects/{project_id}/sessions", status_code=201)
def create_session(project_id: int, body: ReadingSessionIn, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    _member_check(db, project, body.presenter_id)
    s = ReadingSession(project_id=project.id, starts_at=_naive_utc(body.starts_at),
                       title=body.title.strip(), place=body.place.strip(),
                       paper_id=body.paper_id, presenter_id=body.presenter_id,
                       agenda=body.agenda, created_by=user.id)
    db.add(s)
    db.flush()
    papers = teamwork.Papers(db, user)
    # The linked paper's title is redacted per reader, so it stays out of here.
    notify(db, project_member_ids(db, project), "team",
           f"Reading group: {s.title or 'a session was scheduled'}",
           body=f"{project.name} · {s.starts_at:%a %d %b %H:%M} UTC",
           link=f"/projects/{project.id}?tab=sessions", actor_id=user.id)
    db.commit()
    return teamwork.session_out(db, s, user, teamwork.Names(db), papers)


@router.patch("/reading-sessions/{session_id}")
def update_session(session_id: int, body: ReadingSessionPatch, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    s = db.get(ReadingSession, session_id)
    project = _project_of(db, user, s, Role.editor)
    fields = body.model_dump(exclude_unset=True)
    if "presenter_id" in fields:
        _member_check(db, project, fields["presenter_id"])
    if fields.get("starts_at"):
        fields["starts_at"] = _naive_utc(fields["starts_at"])
    for key, value in fields.items():
        if value is None and key == "starts_at":
            continue
        setattr(s, key, value)
    db.commit()
    return teamwork.session_out(db, s, user, teamwork.Names(db), teamwork.Papers(db, user))


@router.put("/reading-sessions/{session_id}/rsvp")
def rsvp(session_id: int, body: RsvpIn, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    s = db.get(ReadingSession, session_id)
    _project_of(db, user, s, Role.viewer)
    row = db.get(SessionRsvp, (s.id, user.id))
    if row is None:
        db.add(SessionRsvp(session_id=s.id, user_id=user.id, answer=body.answer))
    else:
        row.answer = body.answer
    db.commit()
    return teamwork.session_out(db, s, user, teamwork.Names(db), teamwork.Papers(db, user))


@router.delete("/reading-sessions/{session_id}", status_code=204)
def delete_session(session_id: int, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    s = db.get(ReadingSession, session_id)
    _project_of(db, user, s, Role.editor)
    teamwork.delete_session(db, s)
    db.commit()


# ------------------------------------------------------------------ wiki


def _page_out(page: WikiPage, names: teamwork.Names) -> dict:
    return {"slug": page.slug, "title": page.title, "body_md": page.body_md,
            "pinned": page.pinned, "updated_at": page.updated_at,
            "updated_by_name": names.get(page.updated_by)}


@router.get("/projects/{project_id}/wiki")
def list_pages(project_id: int, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    names = teamwork.Names(db)
    rows = db.scalars(select(WikiPage).where(WikiPage.project_id == project.id)
                      .order_by(WikiPage.pinned.desc(), WikiPage.title))
    return [{"slug": p.slug, "title": p.title, "pinned": p.pinned, "updated_at": p.updated_at,
             "updated_by_name": names.get(p.updated_by)} for p in rows]


def _page(db: Session, project_id: int, slug: str) -> WikiPage:
    page = db.scalar(select(WikiPage).where(WikiPage.project_id == project_id,
                                            WikiPage.slug == slug))
    if page is None:
        raise HTTPException(404, "No such page")
    return page


@router.get("/projects/{project_id}/wiki/{slug}")
def get_page(project_id: int, slug: str, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    return _page_out(_page(db, project.id, slug), teamwork.Names(db))


@router.post("/projects/{project_id}/wiki", status_code=201)
def create_page(project_id: int, body: WikiPageIn, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    base = teamwork.slugify(body.title)
    slug, n = base, 2
    while db.scalar(select(WikiPage.id).where(WikiPage.project_id == project.id,
                                              WikiPage.slug == slug)):
        slug, n = f"{base}-{n}", n + 1
    page = teamwork.save_page(db, project.id, slug, body.title.strip(), body.body_md,
                              user.id, body.pinned)
    db.commit()
    return _page_out(page, teamwork.Names(db))


@router.put("/projects/{project_id}/wiki/{slug}")
def update_page(project_id: int, slug: str, body: WikiPageIn, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    _page(db, project.id, slug)
    page = teamwork.save_page(db, project.id, slug, body.title.strip(), body.body_md,
                              user.id, body.pinned)
    db.commit()
    return _page_out(page, teamwork.Names(db))


@router.get("/projects/{project_id}/wiki/{slug}/history")
def page_history(project_id: int, slug: str, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    page = _page(db, project.id, slug)
    names = teamwork.Names(db)
    rows = db.scalars(select(WikiRevision).where(WikiRevision.page_id == page.id)
                      .order_by(WikiRevision.edited_at.desc(), WikiRevision.id.desc()))
    return [{"id": r.id, "title": r.title, "body_md": r.body_md, "edited_at": r.edited_at,
             "edited_by_name": names.get(r.edited_by)} for r in rows]


@router.delete("/projects/{project_id}/wiki/{slug}", status_code=204)
def delete_page(project_id: int, slug: str, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    teamwork.delete_page(db, _page(db, project.id, slug))
    db.commit()
