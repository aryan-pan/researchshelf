"""Manuscript version history, review comments and submission tracking.

Versions follow editing sessions: a save folds into the writer's latest
automatic version while they keep editing, and a pause longer than
``manuscript_version_gap_minutes`` starts a new one. Only the newest row is
ever folded into, so id order is history order. Named versions,
versions made when a submission is sent and the safety copy made before a
restore are never pruned.
"""

import re
from datetime import date, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .models import (
    Manuscript,
    ManuscriptComment,
    ManuscriptSubmission,
    ManuscriptVersion,
    ReviewerPoint,
    SubmissionEvent,
    utcnow,
)
from .server_settings import get_int

AUTO = "auto"
NAMED = "named"

STATUSES = {
    "planned": "Planned",
    "submitted": "Submitted",
    "under_review": "Under review",
    "revision": "Revisions requested",
    "resubmitted": "Resubmitted",
    "accepted": "Accepted",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
    "published": "Published",
}
SENT = ("submitted", "resubmitted")
DECISIONS = ("accepted", "rejected", "revision")
POINT_STATUSES = ("open", "addressed", "declined")


def today() -> str:
    return date.today().isoformat()


# ------------------------------------------------------------------ versions


def latest_version(db: Session, manuscript_id: int) -> ManuscriptVersion | None:
    return db.scalar(
        select(ManuscriptVersion)
        .where(ManuscriptVersion.manuscript_id == manuscript_id)
        .order_by(ManuscriptVersion.id.desc())
        .limit(1)
    )


def before_edit(db: Session, manuscript: Manuscript) -> None:
    """Call before changing the text: a manuscript with no history yet gets
    its current text recorded first (with no author, so later edits never
    fold into it), so the first edit can be undone."""
    if latest_version(db, manuscript.id) is None and manuscript.content.strip():
        stamp = manuscript.updated_at or utcnow()
        db.add(ManuscriptVersion(
            manuscript_id=manuscript.id, author_id=None, kind=AUTO,
            content=manuscript.content, created_at=stamp, updated_at=stamp,
        ))
        db.flush()


def record(db: Session, manuscript: Manuscript, author_id: int) -> None:
    """Record the manuscript's current text after a save."""
    latest = latest_version(db, manuscript.id)
    now = utcnow()
    if latest is not None and latest.content == manuscript.content:
        return
    gap = timedelta(minutes=get_int(db, "manuscript_version_gap_minutes"))
    if (
        latest is not None
        and latest.kind == AUTO
        and latest.author_id == author_id
        and not latest.label
        and now.replace(tzinfo=None) - latest.updated_at.replace(tzinfo=None) < gap
        and not _pinned(db, latest.id)
    ):
        latest.content = manuscript.content
        latest.updated_at = now
        return
    db.add(ManuscriptVersion(
        manuscript_id=manuscript.id, author_id=author_id, kind=AUTO,
        content=manuscript.content, created_at=now, updated_at=now,
    ))
    db.flush()
    prune(db, manuscript.id)


def snapshot(
    db: Session, manuscript: Manuscript, author_id: int, label: str
) -> ManuscriptVersion:
    """A named version of the current text."""
    now = utcnow()
    version = ManuscriptVersion(
        manuscript_id=manuscript.id, author_id=author_id, kind=NAMED,
        label=label[:200], content=manuscript.content, created_at=now, updated_at=now,
    )
    db.add(version)
    db.flush()
    return version


def _pinned(db: Session, version_id: int) -> bool:
    return db.scalar(
        select(func.count())
        .select_from(ManuscriptSubmission)
        .where(ManuscriptSubmission.version_id == version_id)
    ) > 0


def prune(db: Session, manuscript_id: int) -> None:
    keep = get_int(db, "manuscript_versions_kept")
    autos = list(db.scalars(
        select(ManuscriptVersion)
        .where(ManuscriptVersion.manuscript_id == manuscript_id, ManuscriptVersion.kind == AUTO)
        .order_by(ManuscriptVersion.id.desc())
    ))
    for version in autos[keep:]:
        if not _pinned(db, version.id):
            db.delete(version)


