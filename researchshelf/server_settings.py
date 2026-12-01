"""Admin-editable server settings stored in the database. An empty value
means "use the environment/config default"."""

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import ServerSetting

DEFAULTS = {
    "server_name": "",  # empty → "ResearchShelf"
    "registration_open": "0",  # "1" → anyone can self-register (as non-admin)
    "crossref_enabled": "",  # ""/unset → follow env; "0"/"1" override
    "discovery_enabled": "1",  # arXiv/OpenAlex project-inbox discovery
    "research_integrity_enabled": "1",  # retraction watch, preprint→published, cited-by counts
    "contact_email": "",  # sent to Unpaywall/OpenAlex polite pools
    "grobid_url": "",  # e.g. http://localhost:8070 — offline reference extraction
    "elsevier_api_key": "",  # publisher metadata fallbacks for the resolver
    "springer_api_key": "",
    "ieee_api_key": "",
    "tts_provider": "",  # ""=off, "kokoro" (local), "openai", "elevenlabs"
    "tts_voice": "",  # provider-specific voice id; empty → provider default
    "openai_api_key": "",
    "elevenlabs_api_key": "",
    "llm_provider": "",  # ""=off, "ollama" (local), "openai_compatible"
    "llm_base_url": "",  # empty → http://localhost:11434 for ollama
    "llm_model": "",  # e.g. llama3.1:8b
    "llm_api_key": "",  # optional, openai_compatible only; masked when read back
    "llm_max_tokens": "1200",  # cap on the length of one draft
}


def all_settings(db: Session) -> dict[str, str]:
    stored = {s.key: s.value for s in db.scalars(select(ServerSetting))}
    return {key: stored.get(key, default) for key, default in DEFAULTS.items()}


def get_setting(db: Session, key: str) -> str:
    row = db.get(ServerSetting, key)
    return row.value if row is not None else DEFAULTS[key]


def update_settings(db: Session, updates: dict[str, str]) -> dict[str, str]:
    for key, value in updates.items():
        if key not in DEFAULTS:
            continue
        row = db.get(ServerSetting, key)
        if row is None:
            db.add(ServerSetting(key=key, value=value))
        else:
            row.value = value
    db.commit()
    return all_settings(db)


def effective_settings(db: Session, settings: Settings) -> Settings:
    """Config with the admin's Crossref override applied."""
    override = get_setting(db, "crossref_enabled")
    if override in ("0", "1"):
        return replace(settings, crossref_enabled=override == "1")
    return settings


def registration_open(db: Session) -> bool:
    return get_setting(db, "registration_open") == "1"


def discovery_enabled(db: Session) -> bool:
    return get_setting(db, "discovery_enabled") != "0"


def server_name(db: Session) -> str:
    return get_setting(db, "server_name") or "ResearchShelf"
