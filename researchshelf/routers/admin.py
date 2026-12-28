import json
import platform
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import (
    __version__,
    addons,
    llm,
    ocr,
    openalex,
    retractionwatch,
    server_settings,
    sessions,
    settings_registry,
    shares,
    tts,
    upgrade,
)
from ..config import Settings
from ..deps import (
    current_session_hash,
    get_current_user,
    get_db,
    get_library_with_role,
    get_settings_dep,
    require_admin,
)
from ..latex import (
    detect_engine,
    installable,
    missing_engine_message,
    preference_note,
    sandbox,
)
from ..models import (
    Annotation,
    ApiKey,
    Library,
    LibrarySync,
    LibraryWatch,
    Paper,
    Role,
    Share,
    User,
    UserDeactivation,
)
from ..schemas import (
    AdminShareCreator,
    AdminShareOut,
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    AutomationOut,
    AutomationRun,
    ExternalServiceOut,
    JobOut,
    ServerInfo,
    ServerSettingsModel,
    ServerSettingsOut,
    SetupItem,
    SetupStatus,
    UpgradeStatus,
    UserOut,
    UserPatch,
)
from ..security import hash_password, new_token

router = APIRouter(prefix="/api", tags=["admin"])


@router.get("/server-settings", response_model=ServerSettingsOut)
def get_server_settings(
    db: Session = Depends(get_db), _admin: User = Depends(require_admin)
):
    """Every setting in wire format (see /server-settings/schema), with
    every secret masked."""
    return _masked(server_settings.all_settings(db))


