import platform

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import __version__, llm, ocr, server_settings, sessions, tts
from ..config import Settings
from ..deps import (
    current_session_hash,
    get_current_user,
    get_db,
    get_library_with_role,
    get_settings_dep,
    require_admin,
)
from ..latex import detect_engine, missing_engine_message
from ..models import Annotation, ApiKey, Library, Paper, Role, User
from ..schemas import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    JobOut,
    ServerInfo,
    ServerSettingsModel,
    SetupItem,
    SetupStatus,
    UserOut,
    UserPatch,
)
from ..security import hash_password, new_token

router = APIRouter(prefix="/api", tags=["admin"])


@router.get("/server-settings", response_model=ServerSettingsModel)
def get_server_settings(
    db: Session = Depends(get_db), _admin: User = Depends(require_admin)
):
    return _masked(server_settings.all_settings(db))


@router.put("/server-settings", response_model=ServerSettingsModel)
def put_server_settings(
    req: ServerSettingsModel,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    updates = req.model_dump(exclude_unset=True)
    # The browser only ever sees the masked writing-assistant key; sending
    # the mask back means "unchanged".
    if llm.is_masked(updates.get("llm_api_key", "")):
        del updates["llm_api_key"]
    return _masked(server_settings.update_settings(db, updates))


def _masked(values: dict[str, str]) -> dict[str, str]:
    return {**values, "llm_api_key": llm.mask_secret(values.get("llm_api_key", ""))}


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
            else "Turn on Crossref enrichment below to complete metadata automatically.",
        )
    )
    discovery_on = s["discovery_enabled"] != "0"
    items.append(
        SetupItem(
            key="discovery",
            title="Discovery inbox",
            ready=discovery_on,
            summary=(
                "On — projects watch arXiv and OpenAlex for their keywords."
                if discovery_on
                else "Off — project inboxes won't surface new papers."
            ),
            action=None if discovery_on else "Turn on project discovery below.",
        )
    )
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
            else "Add a contact email below so lookups run in the faster pool.",
        )
    )
    engine = detect_engine()
    items.append(
        SetupItem(
            key="latex",
            title="LaTeX writing",
            ready=engine is not None,
            summary=(
                f"Ready — compiling with {engine}, {_confinement(engine)}."
                if engine
                else "No LaTeX engine found — manuscripts won't compile."
            ),
            action=None
            if engine
            else missing_engine_message(),
            link=None if engine else "https://tectonic-typesetting.github.io",
            link_text=None if engine else "Get tectonic ↗",
        )
    )
    ocr_ready, ocr_reason = ocr.ocr_available()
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
            link=None if ocr_ready else "https://tesseract-ocr.github.io/tessdoc/Installation.html",
            link_text=None if ocr_ready else "Installing Tesseract ↗",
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
            else f"Ready — narrating with {provider}."
        )
    else:
        tts_summary = tts_reason
    tts_action = None if tts_ready else tts_reason
    items.append(
        SetupItem(
            key="tts", title="Listening (narration)", ready=tts_ready,
            summary=tts_summary, action=tts_action,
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
            else "Optional: run GROBID and add its URL below to read references from PDFs.",
            link=None if s["grobid_url"] else "https://github.com/kermitt2/grobid",
            link_text=None if s["grobid_url"] else "About GROBID ↗",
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
            else "Optional: add free Elsevier/Springer/IEEE keys below for richer metadata.",
        )
    )
    items.append(_drafting_item(s))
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
            else "Create an API key under “Connect an agent” below.",
        )
    )
    return SetupStatus(items=items)


def _drafting_item(s: dict[str, str]) -> SetupItem:
    """Same readiness check the drafting endpoint enforces, plus a plain
    statement of what leaves the server when the endpoint is not local."""
    ready, reason = llm.readiness(s)
    title = "Writing assistant (related-work drafts)"
    if not s["llm_provider"]:
        return SetupItem(
            key="drafting", title=title, ready=False,
            summary="Off — the manuscript editor's drafting assistant is unavailable.",
            action="Optional: run a local model with Ollama and select it below.",
            link="https://ollama.com", link_text="Get Ollama ↗",
        )
    if not ready:
        return SetupItem(key="drafting", title=title, ready=False, summary=reason, action=reason)
    model, host = s["llm_model"].strip(), llm.endpoint_host(s)
    if llm.is_remote(s):
        summary = (
            f"Ready — drafting with {model} at {host}, which is not on this "
            "server or its network: each draft sends the selected papers' "
            "metadata and abstracts and the writer's own notes and highlights "
            "to that service."
        )
    else:
        summary = f"Ready — drafting with {model} on {host}; nothing leaves your network."
    return SetupItem(key="drafting", title=title, ready=True, summary=summary)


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


def _confinement(engine: str) -> str:
    """How a compile is kept to the manuscript's own files, for the admin."""
    if engine == "tectonic":
        return "sandboxed with bubblewrap"
    return "with TeX Live's file access restricted to the manuscript"