def restore(
    db: Session, manuscript: Manuscript, version: ManuscriptVersion, user_id: int
) -> None:
    when = version.updated_at.strftime("%Y-%m-%d %H:%M")
    if manuscript.content != version.content:
        snapshot(db, manuscript, user_id, f"Before restoring the version of {when} UTC")
    manuscript.content = version.content
    manuscript.updated_at = utcnow()
    now = utcnow()
    db.add(ManuscriptVersion(
        manuscript_id=manuscript.id, author_id=user_id, kind=AUTO,
        label=f"Restored from {when} UTC", content=version.content,
        created_at=now, updated_at=now,
    ))


# ------------------------------------------------------------------ submissions


def set_status(
    db: Session, manuscript: Manuscript, submission: ManuscriptSubmission, status: str,
    user_id: int, note: str = "", on: str = "",
) -> None:
    """Move a submission to ``status``, logging it and, when the text is
    being sent, keeping a named version of what was sent."""
    on = on or today()
    submission.status = status
    submission.updated_at = utcnow()
    if status in SENT:
        if status == "submitted" and not submission.submitted_on:
            submission.submitted_on = on
        verb = "Submitted" if status == "submitted" else "Resubmitted"
        version = snapshot(db, manuscript, user_id, f"{verb} to {submission.venue}")
        submission.version_id = version.id
    if status in DECISIONS:
        submission.decision_on = on
    db.add(SubmissionEvent(
        submission_id=submission.id, status=status, on=on, note=note[:2000], user_id=user_id
    ))


ITEM = re.compile(r"^\s*(?:\(?\d{1,3}[.)]|[-*•]|Comment\s+\d+[.:]?)\s+", re.I)


def split_points(text: str) -> list[str]:
    """Reviewer comments pasted as one block → separate points: numbered or
    bulleted items when the text has them, otherwise paragraphs."""
    lines = text.replace("\r\n", "\n").split("\n")
    if sum(1 for line in lines if ITEM.match(line)) >= 2:
        points: list[str] = []
        for line in lines:
            if ITEM.match(line):
                points.append(ITEM.sub("", line, count=1))
            elif points:
                points[-1] += "\n" + line
        return [p.strip() for p in points if p.strip()]
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def response_letter(
    manuscript: Manuscript, submission: ManuscriptSubmission, points: list[ReviewerPoint],
    round_: int | None,
) -> str:
    shown = [p for p in points if round_ is None or p.round == round_]
    head = f"# Response to reviewers\n\n**Manuscript:** {manuscript.name}  \n"
    head += f"**Venue:** {submission.venue}"
    if submission.reference:
        head += f" ({submission.reference})"
    if round_ is not None:
        head += f"  \n**Round:** {round_}"
    out = [head, "We thank the reviewers for their careful reading and helpful comments. "
           "Our responses follow each point below."]
    reviewers: list[str] = []
    for p in shown:
        if p.reviewer not in reviewers:
            reviewers.append(p.reviewer)
    for reviewer in reviewers:
        out.append(f"## {reviewer}")
        mine = [p for p in shown if p.reviewer == reviewer]
        for n, p in enumerate(mine, start=1):
            quoted = "\n".join(f"> {line}" for line in p.comment.splitlines())
            response = p.response.strip() or "_Response pending._"
            out.append(f"**Comment {n}.**\n\n{quoted}\n\n**Response.** {response}")
    return "\n\n".join(out) + "\n"


# ------------------------------------------------------------------ lifecycle


def delete_manuscript_history(db: Session, manuscript_id: int) -> None:
    submission_ids = select(ManuscriptSubmission.id).where(
        ManuscriptSubmission.manuscript_id == manuscript_id
    )
    db.execute(delete(ReviewerPoint).where(ReviewerPoint.submission_id.in_(submission_ids)))
    db.execute(delete(SubmissionEvent).where(SubmissionEvent.submission_id.in_(submission_ids)))
    db.execute(delete(ManuscriptSubmission).where(
        ManuscriptSubmission.manuscript_id == manuscript_id
    ))
    db.execute(delete(ManuscriptComment).where(
        ManuscriptComment.manuscript_id == manuscript_id,
        ManuscriptComment.parent_id.is_not(None),
    ))
    db.execute(delete(ManuscriptComment).where(ManuscriptComment.manuscript_id == manuscript_id))
    db.execute(delete(ManuscriptVersion).where(ManuscriptVersion.manuscript_id == manuscript_id))


def word_count(text: str) -> int:
    return len(re.findall(r"\w+", text))

