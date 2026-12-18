"""A member's ChatGPT plan as their AI model, through OpenAI's Sign in with
ChatGPT for open-source apps.

The sign-in is OAuth with PKCE against ``auth.openai.com``. Its callback must
be a loopback address (only the port may vary). When the member's browser
runs on the computer the server runs on, the server listens there for the
callback and finishes the sign-in by itself (``listen``). On a server
reached over the network the loopback address is the member's own computer,
where nothing listens: the browser shows an error page, and the member
pastes that page's address back into ResearchShelf, which finishes the
exchange here. The first sign-in registers this server as an agent for that
member (``dynamic_agent_client``) and returns the client id later sign-ins
and refreshes use.

Requests go to the Responses API with the member's access token (streamed,
not stored) and count against their plan. ``_post_form``, ``_get_json`` and
``_stream`` are the only network calls.
"""

import base64
import hashlib
import html
import json
import logging
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from sqlalchemy import delete
from sqlalchemy.orm import Session

from . import oidc
from .llm import LLMError
from .models import AiConnection, ChatgptLogin

logger = logging.getLogger(__name__)

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
API_ROOT = "https://api.openai.com/v1"
RESOURCE = API_ROOT
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
REGISTER_CLIENT = "dynamic_agent_client"
CALLBACK_PATH = "/auth/callback"
CALLBACK_PORTS = range(1455, 1461)
REDIRECT_URI = f"http://127.0.0.1:{CALLBACK_PORTS[0]}{CALLBACK_PATH}"
AGENT_NAME = "ResearchShelf"
MANAGE_USAGE_URL = "https://chatgpt.com/settings/usage"
LOGIN_TTL = timedelta(minutes=15)
REFRESH_MARGIN = timedelta(minutes=5)
_refresh_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


