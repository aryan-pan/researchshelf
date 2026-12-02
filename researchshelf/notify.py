"""Notifications: the in-app inbox and delivery to members' channels.

Events call :func:`notify` inside their own transaction (it adds rows and
never commits). A scheduler thread delivers what is new to each enabled
channel — email through the admin's SMTP server, an ntfy topic, or a JSON
webhook — instantly or as a daily/weekly digest. Delivery fails soft: an
error is recorded on the channel and retried on the next period.
"""

import json
import logging
import smtplib
import ssl
import threading
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import webpush
from .models import (
    LibraryMember,
    Notification,
    NotificationChannel,
    Project,
    ProjectMember,
    User,
    UserPref,
)
from .server_settings import get_bool, get_float, get_int, get_str, reader, server_name
from .settings_registry import default_value

logger = logging.getLogger(__name__)

KINDS: dict[str, str] = {
    "inbox": "New papers in a project inbox",
    "reply": "Comments on your highlights and threads",
    "membership": "Being added to a library or project",
    "integrity": "Retractions and published versions in your libraries",
    "notebook": "New notebook entries in your projects",
    "manuscript": "Review comments on manuscripts you write or comment on",
    "alerts": "New papers from authors you follow, new citations and recommendations",
    "team": "Tasks for you, milestones to sign off and reading-group sessions",
}
CHANNEL_KINDS = ("email", "ntfy", "webhook")
CADENCES = {"instant": None, "daily": timedelta(days=1), "weekly": timedelta(days=7)}
POLL_SECONDS = default_value("notify_poll_seconds")
MAX_ITEMS_PER_MESSAGE = 20


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def muted_kinds(db: Session, user_id: int) -> set[str]:
    row = db.get(UserPref, user_id)
    if row is None:
        return set()
    try:
        return set(json.loads(row.prefs_json).get("muted_notifications") or [])
    except (ValueError, AttributeError, TypeError):
        return set()


def notify(
    db: Session,
    user_ids,
    kind: str,
    title: str,
    body: str = "",
    link: str = "",
    key: str | None = None,
    actor_id: int | None = None,
) -> int:
    """Add a notification for each user (except the actor, and anyone who
    muted ``kind``). With ``key``, an unread notification carrying the same
    key is bumped instead: its text replaced, its count raised, and its
    time moved to now so channels deliver the update. Returns how many
    users were notified. Does not commit."""
    assert kind in KINDS, kind
    sent = 0
    now = datetime.now(timezone.utc)
    for user_id in sorted(set(user_ids)):
        if user_id is None or user_id == actor_id:
            continue
        if kind in muted_kinds(db, user_id):
            continue
        existing = None
        if key:
            existing = db.scalar(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.key == key,
                    Notification.read_at.is_(None),
                )
            )
        if existing is not None:
            existing.title = title[:300]
            existing.body = body
            existing.link = link[:500]
            existing.count += 1
            existing.created_at = now
        else:
            db.add(
                Notification(
                    user_id=user_id, kind=kind, title=title[:300], body=body,
                    link=link[:500], key=key, created_at=now,
                )
            )
        sent += 1
    return sent


def library_member_ids(db: Session, library_id: int) -> list[int]:
    return list(
        db.scalars(select(LibraryMember.user_id).where(LibraryMember.library_id == library_id))
    )


def project_member_ids(db: Session, project: Project) -> list[int]:
    ids = set(
        db.scalars(select(ProjectMember.user_id).where(ProjectMember.project_id == project.id))
    )
    ids.add(project.created_by)
    return sorted(ids)


# ---------------------------------------------------------------- delivery


def email_configured(db: Session) -> bool:
    return bool(get_str(db, "smtp_host").strip())


def push_allowed(db: Session, user: User) -> bool:
    if not get_bool(db, "notify_push_enabled"):
        return False
    return user.is_admin or get_bool(db, "notify_push_members")


def browser_allowed(db: Session) -> bool:
    return get_bool(db, "notify_browser_enabled")


