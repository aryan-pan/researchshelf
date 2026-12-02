"""Citation styles, version history, review comments and submission
tracking for manuscripts (see ``manuscript_history.py`` and
``citestyles.py``)."""

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import citestyles
from .. import manuscript_history as history
from ..deps import get_current_user, get_db
from ..latex import papers_with_citekeys
from ..models import (
    ROLE_ORDER,
    Manuscript,
    ManuscriptComment,
    ManuscriptSubmission,
    ManuscriptVersion,
    ReviewerPoint,
    Role,
    SubmissionEvent,
    User,
    utcnow,
)
from ..notify import notify
from ..richtext import cited_keys
from ..schemas import (
    CitationStyleOut,
    CommentIn,
    CommentOut,
    CommentPatch,
    ManuscriptCitations,
    ReviewerPointIn,
    ReviewerPointOut,
    ReviewerPointPatch,
    StyleIn,
    SubmissionIn,
    SubmissionOut,
    SubmissionPatch,
    VersionCreate,
    VersionDetail,
    VersionOut,
    VersionPatch,
)
from .manuscripts import _caller_role, _get_manuscript

router = APIRouter(prefix="/api/manuscripts", tags=["manuscripts"])
styles_router = APIRouter(prefix="/api", tags=["manuscripts"])


def _role(db: Session, user: User, manuscript: Manuscript) -> Role:
    return _caller_role(db, user, manuscript)


def _names(db: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids)))}


# ------------------------------------------------------------------ styles


@styles_router.get("/citation-styles", response_model=list[CitationStyleOut])
def list_styles(user: User = Depends(get_current_user)):
    return citestyles.catalog()