class PlanError(Exception):
    """A sign-in that cannot complete; the message is shown to the member."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def _post_form(url: str, data: dict, timeout: float) -> dict | None:
    try:
        resp = httpx.post(url, data=data, timeout=timeout, headers={"Accept": "application/json"})
        body = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            logger.warning("ChatGPT token request failed: %s %s", resp.status_code,
                           str(body)[:300])
            return {"error": (body or {}).get("error") or f"http_{resp.status_code}"}
        return body
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("ChatGPT token request failed: %s", exc)
        return None


def _get_json(url: str, headers: dict, timeout: float) -> dict | None:
    try:
        resp = httpx.get(url, headers={"Accept": "application/json", **headers}, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("ChatGPT request to %s failed: %s", url, exc)
        return None


def _stream(token: str, payload: dict, timeout: float) -> list[dict]:
    """POST to the Responses API and return its server-sent events."""
    events: list[dict] = []
    try:
        with httpx.stream(
            "POST", f"{API_ROOT}/responses", json=payload, timeout=timeout,
            headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
        ) as resp:
            if resp.status_code >= 400:
                resp.read()
                return [{"type": "http_error", "status": resp.status_code}]
            for line in resp.iter_lines():
                if line.startswith("data:"):
                    data = line[5:].strip()
                    if data and data != "[DONE]":
                        try:
                            events.append(json.loads(data))
                        except ValueError:
                            continue
    except httpx.TimeoutException:
        return [{"type": "timeout"}]
    except httpx.HTTPError as exc:
        logger.warning("ChatGPT request failed: %s", exc)
        return [{"type": "unreachable"}]
    return events


# ------------------------------------------------------------------ sign-in


def begin(db: Session, user_id: int, existing: AiConnection | None,
          redirect_uri: str = REDIRECT_URI) -> str:
    """Record a sign-in attempt; return the URL to open in the browser."""
    db.execute(delete(ChatgptLogin).where(ChatgptLogin.created_at < _naive(_now() - LOGIN_TTL)))
    reuse = existing is not None and existing.kind == "chatgpt" and existing.client_id
    client_id = existing.client_id if reuse else REGISTER_CLIENT
    host_id = existing.host_id if reuse and existing.host_id else f"urn:uuid:{uuid.uuid4()}"
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    db.add(ChatgptLogin(
        state=state, user_id=user_id, nonce=nonce, verifier=verifier,
        client_id=client_id, host_id=host_id, redirect_uri=redirect_uri,
        created_at=_naive(_now()),
    ))
    db.commit()
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
        "ext_agent_host_id": host_id,
    }
    if reuse:
        if existing.id_token:
            params["id_token_hint"] = existing.id_token
        if existing.account_email:
            params["login_hint"] = existing.account_email
    else:
        params["agent_name_hint"] = AGENT_NAME
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _jwks(timeout: float) -> dict:
    meta = _get_json(f"{ISSUER}/.well-known/openid-configuration", {}, timeout) or {}
    if not meta.get("jwks_uri"):
        raise PlanError("OpenAI's sign-in service could not be reached. Try again later.")
    return _get_json(meta["jwks_uri"], {}, timeout) or {}


def _apply_tokens(row: AiConnection, tokens: dict) -> None:
    row.access_token = tokens.get("access_token") or ""
    if tokens.get("refresh_token"):
        row.refresh_token = tokens["refresh_token"]
    if tokens.get("id_token"):
        row.id_token = tokens["id_token"]
    if tokens.get("scope"):
        row.scopes = tokens["scope"]
    lifetime = int(tokens.get("expires_in") or 3600)
    row.expires_at = _naive(_now() + timedelta(seconds=lifetime))
    row.updated_at = _naive(_now())


def finish(db: Session, user_id: int, pasted: str, timeout: float) -> AiConnection:
    """Complete a sign-in from the address the browser ended on."""
    query = parse_qs(urlsplit(pasted.strip()).query)
    first = {k: v[0] for k, v in query.items() if v}
    attempt = db.get(ChatgptLogin, first.get("state", "")) if first.get("state") else None
    if attempt is None or attempt.user_id != user_id:
        raise PlanError(
            "That address doesn't belong to a sign-in started here. Start again "
            "and paste the address the browser shows after you approve."
        )
    if _now() - attempt.created_at.replace(tzinfo=timezone.utc) > LOGIN_TTL:
        db.delete(attempt)
        db.commit()
        raise PlanError("The sign-in took too long. Start again.")
    if first.get("error"):
        db.delete(attempt)
        db.commit()
        raise PlanError("The sign-in was cancelled at ChatGPT.")
    client_id = attempt.client_id
    issued = first.get("client_id")
    if issued:
        if client_id != REGISTER_CLIENT and issued != client_id:
            raise PlanError("ChatGPT answered for a different registration. Start again.")
        client_id = issued
    if client_id == REGISTER_CLIENT or not first.get("code"):
        raise PlanError("That address is missing the sign-in code. Copy the whole address.")
    tokens = _post_form(TOKEN_URL, {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": first["code"],
        "code_verifier": attempt.verifier,
        "redirect_uri": attempt.redirect_uri,
        "resource": RESOURCE,
    }, timeout)
    db.delete(attempt)
    db.commit()
    if not tokens or tokens.get("error") or not tokens.get("access_token"):
        raise PlanError("ChatGPT did not confirm the sign-in. Start again.")
    cfg = oidc.Config(ISSUER, client_id, "", SCOPES, False, (), "ChatGPT", timeout)
    try:
        claims = oidc.verify_id_token(tokens.get("id_token") or "", _jwks(timeout), cfg,
                                      attempt.nonce)
    except oidc.SSOError as exc:
        raise PlanError(str(exc)) from exc
    if PLAN_SCOPE not in (tokens.get("scope") or "").split():
        raise PlanError(
            "ChatGPT signed you in but did not allow plan usage. Your plan may "
            "not include it, or it was not approved."
        )
    row = db.get(AiConnection, user_id)
    if row is None:
        row = AiConnection(user_id=user_id, kind="chatgpt")
        db.add(row)
    elif row.kind == "chatgpt" and row.subject and row.subject != str(claims.get("sub")):
        row.model = ""
        row.welcomed = False
    if row.kind != "chatgpt":
        row.kind, row.api_key, row.model, row.welcomed = "chatgpt", "", "", False
    row.client_id = client_id
    row.host_id = attempt.host_id
    row.subject = str(claims.get("sub") or "")
    row.account_email = str(claims.get("email") or "")
    _apply_tokens(row, tokens)
    db.commit()
    return row


def connect(db: Session, user_id: int, url: str, timeout: float) -> AiConnection:
    """``finish``, then choose the plan's first model when none is chosen."""
    row = finish(db, user_id, url, timeout)
    if not row.model:
        listed = models(row.access_token, timeout)
        if listed:
            row.model = listed[0]["slug"]
            db.commit()
    return row


