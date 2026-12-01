"""Sign-in sessions: minting bearer tokens, tracking their use, listing and
ending them. A session is an `AuthToken` plus its `SessionInfo` row; API
keys are separate long-lived credentials and are never touched here."""

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import server_settings
from .config import Settings
from .models import AuthToken, SessionInfo
from .security import new_token

# How stale `last_used_at` may get before a request records a fresh value;
# keeps ordinary requests from writing to the database every time.
TOUCH_INTERVAL = timedelta(minutes=1)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def session_ttl_days(db: Session, settings: Settings) -> int:
    """How long a new sign-in lasts: the admin's `session_ttl_days` server
    setting when one is set, else `RESEARCHSHELF_TOKEN_TTL_DAYS`."""
    if "session_ttl_days" in server_settings.DEFAULTS:
        try:
            days = int(str(server_settings.get_setting(db, "session_ttl_days")).strip())
        except (TypeError, ValueError):
            days = 0
        if days > 0:
            return days
    return settings.token_ttl_days


def start_session(
    db: Session, user_id: int, settings: Settings, user_agent: str = ""
) -> tuple[str, datetime]:
    """Mint a bearer token for a fresh sign-in; returns (token, expires_at)."""
    token, token_hash = new_token()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=session_ttl_days(db, settings))
    db.add(AuthToken(token_hash=token_hash, user_id=user_id, expires_at=expires_at))
    db.add(
        SessionInfo(
            token_hash=token_hash,
            user_id=user_id,
            created_at=now,
            last_used_at=now,
            user_agent=(user_agent or "")[:255],
        )
    )
    db.commit()
    return token, expires_at


def touch(db: Session, token: AuthToken, user_agent: str | None = None) -> None:
    """Record that a session was just used (at most once per TOUCH_INTERVAL)."""
    now = datetime.now(timezone.utc)
    info = db.scalar(select(SessionInfo).where(SessionInfo.token_hash == token.token_hash))
    if info is None:
        info = SessionInfo(
            token_hash=token.token_hash, user_id=token.user_id, user_agent=""
        )
        db.add(info)
    elif (as_utc(info.last_used_at) or now - TOUCH_INTERVAL * 2) > now - TOUCH_INTERVAL:
        return
    info.last_used_at = now
    if user_agent and not info.user_agent:
        info.user_agent = user_agent[:255]
    db.commit()


def _ensure_infos(db: Session, user_id: int) -> None:
    known = set(
        db.scalars(select(SessionInfo.token_hash).where(SessionInfo.user_id == user_id))
    )
    for token_hash in db.scalars(
        select(AuthToken.token_hash).where(AuthToken.user_id == user_id)
    ):
        if token_hash not in known:
            db.add(SessionInfo(token_hash=token_hash, user_id=user_id, user_agent=""))


def list_sessions(db: Session, user_id: int) -> list[tuple[AuthToken, SessionInfo]]:
    """The user's live sessions, most recently used first. Expired tokens
    found along the way are removed."""
    now = datetime.now(timezone.utc)
    expired = [
        t.token_hash
        for t in db.scalars(select(AuthToken).where(AuthToken.user_id == user_id))
        if as_utc(t.expires_at) < now
    ]
    if expired:
        _delete_hashes(db, expired)
    _ensure_infos(db, user_id)
    db.commit()
    rows = db.execute(
        select(AuthToken, SessionInfo)
        .join(SessionInfo, SessionInfo.token_hash == AuthToken.token_hash)
        .where(AuthToken.user_id == user_id)
    ).all()
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(
        ((token, info) for token, info in rows),
        key=lambda pair: as_utc(pair[1].last_used_at or pair[1].created_at) or epoch,
        reverse=True,
    )


def _delete_hashes(db: Session, hashes: list[str]) -> None:
    db.execute(delete(SessionInfo).where(SessionInfo.token_hash.in_(hashes)))
    db.execute(delete(AuthToken).where(AuthToken.token_hash.in_(hashes)))


def end_session(db: Session, token_hash: str) -> None:
    _delete_hashes(db, [token_hash])
    db.commit()


def end_sessions(db: Session, user_id: int, keep_hash: str | None = None) -> int:
    """End every session of a user except `keep_hash`; returns how many
    ended. API keys are unaffected."""
    hashes = [
        h
        for h in db.scalars(select(AuthToken.token_hash).where(AuthToken.user_id == user_id))
        if h != keep_hash
    ]
    if hashes:
        _delete_hashes(db, hashes)
    db.commit()
    return len(hashes)


_BROWSERS = [
    ("Edge", r"Edg(?:e|A|iOS)?/"),
    ("Opera", r"OPR/|Opera"),
    ("Firefox", r"Firefox/|FxiOS/"),
    ("Chrome", r"Chrome/|CriOS/|Chromium/"),
    ("Safari", r"Safari/"),
]
_SYSTEMS = [
    ("iOS", r"iPhone|iPad|iPod"),
    ("Android", r"Android"),
    ("Windows", r"Windows"),
    ("macOS", r"Mac OS X|Macintosh"),
    ("ChromeOS", r"CrOS"),
    ("Linux", r"Linux"),
]
_TOOLS = [
    ("ResearchShelf connector", r"researchshelf-connector"),
    ("ResearchShelf MCP", r"researchshelf-mcp"),
    ("Python script", r"python-httpx|python-requests|aiohttp|testclient"),
    ("curl", r"^curl/"),
]


def client_label(user_agent: str) -> str:
    """A coarse, human label for a User-Agent: "Firefox on Linux"."""
    ua = user_agent or ""
    if not ua:
        return "Unknown client"
    for label, pattern in _TOOLS:
        if re.search(pattern, ua, re.IGNORECASE):
            return label
    browser = next((name for name, p in _BROWSERS if re.search(p, ua)), None)
    system = next((name for name, p in _SYSTEMS if re.search(p, ua)), None)
    if browser and system:
        return f"{browser} on {system}"
    return browser or system or "Unknown client"