def push_subject(db: Session) -> str:
    contact = get_str(db, "push_contact").strip()
    if contact.startswith(("mailto:", "https://")):
        return contact
    base = get_str(db, "public_url").strip().rstrip("/")
    if base.startswith("https://"):
        return base
    return "mailto:researchshelf@example.invalid"


def browser_keys(channel: NotificationChannel) -> dict:
    try:
        keys = json.loads(channel.secret or "{}")
    except ValueError:
        return {}
    return keys if isinstance(keys, dict) else {}


def _absolute(db: Session, link: str) -> str:
    base = get_str(db, "public_url").strip().rstrip("/")
    if not base or not link:
        return ""
    return base + link


def render_message(db: Session, items: list[Notification]) -> tuple[str, str, str]:
    """(subject, plain-text body, primary link) for one delivery."""
    name = server_name(db)
    shown = items[:MAX_ITEMS_PER_MESSAGE]
    if len(items) == 1:
        subject = f"{name}: {items[0].title}"
    else:
        subject = f"{name}: {len(items)} updates"
    lines: list[str] = []
    for item in shown:
        lines.append(f"• {item.title}")
        if item.body:
            lines.append(f"  {item.body}")
        url = _absolute(db, item.link)
        if url:
            lines.append(f"  {url}")
    if len(items) > len(shown):
        lines.append(f"…and {len(items) - len(shown)} more in ResearchShelf.")
    primary = _absolute(db, items[0].link) if len(items) == 1 else _absolute(db, "/")
    return subject, "\n".join(lines), primary


def _send_email(db: Session, to: str, subject: str, text: str) -> None:
    host = get_str(db, "smtp_host").strip()
    port = get_int(db, "smtp_port")
    security = get_str(db, "smtp_security")
    username = get_str(db, "smtp_username")
    password = get_str(db, "smtp_password")
    sender = get_str(db, "smtp_from") or username
    if not sender:
        raise RuntimeError("Set a From address or mail username in Settings › Notification delivery")
    timeout = get_float(db, "external_timeout")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = to
    message.set_content(text + "\n\nChange what you receive in Settings › Notifications.\n")
    context = ssl.create_default_context()
    if security == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
    with server:
        if security == "starttls":
            server.starttls(context=context)
        if username:
            server.login(username, password)
        server.send_message(message)


def _post_ntfy(url: str, token: str, subject: str, text: str, click: str, timeout: float) -> None:
    """Publish as JSON to the server root (ntfy's UTF-8-safe form): the
    topic is the URL's last path segment."""
    base, _, topic = url.rstrip("/").rpartition("/")
    payload = {"topic": topic, "title": subject, "message": text, "tags": ["books"]}
    if click:
        payload["click"] = click
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    httpx.post(base or url, json=payload, headers=headers, timeout=timeout).raise_for_status()


def _post_webhook(url: str, payload: dict, timeout: float) -> None:
    httpx.post(url, json=payload, timeout=timeout).raise_for_status()


