"""Research admin around the work: grant applications tracked in a
project, a member's private calendar feed of everything with a date
(milestones, reading-group sessions, their own tasks, grant deadlines), and
a publication list built from the papers filed from their ORCID record."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import bibtex, citestyles
from .deps import accessible_project_ids
from .models import (
    Grant,
    Paper,
    PaperTag,
    Project,
    ProjectMilestone,
    ProjectTask,
    ReadingSession,
    Tag,
    User,
    UserOrcid,
)

GRANT_STATUSES = ("idea", "drafting", "submitted", "awarded", "declined", "withdrawn")
OPEN_STATUSES = ("idea", "drafting", "submitted")
STATUS_LABELS = {
    "idea": "Idea", "drafting": "Drafting", "submitted": "Submitted",
    "awarded": "Awarded", "declined": "Declined", "withdrawn": "Withdrawn",
}


# ------------------------------------------------------------------ grants


def grant_out(grant: Grant, names) -> dict:
    return {
        "id": grant.id, "project_id": grant.project_id, "title": grant.title,
        "funder": grant.funder, "programme": grant.programme, "amount": grant.amount,
        "currency": grant.currency, "status": grant.status, "deadline": grant.deadline,
        "decision_date": grant.decision_date, "lead_id": grant.lead_id,
        "lead_name": names.get(grant.lead_id), "link": grant.link, "notes": grant.notes,
        "updated_at": grant.updated_at,
    }


def summary(grants: list[Grant]) -> dict:
    """Totals by currency: requested (open applications) and awarded."""
    out: dict[str, dict[str, float]] = {}
    for g in grants:
        if g.amount is None:
            continue
        bucket = out.setdefault(g.currency, {"pending": 0.0, "awarded": 0.0})
        if g.status == "awarded":
            bucket["awarded"] += g.amount
        elif g.status == "submitted":
            bucket["pending"] += g.amount
    return out


def counts(db: Session, project_id: int) -> dict[str, int]:
    return {"grants": db.scalar(select(func.count()).select_from(Grant).where(
        Grant.project_id == project_id)) or 0}


def remove_project(db: Session, project_id: int) -> None:
    db.execute(delete(Grant).where(Grant.project_id == project_id))


# ------------------------------------------------------------------ calendar


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """RFC 5545 lines are at most 75 octets; longer ones continue on lines
    starting with a space."""
    data = line.encode()
    if len(data) <= 75:
        return line
    parts, start = [], 0
    while start < len(data):
        end = min(start + (75 if not parts else 74), len(data))
        while end < len(data) and (data[end] & 0xC0) == 0x80:
            end -= 1
        parts.append(data[start:end].decode())
        start = end
    return "\r\n ".join(parts)


def _day(value: str) -> str | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y%m%d")
    except ValueError:
        return None


def events(db: Session, user: User, base_url: str) -> list[dict]:
    """Everything with a date in the member's projects: milestones,
    reading-group sessions, grant deadlines, and tasks assigned to them."""
    project_ids = list(db.scalars(accessible_project_ids(db, user)))
    names = dict(db.execute(select(Project.id, Project.name).where(
        Project.id.in_(project_ids))).all()) if project_ids else {}
    out: list[dict] = []

    def link(pid: int, tab: str) -> str:
        return f"{base_url}/projects/{pid}?tab={tab}"

    if not project_ids:
        return out
    for m in db.scalars(select(ProjectMilestone).where(
            ProjectMilestone.project_id.in_(project_ids), ProjectMilestone.due != "")):
        out.append({"uid": f"milestone-{m.id}", "day": m.due, "updated": None,
                    "summary": f"◆ {m.title} ({names.get(m.project_id, '')})",
                    "description": m.notes, "url": link(m.project_id, "milestones")})
    for s in db.scalars(select(ReadingSession).where(
            ReadingSession.project_id.in_(project_ids))):
        out.append({"uid": f"session-{s.id}", "start": s.starts_at, "minutes": 60,
                    "summary": f"Reading group: {s.title or 'session'}",
                    "description": s.agenda, "location": s.place,
                    "url": link(s.project_id, "sessions")})
    for g in db.scalars(select(Grant).where(
            Grant.project_id.in_(project_ids), Grant.deadline != "",
            Grant.status.in_(OPEN_STATUSES))):
        funder = f" — {g.funder}" if g.funder else ""
        out.append({"uid": f"grant-{g.id}", "day": g.deadline,
                    "summary": f"Grant deadline: {g.title}{funder}",
                    "description": g.notes, "url": link(g.project_id, "grants")})
    for t in db.scalars(select(ProjectTask).where(
            ProjectTask.project_id.in_(project_ids), ProjectTask.assignee_id == user.id,
            ProjectTask.due != "", ProjectTask.status != "done")):
        out.append({"uid": f"task-{t.id}", "day": t.due,
                    "summary": f"☐ {t.title} ({names.get(t.project_id, '')})",
                    "description": t.notes, "url": link(t.project_id, "tasks")})
    return out


def ics(items: list[dict], host: str, name: str = "ResearchShelf") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ResearchShelf//Calendar//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", f"X-WR-CALNAME:{_escape(name)}",
             "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H"]
    for item in items:
        event = ["BEGIN:VEVENT", f"UID:{item['uid']}@{host}", f"DTSTAMP:{stamp}"]
        if "day" in item:
            day = _day(item["day"])
            if day is None:
                continue
            end = (datetime.strptime(day, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
            event += [f"DTSTART;VALUE=DATE:{day}", f"DTEND;VALUE=DATE:{end}"]
        else:
            start = item["start"].replace(tzinfo=None)
            finish = start + timedelta(minutes=item.get("minutes", 60))
            event += [f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}",
                      f"DTEND:{finish.strftime('%Y%m%dT%H%M%SZ')}"]
        event.append(f"SUMMARY:{_escape(item['summary'])}")
        if item.get("description"):
            event.append(f"DESCRIPTION:{_escape(item['description'])}")
        if item.get("location"):
            event.append(f"LOCATION:{_escape(item['location'])}")
        if item.get("url"):
            event.append(f"URL:{item['url']}")
        event.append("END:VEVENT")
        lines += event
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


# ------------------------------------------------------------------ CV


def publications(db: Session, link: UserOrcid | None) -> list[Paper]:
    """The papers filed from the member's ORCID record (tagged in their
    publications library), newest first."""
    if link is None or link.library_id is None:
        return []
    tagged = select(PaperTag.paper_id).join(Tag, Tag.id == PaperTag.tag_id).where(
        Tag.name == "my-publications")
    papers = db.scalars(select(Paper).where(
        Paper.library_id == link.library_id, Paper.id.in_(tagged))).all()
    return sorted(papers, key=lambda p: (-(p.year or 0), (p.title or "").lower()))


def cv_markdown(papers: list[Paper], style_key: str, name: str) -> str:
    style = citestyles.get(style_key)
    heading = f"# Publications — {name}" if name else "# Publications"
    lines = [heading, ""]
    year = object()
    for n, paper in enumerate(papers, start=1):
        if paper.year != year:
            year = paper.year
            lines += ["", f"## {year or 'Undated'}", ""]
        lines.append(f"- {style.entry(paper, n)}")
    return "\n".join(lines).strip() + "\n"


def cv_bibtex(db: Session, papers: list[Paper]) -> str:
    return bibtex.scoped_bibtex(db, [p.id for p in papers])