@router.get("/{manuscript_id}/citations", response_model=ManuscriptCitations)
def manuscript_citations(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """In-text labels for this manuscript in its citation style."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    style = citestyles.style_of(db, manuscript.id)
    owner = db.get(User, manuscript.owner_id)
    papers = {key: paper for paper, key in papers_with_citekeys(db, owner)}
    return {
        "style": style.key, "numeric": style.numeric, "open": style.open,
        "close": style.close, "separator": style.separator,
        "labels": citestyles.labels(style, papers, cited_keys(manuscript.content)),
    }


@router.put("/{manuscript_id}/style", response_model=ManuscriptCitations)
def set_manuscript_style(
    manuscript_id: int,
    req: StyleIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    if req.style not in citestyles.STYLES:
        raise HTTPException(422, f"Unknown citation style: {req.style}")
    citestyles.set_style(db, manuscript.id, req.style)
    db.commit()
    return manuscript_citations(manuscript_id, db, user)


# ------------------------------------------------------------------ versions


def _version_out(version: ManuscriptVersion, names: dict, sent: dict) -> dict:
    return {
        "id": version.id, "kind": version.kind, "label": version.label,
        "author_name": names.get(version.author_id, ""),
        "created_at": version.created_at, "updated_at": version.updated_at,
        "words": history.word_count(version.content),
        "submitted_to": sent.get(version.id, ""),
        "content": version.content,
    }


def _sent(db: Session, manuscript_id: int) -> dict[int, str]:
    return {
        s.version_id: s.venue
        for s in db.scalars(
            select(ManuscriptSubmission).where(
                ManuscriptSubmission.manuscript_id == manuscript_id,
                ManuscriptSubmission.version_id.is_not(None),
            )
        )
    }


def _get_version(db: Session, manuscript: Manuscript, version_id: int) -> ManuscriptVersion:
    version = db.get(ManuscriptVersion, version_id)
    if version is None or version.manuscript_id != manuscript.id:
        raise HTTPException(404, "Version not found")
    return version


@router.get("/{manuscript_id}/versions", response_model=list[VersionOut])
def list_versions(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The manuscript's history, newest first (without the text)."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    versions = list(db.scalars(
        select(ManuscriptVersion)
        .where(ManuscriptVersion.manuscript_id == manuscript.id)
        .order_by(ManuscriptVersion.id.desc())
    ))
    names = _names(db, [v.author_id for v in versions])
    sent = _sent(db, manuscript.id)
    return [_version_out(v, names, sent) for v in versions]


@router.get("/{manuscript_id}/versions/{version_id}", response_model=VersionDetail)
def get_version(
    manuscript_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    version = _get_version(db, manuscript, version_id)
    return _version_out(version, _names(db, [version.author_id]), _sent(db, manuscript.id))


@router.post("/{manuscript_id}/versions", response_model=VersionOut, status_code=201)
def name_current_version(
    manuscript_id: int,
    req: VersionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Keep the current text as a named version."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    history.before_edit(db, manuscript)
    version = history.snapshot(db, manuscript, user.id, req.label.strip())
    db.commit()
    return _version_out(version, {user.id: user.name}, {})


@router.patch("/{manuscript_id}/versions/{version_id}", response_model=VersionOut)
def rename_version(
    manuscript_id: int,
    version_id: int,
    req: VersionPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Name (or rename) a version; a named version is kept for good. An
    empty label returns a version to automatic pruning."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    version = _get_version(db, manuscript, version_id)
    version.label = req.label.strip()
    version.kind = history.NAMED if version.label else history.AUTO
    db.commit()
    return _version_out(version, _names(db, [version.author_id]), _sent(db, manuscript.id))


@router.delete("/{manuscript_id}/versions/{version_id}", status_code=204)
def delete_version(
    manuscript_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.owner)
    version = _get_version(db, manuscript, version_id)
    if version.id in _sent(db, manuscript.id):
        raise HTTPException(409, "This version is what a submission sent; it is kept.")
    db.delete(version)
    db.commit()
    return Response(status_code=204)


@router.post("/{manuscript_id}/versions/{version_id}/restore", response_model=VersionOut)
def restore_version(
    manuscript_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Make this version the manuscript's text. The text it replaces is kept
    as a named version first, so a restore can itself be undone."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    version = _get_version(db, manuscript, version_id)
    history.before_edit(db, manuscript)
    history.restore(db, manuscript, version, user.id)
    db.commit()
    latest = history.latest_version(db, manuscript.id)
    return _version_out(latest, {user.id: user.name}, {})


# ------------------------------------------------------------------ comments


def _get_comment(db: Session, manuscript: Manuscript, comment_id: int) -> ManuscriptComment:
    comment = db.get(ManuscriptComment, comment_id)
    if comment is None or comment.manuscript_id != manuscript.id:
        raise HTTPException(404, "Comment not found")
    return comment


def _threads(db: Session, user: User, manuscript: Manuscript) -> list[dict]:
    comments = list(db.scalars(
        select(ManuscriptComment)
        .where(ManuscriptComment.manuscript_id == manuscript.id)
        .order_by(ManuscriptComment.created_at, ManuscriptComment.id)
    ))
    names = _names(db, [c.author_id for c in comments] + [c.resolved_by for c in comments])
    can_review = ROLE_ORDER[_role(db, user, manuscript)] >= ROLE_ORDER[Role.editor]

    def out(c: ManuscriptComment) -> dict:
        return {
            "id": c.id, "parent_id": c.parent_id, "author_id": c.author_id,
            "author_name": names.get(c.author_id, ""), "quote": c.quote, "body": c.body,
            "created_at": c.created_at, "updated_at": c.updated_at,
            "resolved_at": c.resolved_at,
            "resolved_by_name": names.get(c.resolved_by, "") if c.resolved_by else "",
            "can_edit": c.author_id == user.id,
            "can_resolve": c.parent_id is None and (can_review or c.author_id == user.id),
            "replies": [],
        }

    roots = {c.id: out(c) for c in comments if c.parent_id is None}
    for c in comments:
        if c.parent_id is not None and c.parent_id in roots:
            roots[c.parent_id]["replies"].append(out(c))
    return list(roots.values())


@router.get("/{manuscript_id}/comments", response_model=list[CommentOut])
def list_comments(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Review threads, oldest first, each with its replies."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    return _threads(db, user, manuscript)


@router.post("/{manuscript_id}/comments", response_model=list[CommentOut], status_code=201)
def add_comment(
    manuscript_id: int,
    req: CommentIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Comment on the manuscript (anyone who can read it), optionally on a
    quoted passage, or reply to a thread. The author and everyone already
    in the discussion are notified."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    parent_id = None
    if req.parent_id is not None:
        parent = _get_comment(db, manuscript, req.parent_id)
        parent_id = parent.parent_id or parent.id
        root = db.get(ManuscriptComment, parent_id)
        if root.resolved_at is not None:
            root.resolved_at = None
            root.resolved_by = None
    comment = ManuscriptComment(
        manuscript_id=manuscript.id, author_id=user.id, parent_id=parent_id,
        quote="" if parent_id else req.quote.strip(), body=req.body.strip(),
    )
    db.add(comment)
    db.flush()
    participants = set(db.scalars(
        select(ManuscriptComment.author_id).where(
            ManuscriptComment.manuscript_id == manuscript.id
        )
    ))
    notify(
        db, participants | {manuscript.owner_id}, "manuscript",
        f"{user.name} commented on “{manuscript.name}”",
        comment.body[:300],
        link=f"/manuscripts/{manuscript.id}?comment={parent_id or comment.id}",
        key=f"manuscript-comments:{manuscript.id}", actor_id=user.id,
    )
    db.commit()
    return _threads(db, user, manuscript)


@router.patch("/{manuscript_id}/comments/{comment_id}", response_model=list[CommentOut])
def update_comment(
    manuscript_id: int,
    comment_id: int,
    req: CommentPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Edit your own comment; resolve or reopen a thread (its author, or
    anyone who can edit the manuscript)."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    comment = _get_comment(db, manuscript, comment_id)
    if req.body is not None:
        if comment.author_id != user.id:
            raise HTTPException(403, "You can only edit your own comments")
        comment.body = req.body.strip()
        comment.updated_at = utcnow()
    if req.resolved is not None:
        if comment.parent_id is not None:
            raise HTTPException(422, "Resolve the thread, not a reply")
        can_review = ROLE_ORDER[_role(db, user, manuscript)] >= ROLE_ORDER[Role.editor]
        if not can_review and comment.author_id != user.id:
            raise HTTPException(403, "Only editors or the commenter can resolve this")
        comment.resolved_at = utcnow() if req.resolved else None
        comment.resolved_by = user.id if req.resolved else None
    db.commit()
    return _threads(db, user, manuscript)


@router.delete("/{manuscript_id}/comments/{comment_id}", response_model=list[CommentOut])
def delete_comment(
    manuscript_id: int,
    comment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete your own comment (the manuscript's author may delete any); a
    thread goes with its replies."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    comment = _get_comment(db, manuscript, comment_id)
    if comment.author_id != user.id and _role(db, user, manuscript) != Role.owner:
        raise HTTPException(403, "You can only delete your own comments")
    if comment.parent_id is None:
        for reply in db.scalars(
            select(ManuscriptComment).where(ManuscriptComment.parent_id == comment.id)
        ):
            db.delete(reply)
        db.flush()
    db.delete(comment)
    db.commit()
    return _threads(db, user, manuscript)


# ------------------------------------------------------------------ submissions


def _submissions(db: Session, manuscript: Manuscript) -> list[dict]:
    subs = list(db.scalars(
        select(ManuscriptSubmission)
        .where(ManuscriptSubmission.manuscript_id == manuscript.id)
        .order_by(ManuscriptSubmission.created_at.desc(), ManuscriptSubmission.id.desc())
    ))
    ids = [s.id for s in subs]
    events = list(db.scalars(
        select(SubmissionEvent)
        .where(SubmissionEvent.submission_id.in_(ids))
        .order_by(SubmissionEvent.on, SubmissionEvent.id)
    )) if ids else []
    points = list(db.scalars(
        select(ReviewerPoint)
        .where(ReviewerPoint.submission_id.in_(ids))
        .order_by(ReviewerPoint.round, ReviewerPoint.reviewer, ReviewerPoint.position,
                  ReviewerPoint.id)
    )) if ids else []
    names = _names(db, [e.user_id for e in events])
    versions = {
        v.id: v for v in db.scalars(
            select(ManuscriptVersion).where(
                ManuscriptVersion.id.in_([s.version_id for s in subs if s.version_id])
            )
        )
    }
    return [
        {
            "id": s.id, "venue": s.venue, "status": s.status,
            "status_label": history.STATUSES.get(s.status, s.status),
            "submitted_on": s.submitted_on, "decision_on": s.decision_on,
            "reference": s.reference, "url": s.url, "notes": s.notes,
            "version_id": s.version_id,
            "version_label": versions[s.version_id].label if s.version_id in versions else "",
            "created_at": s.created_at, "updated_at": s.updated_at,
            "events": [
                {"status": e.status, "on": e.on, "note": e.note,
                 "user_name": names.get(e.user_id, "")}
                for e in events if e.submission_id == s.id
            ],
            "points": [p for p in points if p.submission_id == s.id],
        }
        for s in subs
    ]


def _get_submission(
    db: Session, manuscript: Manuscript, submission_id: int
) -> ManuscriptSubmission:
    submission = db.get(ManuscriptSubmission, submission_id)
    if submission is None or submission.manuscript_id != manuscript.id:
        raise HTTPException(404, "Submission not found")
    return submission


@router.get("/{manuscript_id}/submissions", response_model=list[SubmissionOut])
def list_submissions(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Where this manuscript has been sent, newest first: status timeline,
    the version sent, and the reviewers' points with responses."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    return _submissions(db, manuscript)


@router.post("/{manuscript_id}/submissions", response_model=list[SubmissionOut],
             status_code=201)
def add_submission(
    manuscript_id: int,
    req: SubmissionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    submission = ManuscriptSubmission(
        manuscript_id=manuscript.id, venue=req.venue.strip(), status="planned",
        reference=req.reference.strip(), url=req.url.strip(), notes=req.notes,
    )
    db.add(submission)
    db.flush()
    history.before_edit(db, manuscript)
    history.set_status(db, manuscript, submission, req.status, user.id, on=req.submitted_on)
    db.commit()
    return _submissions(db, manuscript)


@router.patch("/{manuscript_id}/submissions/{submission_id}",
              response_model=list[SubmissionOut])
def update_submission(
    manuscript_id: int,
    submission_id: int,
    req: SubmissionPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Edit a submission. A status change is logged in its timeline (dated
    ``status_on``, default today); sending or resending keeps a named
    version of the text that went out."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    submission = _get_submission(db, manuscript, submission_id)
    updates = req.model_dump(exclude_unset=True, exclude={"status", "status_on", "status_note"})
    for field, value in updates.items():
        setattr(submission, field, value.strip() if isinstance(value, str) else value)
    if req.status is not None and req.status != submission.status:
        history.before_edit(db, manuscript)
        history.set_status(
            db, manuscript, submission, req.status, user.id,
            note=req.status_note, on=req.status_on,
        )
    submission.updated_at = utcnow()
    db.commit()
    return _submissions(db, manuscript)


@router.delete("/{manuscript_id}/submissions/{submission_id}", status_code=204)
def delete_submission(
    manuscript_id: int,
    submission_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a submission record; the version it sent stays in history."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    submission = _get_submission(db, manuscript, submission_id)
    for model in (ReviewerPoint, SubmissionEvent):
        for row in db.scalars(select(model).where(model.submission_id == submission.id)):
            db.delete(row)
    db.delete(submission)
    db.commit()
    return Response(status_code=204)


@router.post("/{manuscript_id}/submissions/{submission_id}/points",
             response_model=list[ReviewerPointOut], status_code=201)
def add_points(
    manuscript_id: int,
    submission_id: int,
    req: ReviewerPointIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Add a reviewer's point, or paste a whole review with ``split`` to
    get one point per numbered item or paragraph."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    submission = _get_submission(db, manuscript, submission_id)
    texts = history.split_points(req.comment) if req.split else [req.comment.strip()]
    start = len(list(db.scalars(
        select(ReviewerPoint.id).where(
            ReviewerPoint.submission_id == submission.id,
            ReviewerPoint.reviewer == req.reviewer.strip(),
            ReviewerPoint.round == req.round,
        )
    )))
    for n, text in enumerate(texts):
        db.add(ReviewerPoint(
            submission_id=submission.id, round=req.round, reviewer=req.reviewer.strip(),
            position=start + n, comment=text,
        ))
    db.commit()
    return list(db.scalars(
        select(ReviewerPoint)
        .where(ReviewerPoint.submission_id == submission.id)
        .order_by(ReviewerPoint.round, ReviewerPoint.reviewer, ReviewerPoint.position,
                  ReviewerPoint.id)
    ))


def _get_point(db: Session, submission: ManuscriptSubmission, point_id: int) -> ReviewerPoint:
    point = db.get(ReviewerPoint, point_id)
    if point is None or point.submission_id != submission.id:
        raise HTTPException(404, "Reviewer point not found")
    return point


@router.patch("/{manuscript_id}/submissions/{submission_id}/points/{point_id}",
              response_model=ReviewerPointOut)
def update_point(
    manuscript_id: int,
    submission_id: int,
    point_id: int,
    req: ReviewerPointPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    point = _get_point(db, _get_submission(db, manuscript, submission_id), point_id)
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(point, field, value)
    if req.response and req.status is None and point.status == "open":
        point.status = "addressed"
    point.updated_at = utcnow()
    db.commit()
    return point


@router.delete("/{manuscript_id}/submissions/{submission_id}/points/{point_id}",
               status_code=204)
def delete_point(
    manuscript_id: int,
    submission_id: int,
    point_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    db.delete(_get_point(db, _get_submission(db, manuscript, submission_id), point_id))
    db.commit()
    return Response(status_code=204)


@router.get("/{manuscript_id}/submissions/{submission_id}/response.md",
            response_class=PlainTextResponse)
def response_letter(
    manuscript_id: int,
    submission_id: int,
    round: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The response-to-reviewers letter: each point quoted with its
    response, grouped by reviewer (one round with ``?round=``)."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    submission = _get_submission(db, manuscript, submission_id)
    points = list(db.scalars(
        select(ReviewerPoint)
        .where(ReviewerPoint.submission_id == submission.id)
        .order_by(ReviewerPoint.round, ReviewerPoint.reviewer, ReviewerPoint.position,
                  ReviewerPoint.id)
    ))
    return PlainTextResponse(
        history.response_letter(manuscript, submission, points, round),
        media_type="text/markdown",
    )
