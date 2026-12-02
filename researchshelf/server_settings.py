"""Admin-editable server settings stored in the database.

Each value is a string row keyed by name; `settings_registry` declares every
key, its type, default and bounds. Read raw strings with `all_settings` /
`get_setting`, or typed values with `get_bool` / `get_int` / `get_float` /
`get_str` (and `conf_value` for a dict already loaded with
`all_settings`). Typed reads clamp to the declared bounds and fall back to
the default when a stored value is unreadable.
"""

from dataclasses import replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import ServerSetting
from .settings_registry import DEFAULTS, REGISTRY, parse

__all__ = ["DEFAULTS"]


def _stored(db: Session) -> dict[str, str]:
    return {s.key: s.value for s in db.scalars(select(ServerSetting))}


def _resolve(stored: dict[str, str], key: str) -> str:
    if key in stored:
        return stored[key]
    inherits = REGISTRY[key].inherits
    if inherits and inherits in stored:
        return stored[inherits]
    return DEFAULTS[key]


def all_settings(db: Session) -> dict[str, str]:
    stored = _stored(db)
    return {key: _resolve(stored, key) for key in DEFAULTS}


def get_setting(db: Session, key: str) -> str:
    row = db.get(ServerSetting, key)
    if row is not None:
        return row.value
    inherits = REGISTRY[key].inherits
    if inherits:
        parent = db.get(ServerSetting, inherits)
        if parent is not None:
            return parent.value
    return DEFAULTS[key]


def conf_value(conf: dict[str, str], key: str) -> Any:
    """Typed value of a setting from a dict loaded with `all_settings`."""
    return parse(REGISTRY[key], conf.get(key, DEFAULTS[key]))


def value(db: Session, key: str) -> Any:
    return parse(REGISTRY[key], get_setting(db, key))


def get_bool(db: Session, key: str) -> bool:
    return bool(value(db, key))


def get_int(db: Session, key: str) -> int:
    return int(value(db, key))


def get_float(db: Session, key: str) -> float:
    return float(value(db, key))


def get_str(db: Session, key: str) -> str:
    return value(db, key) or ""


def update_settings(db: Session, updates: dict[str, str]) -> dict[str, str]:
    for key, new_value in updates.items():
        if key not in DEFAULTS:
            continue
        row = db.get(ServerSetting, key)
        if row is None:
            db.add(ServerSetting(key=key, value=new_value))
        else:
            row.value = new_value
    db.commit()
    return all_settings(db)


def effective_settings(db: Session, settings: Settings) -> Settings:
    """Config with the admin's overrides of environment-backed settings
    applied (Crossref on/off and its timeout). Empty values follow the
    environment."""
    overrides = {}
    for key in ("crossref_enabled", "crossref_timeout"):
        typed = value(db, key)
        if typed is not None:
            overrides[REGISTRY[key].env_attr] = typed
    return replace(settings, **overrides) if overrides else settings


def env_values(settings: Settings) -> dict[str, Any]:
    """The environment's value for every env-backed setting."""
    return {
        s.env_attr: getattr(settings, s.env_attr)
        for s in REGISTRY.values()
        if s.env_attr
    }


def registration_open(db: Session) -> bool:
    return get_bool(db, "registration_open")


def discovery_enabled(db: Session) -> bool:
    return get_bool(db, "discovery_enabled")


def server_name(db: Session) -> str:
    return get_str(db, "server_name") or "ResearchShelf"


def reader(sessionmaker, key: str):
    """A zero-argument function returning a setting's current typed value
    from a fresh session — for long-lived threads that must pick up an
    admin's change without a restart."""

    def read() -> Any:
        db = sessionmaker()
        try:
            return value(db, key)
        finally:
            db.close()

    return read


_bound = {"sessionmaker": None}


def bind(sessionmaker) -> None:
    """Remember the app's sessionmaker for `live`, so shared API clients
    (OpenAlex, Semantic Scholar) can read their key at call time without
    every caller passing it through."""
    _bound["sessionmaker"] = sessionmaker


def live(key: str) -> Any:
    """A setting's current typed value from a fresh session (the default
    when no app is bound, as in a standalone CLI)."""
    maker = _bound["sessionmaker"]
    if maker is None:
        return parse(REGISTRY[key], DEFAULTS[key])
    db = maker()
    try:
        return value(db, key)
    except Exception:
        return parse(REGISTRY[key], DEFAULTS[key])
    finally:
        db.close()


def oversized_upload(db: Session, uploads) -> str | None:
    """A plain-language refusal if any upload exceeds the admin's size
    limit (``upload_max_mb``, 0 = none), else None. Checked before anything
    is written, so a refused batch leaves nothing behind."""
    limit_mb = get_int(db, "upload_max_mb")
    if not limit_mb:
        return None
    for upload in uploads:
        size = upload.size
        if size is None:
            size = len(upload.file.read())
            upload.file.seek(0)
        if size > limit_mb * 1024 * 1024:
            name = upload.filename or "A file"
            return f"{name} is larger than this server's {limit_mb} MB upload limit."
    return None