# ------------------------------------------------------------------ same-computer callback

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_MAX_REQUESTS = 20
_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ResearchShelf</title>'
    "<style>body{{font-family:system-ui,sans-serif;max-width:32rem;margin:18vh auto;"
    "padding:0 1.5rem;line-height:1.5}}</style></head>"
    "<body><h1>{title}</h1><p>{text}</p></body></html>"
)
_listeners: dict[int, "_Listener"] = {}
_listeners_guard = threading.Lock()


def same_computer(client_host: str | None, host_header: str, proxied: bool) -> bool:
    """Whether the browser runs on the computer the server runs on, so that
    a loopback callback reaches this server: the request came over loopback,
    was addressed to a loopback name, and no proxy passed it on."""
    name = urlsplit(f"//{host_header}").hostname or ""
    return not proxied and (client_host or "") in _LOOPBACK and name in _LOOPBACK


class _Listener:
    """A loopback web server that waits for one member's sign-in callback
    and hands its address to ``complete``. It stops once a sign-in
    completes, when replaced, or after the sign-in's lifetime."""

    def __init__(self, user_id: int, complete):
        self.user_id = user_id
        self.complete = complete
        self.closed = False
        self.requests = 0
        self.server: HTTPServer | None = None

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}{CALLBACK_PATH}"

    def bind(self, ports) -> bool:
        listener = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5

            def do_GET(self):
                listener.requests += 1
                if urlsplit(self.path).path != CALLBACK_PATH:
                    self.send_error(404)
                    return
                title, text = listener.answer(f"http://127.0.0.1{self.path}")
                body = _PAGE.format(title=html.escape(title), text=html.escape(text)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                """Quiet: the requested address carries the sign-in code."""

        for port in ports:
            try:
                self.server = HTTPServer(("127.0.0.1", port), Handler)
            except OSError:
                continue
            self.server.timeout = 1
            return True
        return False

    def answer(self, url: str) -> tuple[str, str]:
        try:
            self.complete(url)
        except PlanError as exc:
            return "The sign-in didn't finish", str(exc)
        except Exception:
            logger.exception("ChatGPT sign-in callback failed")
            return ("The sign-in didn't finish",
                    "Something went wrong on the server. Start again from ResearchShelf.")
        self.closed = True
        return "ChatGPT is connected", "You can close this tab and go back to ResearchShelf."

    def serve(self) -> None:
        deadline = _now() + LOGIN_TTL
        with self.server:
            while not self.closed and _now() < deadline and self.requests < _MAX_REQUESTS:
                self.server.handle_request()
        with _listeners_guard:
            if _listeners.get(self.user_id) is self:
                del _listeners[self.user_id]


def listen(user_id: int, complete) -> str | None:
    """Wait on a loopback port for the member's sign-in to come back, and
    pass the address it came back on to ``complete`` (which raises
    ``PlanError`` with a message for the member). Returns the redirect
    address to sign in with, or None when no port is free."""
    listener = _Listener(user_id, complete)
    with _listeners_guard:
        previous = _listeners.pop(user_id, None)
        if previous is not None:
            previous.closed = True
        if not listener.bind(CALLBACK_PORTS):
            return None
        _listeners[user_id] = listener
    threading.Thread(target=listener.serve, name="chatgpt-callback", daemon=True).start()
    return listener.redirect_uri


def _lock(user_id: int) -> threading.Lock:
    with _locks_guard:
        return _refresh_locks.setdefault(user_id, threading.Lock())


def access_token(db: Session, row: AiConnection, conf: dict) -> str:
    """The member's access token, refreshed first when it is about to
    expire. Empty when the plan can no longer be used (sign in again)."""
    expires = row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at else None
    if expires and expires - _now() > REFRESH_MARGIN:
        return row.access_token
    if not row.refresh_token:
        return ""
    with _lock(row.user_id):
        db.refresh(row)
        expires = row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at else None
        if expires and expires - _now() > REFRESH_MARGIN:
            return row.access_token
        tokens = _post_form(TOKEN_URL, {
            "grant_type": "refresh_token",
            "client_id": row.client_id,
            "refresh_token": row.refresh_token,
            "resource": RESOURCE,
        }, float(conf.get("external_timeout") or 15))
        if not tokens or not tokens.get("access_token"):
            if tokens and tokens.get("error") == "invalid_grant":
                row.access_token, row.refresh_token = "", ""
                db.commit()
                return ""
            # A passing failure: keep the old token while it is still valid.
            return row.access_token if expires and expires > _now() else ""
        _apply_tokens(row, tokens)
        db.commit()
        return row.access_token


def revoke(row: AiConnection, timeout: float) -> None:
    """Tell OpenAI the refresh token is no longer wanted (best effort)."""
    if not row.refresh_token:
        return
    meta = _get_json(f"{ISSUER}/.well-known/openid-configuration", {}, timeout) or {}
    if meta.get("revocation_endpoint"):
        _post_form(meta["revocation_endpoint"], {
            "token": row.refresh_token, "token_type_hint": "refresh_token",
            "client_id": row.client_id,
        }, timeout)


def models(token: str, timeout: float) -> list[dict]:
    """The models this member's plan may use, in OpenAI's order."""
    data = _get_json(f"{API_ROOT}/models", {"Authorization": f"Bearer {token}"}, timeout) or {}
    entries = data.get("models") or data.get("data") or []
    out = []
    for item in entries:
        if not isinstance(item, dict) or item.get("visibility", "list") != "list":
            continue
        slug = item.get("slug") or item.get("id")
        if slug:
            out.append({"slug": slug, "name": item.get("display_name") or slug})
    return out


# ------------------------------------------------------------------ inference


def respond(
    token: str, model: str, system: str, prompt: str, timeout: float, image: bytes | None = None
) -> str:
    """One answer from the member's plan. Raises LLMError with a message fit
    to show."""
    if not token:
        raise LLMError(
            "Your ChatGPT connection has expired. Connect it again under "
            "Settings → AI connection."
        )
    content: str | list = prompt
    if image is not None:
        data = base64.b64encode(image).decode()
        content = [
            {"type": "input_text", "text": prompt},
            {"type": "input_image", "image_url": f"data:image/png;base64,{data}"},
        ]
    events = _stream(token, {
        "model": model,
        "instructions": system,
        "input": [{"role": "user", "content": content}],
        "store": False,
        "stream": True,
    }, timeout)
    parts: list[str] = []
    for event in events:
        kind = event.get("type", "")
        if kind == "response.output_text.delta":
            parts.append(event.get("delta") or "")
        elif kind == "response.completed":
            text = "".join(parts)
            if not text.strip():
                text = _output_text(event.get("response") or {})
            if not text.strip():
                raise LLMError("ChatGPT returned an empty answer.")
            return text
        elif kind in ("response.failed", "error"):
            raise LLMError(_failure(event))
        elif kind == "response.incomplete":
            raise LLMError("ChatGPT stopped before finishing. Try a shorter request.")
        elif kind == "http_error":
            status = event.get("status")
            if status in (401, 403):
                raise LLMError(
                    "ChatGPT refused the connection. Connect it again under "
                    "Settings → AI connection."
                )
            raise LLMError(f"ChatGPT answered with an error (HTTP {status}).")
        elif kind == "timeout":
            raise LLMError("ChatGPT took too long to answer.")
        elif kind == "unreachable":
            raise LLMError("Couldn't reach ChatGPT.")
    raise LLMError("ChatGPT's answer was cut off. Try again.")


def _output_text(response: dict) -> str:
    texts = []
    for item in response.get("output") or []:
        for part in item.get("content") or []:
            if part.get("type") == "output_text":
                texts.append(part.get("text") or "")
    return "".join(texts)


def _failure(event: dict) -> str:
    error = (event.get("response") or {}).get("error") or event.get("error") or {}
    code = error.get("code") if isinstance(error, dict) else ""
    if code in ("subscription_sharing_usage_limit_exceeded",
                "subscription_sharing_usage_unavailable"):
        return (
            "Your ChatGPT plan's usage limit for apps has been reached. You can "
            f"manage it at {MANAGE_USAGE_URL}."
        )
    message = error.get("message") if isinstance(error, dict) else ""
    return f"ChatGPT could not answer{': ' + message if message else '.'}"