def send_to_channel(db: Session, channel: NotificationChannel, items: list[Notification]) -> None:
    """Deliver ``items`` to one channel; raises on failure."""
    user = db.get(User, channel.user_id)
    if user is None:
        raise RuntimeError("Account not found")
    subject, text, click = render_message(db, items)
    timeout = get_float(db, "external_timeout")
    if channel.kind == "email":
        if not email_configured(db):
            raise RuntimeError("The server has no mail server set up")
        _send_email(db, user.email, subject, text)
    elif channel.kind == "ntfy":
        if not push_allowed(db, user):
            raise RuntimeError("Push channels are turned off on this server")
        _post_ntfy(channel.target, channel.secret, subject, text, click, timeout)
    elif channel.kind == "webhook":
        if not push_allowed(db, user):
            raise RuntimeError("Push channels are turned off on this server")
        payload = {
            "text": f"*{subject}*\n{text}",
            "content": f"**{subject}**\n{text}"[:2000],
            "title": subject,
            "url": click,
            "items": [
                {
                    "kind": n.kind,
                    "title": n.title,
                    "body": n.body,
                    "url": _absolute(db, n.link),
                    "created_at": _aware(n.created_at).isoformat(),
                }
                for n in items
            ],
        }
        _post_webhook(channel.target, payload, timeout)
    elif channel.kind == "browser":
        if not browser_allowed(db):
            raise RuntimeError("Browser notifications are turned off on this server")
        keys = browser_keys(channel)
        title = items[0].title if len(items) == 1 else subject
        body = items[0].body if len(items) == 1 else "\n".join(f"• {n.title}" for n in items[:5])
        link = items[0].link if len(items) == 1 else "/"
        try:
            webpush.send(
                db, channel.target, keys.get("p256dh", ""), keys.get("auth", ""),
                webpush.message(title, body, link), push_subject(db), timeout,
            )
        except webpush.SubscriptionGone:
            channel.enabled = False
            raise RuntimeError(
                "This browser stopped accepting notifications; turn them on again there"
            ) from None
    else:
        raise RuntimeError(f"Unknown channel kind {channel.kind}")


def pending_for(db: Session, channel: NotificationChannel) -> list[Notification]:
    since = _aware(channel.last_sent_at) or _aware(channel.created_at)
    muted = muted_kinds(db, channel.user_id)
    rows = db.scalars(
        select(Notification)
        .where(
            Notification.user_id == channel.user_id,
            Notification.read_at.is_(None),
            Notification.created_at > since.replace(tzinfo=None),
        )
        .order_by(Notification.created_at.desc())
    ).all()
    return [n for n in rows if n.kind not in muted]


def deliver_channel(db: Session, channel: NotificationChannel, now: datetime) -> bool:
    """Send what is new to one channel if its cadence is due. Returns
    whether a message went out."""
    period = CADENCES.get(channel.cadence)
    last = _aware(channel.last_sent_at)
    if period is not None and last is not None and now - last < period:
        return False
    items = pending_for(db, channel)
    if not items:
        return False
    try:
        send_to_channel(db, channel, items)
        channel.last_error = ""
    except Exception as exc:
        logger.warning("notification delivery failed (channel %s): %s", channel.id, exc)
        channel.last_error = str(exc)[:500] or exc.__class__.__name__
    # A failure still advances the clock, so a broken channel is retried
    # once per period rather than hammered every tick.
    channel.last_sent_at = now
    db.commit()
    return not channel.last_error


def prune(db: Session, now: datetime) -> int:
    cutoff = now - timedelta(days=get_int(db, "notify_retention_days"))
    result = db.execute(
        delete(Notification).where(Notification.created_at < cutoff.replace(tzinfo=None))
    )
    db.commit()
    return result.rowcount or 0


def run_deliveries(sessionmaker) -> int:
    """One scheduler tick: deliver to every enabled channel that is due and
    prune old notifications. Returns how many messages went out."""
    sent = 0
    db = sessionmaker()
    try:
        now = datetime.now(timezone.utc)
        for channel in db.scalars(
            select(NotificationChannel).where(NotificationChannel.enabled.is_(True))
        ).all():
            try:
                sent += deliver_channel(db, channel, now)
            except Exception:
                logger.exception("delivering to channel %s failed", channel.id)
                db.rollback()
        prune(db, now)
    finally:
        db.close()
    return sent


def poll_seconds(sessionmaker) -> int:
    try:
        return reader(sessionmaker, "notify_poll_seconds")()
    except Exception:
        logger.exception("reading notify_poll_seconds failed")
        return POLL_SECONDS


def start_scheduler(sessionmaker) -> threading.Thread:
    def loop() -> None:
        while True:
            event.wait(poll_seconds(sessionmaker))
            try:
                run_deliveries(sessionmaker)
            except Exception:
                logger.exception("notification scheduler tick failed")

    event = threading.Event()
    thread = threading.Thread(target=loop, daemon=True, name="notifications")
    thread.start()
    return thread