@router.put("/server-settings", response_model=ServerSettingsOut)
def put_server_settings(
    req: ServerSettingsModel,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Partial update: only the keys sent change. Each value is validated
    against the registry (422 names the field). A secret sent back as its
    mask keeps the stored value; an empty string clears it."""
    updates = req.model_dump(exclude_unset=True)
    for key in settings_registry.SECRET_KEYS:
        if settings_registry.is_masked(updates.get(key, "")):
            del updates[key]
    return _masked(server_settings.update_settings(db, updates))


@router.get("/server-settings/schema")
def server_settings_schema(
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """Every server setting's type, default, bounds, section, help and
    dependencies, grouped by section in display order — enough to render
    the Settings forms without hard-coding them."""
    return settings_registry.schema(server_settings.env_values(settings))


def _masked(values: dict[str, str]) -> dict[str, str]:
    return {
        **values,
        **{
            key: settings_registry.mask_secret(values.get(key, ""))
            for key in settings_registry.SECRET_KEYS
        },
    }


@router.get("/server-info", response_model=ServerInfo)
def server_info(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    db_file = settings.data_dir / "researchshelf.db"
    count = lambda model: db.scalar(select(func.count(model.id))) or 0  # noqa: E731
    return ServerInfo(
        version=__version__,
        data_dir=str(settings.data_dir.resolve()),
        database_bytes=db_file.stat().st_size if db_file.exists() else 0,
        users=count(User),
        libraries=count(Library),
        papers=count(Paper),
        annotations=count(Annotation),
        platform=f"Python {platform.python_version()} on {platform.system()}",
        crossref_env_enabled=settings.crossref_enabled,
    )


def _upgrades(request: Request) -> upgrade.Upgrades:
    return request.app.state.upgrades


@router.get("/admin/upgrade", response_model=UpgradeStatus)
def upgrade_status(request: Request, _admin: User = Depends(require_admin)):
    """The running version, what the last look for a newer one found, and
    how an upgrade is going. Asks nobody."""
    return _upgrades(request).status()


@router.post("/admin/upgrade/check", response_model=UpgradeStatus)
def check_for_upgrade(request: Request, _admin: User = Depends(require_admin)):
    """Look for a newer version now."""
    upgrades = _upgrades(request)
    upgrades.check()
    return upgrades.status()


@router.post("/admin/upgrade", response_model=JobOut, status_code=202)
def start_upgrade(request: Request, admin: User = Depends(require_admin)):
    """Upgrade to the newest version and restart. Background job: backs up
    the database, installs the version beside the running one, tries it on a
    copy of the data, waits for other jobs, and restarts the server. Asking
    again while it runs returns the same job."""
    try:
        return _upgrades(request).start(admin.id)
    except upgrade.UpgradeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/admin/restart", status_code=202)
def restart_server(
    request: Request, force: bool = False, _admin: User = Depends(require_admin)
) -> dict:
    """Restart the server. Running jobs would be cut off, so with any it
    takes ``force``."""
    upgrades = _upgrades(request)
    running = upgrades.status()["running_jobs"]
    if running and not force:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{running} job{'s are' if running > 1 else ' is'} running and would be cut off.",
        )
    try:
        upgrades.request_restart()
    except upgrade.UpgradeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return {"boot": upgrade.BOOT}


@router.get("/setup-status", response_model=SetupStatus)
def setup_status(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    """A plain-language readiness checklist for every optional capability,
    so setting the server up doesn't require reading the docs. Each item is
    either ready (green) or carries a one-line action to make it so."""
    s = server_settings.all_settings(db)
    eff = server_settings.effective_settings(db, settings)
    items: list[SetupItem] = []

    items.append(
        SetupItem(
            key="crossref",
            title="Automatic metadata",
            ready=eff.crossref_enabled,
            summary=(
                "On — titles, authors, and venues fill in as you add papers."
                if eff.crossref_enabled
                else "Off — added papers keep only what the PDF carries."
            ),
            action=None
            if eff.crossref_enabled
            else "Turn on Crossref metadata under External services & privacy to "
            "complete metadata automatically.",
        )
    )
    openalex_used = any(
        server_settings.conf_value(s, k) for k in (
            "discovery_openalex_enabled", "alerts_enabled", "integrity_cited_by_enabled"))
    items.append(
        SetupItem(
            key="openalex_key",
            title="OpenAlex key",
            ready=bool(s["openalex_api_key"]) or not openalex_used,
            summary=(
                "Set — discovery, alerts and citation counts have a full daily allowance."
                if s["openalex_api_key"]
                else "Not needed — nothing uses OpenAlex." if not openalex_used
                else "Not set — OpenAlex allows keyless servers only a tenth of the "
                "free daily usage, so discovery and alerts may stop early in the day."
            ),
            action=None
            if s["openalex_api_key"] or not openalex_used
            else "Get a free OpenAlex key and add it under External services & privacy.",
        )
    )
    items.append(_discovery_item(s))
    items.append(_search_item(s))
    items.append(
        SetupItem(
            key="contact_email",
            title="Polite-pool email",
            ready=bool(s["contact_email"]),
            summary=(
                f"Set to {s['contact_email']} — faster OpenAlex/Unpaywall access."
                if s["contact_email"]
                else "Not set — external lookups use the slower shared pool."
            ),
            action=None
            if s["contact_email"]
            else "Add a contact email under External services & privacy so lookups "
            "run in the faster pool.",
        )
    )
    preferred = s["latex_engine"]
    engine = detect_engine(preferred)
    note = preference_note(preferred, engine)
    items.append(
        SetupItem(
            key="latex",
            title="LaTeX writing",
            ready=engine is not None,
            summary=(
                f"Ready — compiling with {engine}, {_confinement(engine)}."
                + (f" {note}" if note else "")
                if engine
                else "No LaTeX engine found — manuscripts won't compile."
            ),
            action=None
            if engine
            else missing_engine_message(),
            link=None if engine else "https://tectonic-typesetting.github.io",
            link_text=None if engine else "Get tectonic ↗",
            install="tectonic" if installable() else None,
            install_note="A 20 MB download from github.com." if installable() else None,
            installing=addons.install_state("tectonic")["installing"],
        )
    )
    ocr_ready, ocr_reason = ocr.readiness(db)
    items.append(
        SetupItem(
            key="ocr",
            title="Scanned PDFs (OCR)",
            ready=ocr_ready,
            summary=(
                "Ready — “Make searchable” turns scanned PDFs into searchable text."
                if ocr_ready
                else "Not available — scanned PDFs stay unsearchable and can't be narrated."
            ),
            action=None if ocr_ready else ocr_reason,
            **_install("ocr", ocr.engine() is None, "pypi.org"),
        )
    )
    provider = s["tts_provider"]
    # Same check the narration endpoint enforces, so the checklist can never
    # promise something the endpoint would refuse (or vice versa).
    tts_ready, tts_reason = tts.readiness(s)
    if not provider:
        tts_summary = "Off — no narration on paper pages."
    elif tts_ready:
        tts_summary = (
            "Ready — Kokoro narrates locally, nothing leaves the server."
            if provider == "kokoro"
            else f"Ready — {tts.LOCAL_MODELS[provider]} narrates locally, nothing "
            "leaves the server."
            if provider in tts.LOCAL_MODELS
            else "Ready — narrating with your own speech server."
            if provider == "server"
            else f"Ready — narrating with {provider}."
        )
    else:
        tts_summary = tts_reason
    tts_action = None if tts_ready else tts_reason
    items.append(
        SetupItem(
            key="tts", title="Listening (narration)", ready=tts_ready,
            summary=tts_summary, action=tts_action,
            **_install("kokoro", tts.kokoro_engine() is None and provider in ("", "kokoro"),
                       "pypi.org and github.com"),
        )
    )
    if addons.gpu() or provider in tts.LOCAL_MODELS:
        voices_ready = addons.installed("chatterbox")
        items.append(
            SetupItem(
                key="voices", title="Natural voices on the GPU", ready=voices_ready,
                summary=(
                    "Installed — pick Chatterbox or Chatterbox Turbo as the narration provider."
                    if voices_ready
                    else "Optional: Chatterbox, a larger voice model that sounds more "
                    "natural than Kokoro and uses this server's GPU."
                ),
                section="listening", setting="tts_provider",
                **_install("chatterbox", not voices_ready,
                           "pypi.org and huggingface.co; installing can take a while"),
            )
        )
    items.append(
        SetupItem(
            key="grobid",
            title="Offline reference extraction",
            ready=bool(s["grobid_url"]),
            summary=(
                f"Configured at {s['grobid_url']}."
                if s["grobid_url"]
                else "Not set — references come from Semantic Scholar only."
            ),
            action=None
            if s["grobid_url"]
            else "Optional: run GROBID and add its URL under Integrations to read "
            "references from PDFs.",
            link=None if s["grobid_url"] else "https://github.com/kermitt2/grobid",
            link_text=None if s["grobid_url"] else "About GROBID ↗",
            **_install("grobid", not s["grobid_url"], "Docker Hub; it runs as a Docker container"),
        )
    )
    pub_keys = sum(bool(s[k]) for k in ("elsevier_api_key", "springer_api_key", "ieee_api_key"))
    items.append(
        SetupItem(
            key="publishers",
            title="Publisher metadata fallbacks",
            ready=pub_keys > 0,
            summary=(
                f"{pub_keys} of 3 publishers configured."
                if pub_keys
                else "None set — 'Fetch paper' relies on Crossref and open access."
            ),
            action=None
            if pub_keys
            else "Optional: add free Elsevier/Springer/IEEE keys under Integrations "
            "for richer metadata.",
        )
    )
    items.append(_drafting_item(s))
    items.append(_sharing_item(db, s))
    key_count = db.scalar(select(func.count(ApiKey.id))) or 0
    items.append(
        SetupItem(
            key="agents",
            title="Agents & browser capture",
            ready=key_count > 0,
            summary=(
                f"{key_count} API key{'s' if key_count != 1 else ''} issued — agents and the Zotero connector can sign in."
                if key_count
                else "No API keys yet — needed to connect Claude/MCP or the browser capture relay."
            ),
            action=None
            if key_count
            else "Create an API key under Account → API keys, then follow "
            "“Connect an agent”.",
        )
    )
    for item in items:
        item.section, item.setting = _FIXED_IN.get(item.key, (None, None))
    return SetupStatus(items=items)


# Where each checklist item is fixed on the Settings page: a page id and the
# setting to jump to (None for the page as a whole).
_FIXED_IN: dict[str, tuple[str, str | None]] = {
    "crossref": ("privacy", "crossref_enabled"),
    "discovery": ("privacy", "discovery_enabled"),
    "search": ("privacy", "external_search_enabled"),
    "contact_email": ("privacy", "contact_email"),
    "openalex_key": ("privacy", "openalex_api_key"),
    "latex": ("latex", "latex_engine"),
    "ocr": ("ocr", "ocr_enabled"),
    "tts": ("listening", "tts_provider"),
    "grobid": ("integrations", "grobid_url"),
    "publishers": ("integrations", "elsevier_api_key"),
    "drafting": ("writing", "llm_provider"),
    "sharing": ("sharing", "shares_enabled"),
    "agents": ("api-keys", None),
}


def _discovery_item(s: dict[str, str]) -> SetupItem:
    on = server_settings.conf_value(s, "discovery_enabled")
    sources = _sources(s)
    ready = on and bool(sources)
    if not on:
        summary = "Off — project inboxes won't surface new papers."
        action = "Turn on Project inbox discovery under External services & privacy."
    elif not sources:
        summary = "On, but arXiv and OpenAlex are both switched off as sources."
        action = "Turn on arXiv or OpenAlex as a source under External services & privacy."
    else:
        summary = f"On — projects watch {sources} for their keywords."
        action = None
    return SetupItem(
        key="discovery", title="Discovery inbox", ready=ready, summary=summary, action=action
    )


def _search_item(s: dict[str, str]) -> SetupItem:
    """Same switches GET /api/search enforces."""
    on = server_settings.conf_value(s, "external_search_enabled")
    sources = _sources(s)
    ready = on and bool(sources)
    if not on:
        summary = "Off — Find papers only searches your own shelf."
        action = (
            "Turn on Find papers under External services & privacy to search "
            "arXiv and OpenAlex."
        )
    elif not sources:
        summary = "On, but arXiv and OpenAlex are both switched off as sources."
        action = "Turn on arXiv or OpenAlex as a source under External services & privacy."
    else:
        summary = f"On — Find papers searches {sources}."
        action = None
    return SetupItem(
        key="search", title="Find papers", ready=ready, summary=summary, action=action
    )


def _sources(s: dict[str, str]) -> str:
    names = [
        name
        for key, name in (
            ("discovery_arxiv_enabled", "arXiv"),
            ("discovery_openalex_enabled", "OpenAlex"),
        )
        if server_settings.conf_value(s, key)
    ]
    return " and ".join(names)


def _sharing_item(db: Session, s: dict[str, str]) -> SetupItem:
    on = server_settings.conf_value(s, "shares_enabled")
    live = db.scalar(select(func.count(Share.id))) or 0
    if not on:
        return SetupItem(
            key="sharing", title="Public share links", ready=False,
            summary=(
                f"Off — new links are refused and {live} existing "
                f"link{'s' if live != 1 else ''} stop answering until it is back on."
            ),
            action="Optional: turn public share links on under Sharing.",
        )
    downloads = server_settings.conf_value(s, "shares_allow_downloads")
    return SetupItem(
        key="sharing", title="Public share links", ready=True,
        summary=(
            f"On — {live} link{'s' if live != 1 else ''} published"
            + ("; owners may offer PDF downloads." if downloads else "; PDF downloads are off.")
        ),
    )


def _drafting_item(s: dict[str, str]) -> SetupItem:
    """Same readiness check the drafting endpoint enforces, plus a plain
    statement of what leaves the server when the endpoint is not local."""
    ready, reason = llm.readiness(s)
    title = "Writing assistant (related-work drafts)"
    if not s["llm_provider"]:
        return SetupItem(
            key="drafting", title=title, ready=False,
            summary="Off — the manuscript editor's drafting assistant is unavailable.",
            action="Optional: run a local model with Ollama and select it under Writing assistant.",
            link="https://ollama.com", link_text="Get Ollama ↗",
        )
    if not ready:
        return SetupItem(key="drafting", title=title, ready=False, summary=reason, action=reason)
    model, host = llm.model_name(s), llm.endpoint_host(s)
    if llm.is_remote(s):
        summary = (
            f"Ready — drafting with {model} at {host}, which is not on this "
            "server or its network: each draft sends the selected papers' "
            f"metadata and abstracts{_reading_shared(s)} to that service."
        )
    else:
        summary = f"Ready — drafting with {model} on {host}; nothing leaves your network."
    return SetupItem(key="drafting", title=title, ready=True, summary=summary)


def _reading_shared(s: dict[str, str]) -> str:
    """What of the writer's own reading a draft's prompt carries."""
    parts = [
        label
        for key, label in (
            ("drafting_include_notes", "notes"),
            ("drafting_include_highlights", "highlights"),
        )
        if server_settings.conf_value(s, key)
    ]
    return f" and the writer's own {' and '.join(parts)}" if parts else ""


@router.get("/admin/external-services", response_model=list[ExternalServiceOut])
def external_services(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    """Every outbound integration: where it goes, what it is for, what it
    sends, the settings that control it, and whether it would make calls
    right now. Built from the settings registry."""
    s = server_settings.all_settings(db)
    eff = server_settings.effective_settings(db, settings)
    typed = {key: server_settings.conf_value(s, key) for key in s}
    typed["crossref_enabled"] = eff.crossref_enabled
    typed["_latex_engine"] = detect_engine(s["latex_engine"])
    out = []
    for service in settings_registry.SERVICES:
        configured = all(typed.get(k) for k in service.requires) and all(
            typed.get(k) == v for k, v in service.match.items()
        )
        enabled = configured and all(typed.get(k) for k in service.switches)
        hosts = list(service.hosts)
        remote = None
        if service.host_from:
            host = settings_registry.url_host(s[service.host_from])
            if service.id == "writing_model":
                host = llm.endpoint_host(s)
            if host:
                hosts = [host]
            remote = bool(host) and not settings_registry.is_private_host(host)
        out.append(
            ExternalServiceOut(
                id=service.id,
                name=service.name,
                hosts=hosts,
                used_for=service.used_for,
                sends=service.sends,
                settings=list(service.settings),
                switches=list(service.switches),
                enabled=enabled,
                configured=configured,
                remote=remote,
                note=_service_note(db, service.id, hosts) if enabled else None,
            )
        )
    return out


def _service_note(db: Session, service_id: str, hosts: list[str]) -> str | None:
    if service_id == "retraction_mirror":
        return retractionwatch.note(db)
    if "api.openalex.org" in hosts:
        return openalex.note()
    return None


def _admin_share(db: Session, share: Share, sharing_on: bool) -> AdminShareOut:
    name = shares.target_name(db, share)
    creator = db.get(User, share.created_by)
    if name is None:
        state = "orphaned"
    elif shares.is_expired(share):
        state = "expired"
    elif not sharing_on:
        state = "disabled"
    else:
        state = "active"
    return AdminShareOut(
        id=share.id,
        scope=share.scope,
        target_id=share.target_id,
        target_name=name,
        label=share.label,
        created_by=AdminShareCreator(id=creator.id, name=creator.name, email=creator.email)
        if creator
        else None,
        created_at=share.created_at,
        expires_at=share.expires_at,
        allow_downloads=share.allow_downloads,
        view_count=share.view_count,
        last_viewed_at=share.last_viewed_at,
        status=state,
    )


@router.get("/admin/shares", response_model=list[AdminShareOut])
def admin_list_shares(db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    """Every public share link on the server, newest first. Tokens are
    stored hashed, so a link itself can't be shown again — only revoked."""
    sharing_on = shares.sharing_enabled(db)
    rows = db.scalars(select(Share).order_by(Share.created_at.desc(), Share.id.desc())).all()
    return [_admin_share(db, share, sharing_on) for share in rows]


@router.delete("/admin/shares/{share_id}", status_code=204)
def admin_revoke_share(
    share_id: int, db: Session = Depends(get_db), _admin: User = Depends(require_admin)
):
    """Revoke any link on the server; it stops resolving at once."""
    share = db.get(Share, share_id)
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found")
    db.delete(share)
    db.commit()


def _automation_run(
    db: Session, row, last_run: datetime | None, enabled: bool, zotero_dir: str | None = None
) -> AutomationRun:
    library = db.get(Library, row.library_id)
    creator = db.get(User, row.created_by)
    report = None
    if row.last_report:
        try:
            report = json.loads(row.last_report)
        except ValueError:
            report = {"error": row.last_report}
    if last_run is not None and last_run.tzinfo is None:
        last_run = last_run.replace(tzinfo=timezone.utc)
    if not enabled:
        next_run = None
    elif last_run is None:
        next_run = datetime.now(timezone.utc)
    else:
        next_run = last_run + timedelta(minutes=row.interval_minutes)
    error = report.get("error") if isinstance(report, dict) else None
    return AutomationRun(
        library_id=row.library_id,
        library_name=library.name if library else "(deleted library)",
        enabled=enabled,
        interval_minutes=row.interval_minutes,
        created_by=creator.name if creator else None,
        last_run_at=last_run,
        next_run_at=next_run,
        last_report=report if isinstance(report, dict) else None,
        last_error=str(error) if error else None,
        zotero_dir=zotero_dir,
    )


@router.get("/admin/automation", response_model=AutomationOut)
def admin_automation(db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    """What runs on its own: every watched folder and Zotero sync across
    all libraries, with its interval, last run and last outcome."""
    watches = db.scalars(select(LibraryWatch).order_by(LibraryWatch.library_id)).all()
    syncs = db.scalars(select(LibrarySync).order_by(LibrarySync.library_id)).all()
    return AutomationOut(
        watch_poll_seconds=server_settings.get_int(db, "watch_poll_seconds"),
        sync_poll_seconds=server_settings.get_int(db, "sync_poll_seconds"),
        watches=[_automation_run(db, w, w.last_scanned_at, w.enabled) for w in watches],
        syncs=[
            _automation_run(db, sy, sy.last_synced_at, True, sy.zotero_dir) for sy in syncs
        ],
    )


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(request: Request, _admin: User = Depends(require_admin)):
    """Recent background jobs across all libraries (admin transparency view)."""
    return request.app.state.jobs.recent()


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    if job.get("user_id"):
        if job["user_id"] != user.id and not user.is_admin:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    else:
        get_library_with_role(db, user, job["library_id"], Role.viewer)
    return job


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    return db.scalars(select(User).order_by(User.name)).all()


@router.patch("/users/{user_id}", response_model=UserOut)
def patch_user(
    user_id: int,
    req: UserPatch,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    current_hash: str | None = Depends(current_session_hash),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if req.is_admin is not None:
        if user.id == admin.id and not req.is_admin:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "You cannot remove your own admin role"
            )
        user.is_admin = req.is_admin
    if req.active is not None and req.active != user.active:
        if user.id == admin.id:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "You cannot deactivate your own account"
            )
        if req.active:
            db.delete(user.deactivation)
        else:
            db.add(UserDeactivation(user_id=user.id, by_id=admin.id))
            sessions.end_sessions(db, user.id)
    if req.password:
        user.password_hash = hash_password(req.password)
        # A reset password must lock out whoever held the old one; the
        # admin's own session survives a reset of their own account.
        keep = current_hash if user.id == admin.id else None
        sessions.end_sessions(db, user.id, keep_hash=keep)
    db.commit()
    db.refresh(user)
    return user


@router.get("/keys", response_model=list[ApiKeyOut])
def list_keys(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.scalars(
        select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.created_at)
    ).all()


@router.post("/keys", response_model=ApiKeyCreated, status_code=201)
def create_key(
    req: ApiKeyCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Mint a long-lived API key for agents/integrations. The plaintext
    token appears only in this response."""
    token, token_hash = new_token()
    key = ApiKey(user_id=user.id, name=req.name.strip(), token_hash=token_hash)
    db.add(key)
    db.commit()
    db.refresh(key)
    return ApiKeyCreated(id=key.id, name=key.name, created_at=key.created_at, token=token)


@router.delete("/keys/{key_id}", status_code=204)
def revoke_key(
    key_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    key = db.get(ApiKey, key_id)
    if key is None or (key.user_id != user.id and not user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Key not found")
    db.delete(key)
    db.commit()


def _install(name: str, wanted: bool, source: str) -> dict:
    """The Setup item's install offer, where the server can install it."""
    if not (wanted and addons.installable(name)):
        return {}
    size = addons.ADDONS[name].size
    if name == "kokoro" and addons.nvidia_gpu():
        size += ", plus about 2 GB of NVIDIA libraries to use the GPU,"
    return {
        "install": name,
        "install_note": f"Downloads {size} from {source}.",
        "installing": addons.install_state(name)["installing"],
    }


def _confinement(engine: str) -> str:
    """How a compile is kept to the manuscript's own files, for the admin."""
    if engine == "tectonic":
        tool = "macOS's sandbox" if sandbox() == "sandbox-exec" else "bubblewrap"
        return f"sandboxed with {tool}"
    return "with TeX Live's file access restricted to the manuscript"
