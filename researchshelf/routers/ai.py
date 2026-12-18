"""A member's own AI connection (Claude or OpenAI key, or ChatGPT plan),
what powers their AI features, and “Explain this” in the reader."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import chatgpt, explain, llm
from ..config import Settings
from ..deps import get_current_user, get_db, get_paper_with_role, get_settings_dep
from ..models import AiConnection, Paper, Role, User
from ..schemas import (
    AiConnectionOut,
    AiConnectionPatch,
    AiKeyIn,
    AiModelOut,
    AiStatus,
    ChatgptFinishIn,
    ChatgptStartOut,
    ExplainIn,
    JobOut,
)
from ..server_settings import all_settings, conf_value

router = APIRouter(prefix="/api", tags=["ai"])


def _allowed(conf: dict, kind: str) -> bool:
    if not conf_value(conf, "ai_member_connections"):
        return False
    return kind != "chatgpt" or bool(conf_value(conf, "ai_chatgpt_enabled"))


def _connection_out(row: AiConnection) -> AiConnectionOut:
    plan = row.kind == "chatgpt"
    return AiConnectionOut(
        kind=row.kind,
        label=llm.PROVIDER_LABELS.get(row.kind, row.kind),
        model=row.model or (llm.CLAUDE_DEFAULT_MODEL if row.kind == "anthropic" else ""),
        key_hint=llm.mask_secret(row.api_key) if row.api_key else "",
        account_email=row.account_email if plan else "",
        needs_sign_in=plan and not row.refresh_token,
        welcomed=row.welcomed or not plan,
        manage_url=chatgpt.MANAGE_USAGE_URL if plan else "",
    )


@router.get("/me/ai", response_model=AiStatus)
def ai_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    server = all_settings(db)
    conf = llm.for_user(db, user.id, server)
    ready, reason = llm.readiness(conf)
    row = db.get(AiConnection, user.id)
    return AiStatus(
        ready=ready,
        reason=reason,
        provider_label=llm.provider_label(conf) if ready else "",
        model=llm.model_name(conf) if ready else "",
        endpoint_host=llm.endpoint_host(conf) if ready else "",
        remote=ready and llm.is_remote(conf),
        own=bool(conf.get("member_ai_provider")),
        connections_allowed=_allowed(server, "anthropic"),
        chatgpt_allowed=_allowed(server, "chatgpt"),
        connection=_connection_out(row) if row else None,
    )


@router.put("/me/ai", response_model=AiStatus)
def connect_key(
    body: AiKeyIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    if not _allowed(all_settings(db), body.kind):
        raise HTTPException(403, "This server does not let members connect their own AI.")
    row = db.get(AiConnection, user.id)
    if row is None:
        row = AiConnection(user_id=user.id, kind=body.kind)
        db.add(row)
    elif row.kind == "chatgpt":
        chatgpt.revoke(row, 5)
    row.kind, row.api_key = body.kind, body.api_key.strip()
    row.model = body.model.strip()
    row.access_token = row.refresh_token = row.id_token = row.client_id = ""
    row.account_email = row.subject = ""
    row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return ai_status(db, user)


@router.patch("/me/ai", response_model=AiStatus)
def update_connection(
    body: AiConnectionPatch, db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.get(AiConnection, user.id)
    if row is None:
        raise HTTPException(404, "No AI connection")
    if body.model is not None:
        row.model = body.model.strip()
    if body.welcomed is not None:
        row.welcomed = body.welcomed
    db.commit()
    return ai_status(db, user)


@router.delete("/me/ai", status_code=204)
def disconnect(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(AiConnection, user.id)
    if row is not None:
        if row.kind == "chatgpt":
            chatgpt.revoke(row, 5)
        db.delete(row)
        db.commit()


def _connect_plan(db: Session, user_id: int, url: str) -> AiConnection:
    conf = all_settings(db)
    if not _allowed(conf, "chatgpt"):
        raise chatgpt.PlanError("This server does not allow connecting ChatGPT plans.")
    return chatgpt.connect(db, user_id, url, float(conf_value(conf, "external_timeout")))


@router.post("/me/ai/chatgpt/start", response_model=ChatgptStartOut)
def chatgpt_start(
    request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Begin a ChatGPT sign-in. ``automatic`` says the server itself waits
    for the sign-in to come back (the browser is on the server's computer);
    otherwise the member pastes the address it ended on into ``finish``."""
    if not _allowed(all_settings(db), "chatgpt"):
        raise HTTPException(403, "This server does not allow connecting ChatGPT plans.")
    redirect_uri, automatic = chatgpt.REDIRECT_URI, False
    proxied = any(h in request.headers for h in ("forwarded", "x-forwarded-for",
                                                 "x-forwarded-host"))
    if chatgpt.same_computer(request.client.host if request.client else None,
                             request.headers.get("host", ""), proxied):
        sessions, user_id = request.app.state.sessionmaker, user.id

        def complete(url: str) -> None:
            with sessions() as callback_db:
                _connect_plan(callback_db, user_id, url)

        listening = chatgpt.listen(user_id, complete)
        if listening:
            redirect_uri, automatic = listening, True
    url = chatgpt.begin(db, user.id, db.get(AiConnection, user.id), redirect_uri)
    return ChatgptStartOut(url=url, redirect_uri=redirect_uri, automatic=automatic)


@router.post("/me/ai/chatgpt/finish", response_model=AiStatus)
def chatgpt_finish(
    body: ChatgptFinishIn, db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not _allowed(all_settings(db), "chatgpt"):
        raise HTTPException(403, "This server does not allow connecting ChatGPT plans.")
    try:
        _connect_plan(db, user.id, body.url)
    except chatgpt.PlanError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ai_status(db, user)


@router.get("/me/ai/chatgpt/models", response_model=list[AiModelOut])
def chatgpt_models(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(AiConnection, user.id)
    if row is None or row.kind != "chatgpt":
        raise HTTPException(404, "No ChatGPT connection")
    conf = all_settings(db)
    token = chatgpt.access_token(db, row, conf)
    if not token:
        raise HTTPException(422, "Your ChatGPT connection has expired. Connect it again.")
    return chatgpt.models(token, float(conf_value(conf, "external_timeout")))


@router.post("/papers/{paper_id}/explain", response_model=JobOut, status_code=202)
def explain_selection(
    paper_id: int,
    body: ExplainIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Explain, define, simplify or translate a passage the reader selected.
    A background job; the report carries the answer."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf = llm.for_user(db, user.id)
    ready, reason = llm.readiness(conf)
    if not ready:
        raise HTTPException(422, reason)
    pid, data_dir = paper.id, settings.data_dir
    text, mode, page, language = body.text.strip(), body.mode, body.page, body.language

    def work(job_db: Session) -> dict:
        job_paper = job_db.get(Paper, pid)
        context = explain.page_context(job_db, job_paper, data_dir, page)
        try:
            answer = explain.explain(conf, job_paper.title, text, context, mode, language)
        except llm.LLMError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "error": "", "answer": answer, "model": llm.model_name(conf),
                "provider": llm.provider_label(conf)}

    return request.app.state.jobs.start("explain", 0, work, user_id=user.id)
