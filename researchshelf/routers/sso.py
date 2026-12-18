"""Single sign-on endpoints (see ``oidc.py``): the browser is sent to the
provider, comes back to the callback, and trades a one-time code for a
session on the sign-in page."""

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import oidc, sessions
from ..config import Settings
from ..deps import get_db, get_settings_dep
from ..models import OidcLogin, User
from ..schemas import TokenResponse
from ..server_settings import all_settings, get_str

router = APIRouter(prefix="/api/auth/sso", tags=["auth"])

MAX_PENDING = 1000


class ExchangeIn(BaseModel):
    code: str = Field(min_length=10, max_length=100)


def _config(db: Session) -> oidc.Config:
    cfg = oidc.config(all_settings(db))
    if cfg is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Single sign-on is not set up")
    return cfg


def redirect_uri(db: Session, request: Request) -> str:
    base = get_str(db, "public_url").strip().rstrip("/") or str(request.base_url).rstrip("/")
    return f"{base}/api/auth/sso/callback"


def _to_login(**params: str) -> RedirectResponse:
    return RedirectResponse(f"/login?{urlencode(params)}", status_code=303)


@router.get("/start", include_in_schema=False)
def start(request: Request, next: str = "/", db: Session = Depends(get_db)):
    """Send the browser to the identity provider."""
    cfg = _config(db)
    if (db.scalar(select(func.count()).select_from(OidcLogin)) or 0) >= MAX_PENDING:
        return _to_login(sso_error="Too many sign-ins in progress. Try again in a few minutes.")
    try:
        url = oidc.begin(db, cfg, redirect_uri(db, request), next)
    except oidc.SSOError as exc:
        return _to_login(sso_error=str(exc))
    return RedirectResponse(url, status_code=303)


@router.get("/callback", include_in_schema=False)
def callback(
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
    db: Session = Depends(get_db),
):
    """Where the provider sends the browser back to."""
    cfg = _config(db)
    if error:
        return _to_login(sso_error=error_description or f"The sign-in provider said: {error}")
    try:
        attempt = oidc.finish(db, cfg, state, code)
    except oidc.SSOError as exc:
        return _to_login(sso_error=str(exc))
    return _to_login(sso=attempt.exchange_code, next=attempt.return_to)


@router.post("/exchange", response_model=TokenResponse)
def exchange(
    req: ExchangeIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    """Trade the one-time code from the callback for a session token."""
    user_id = oidc.exchange(db, req.code)
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That sign-in has expired. Try again.")
    account = db.get(User, user_id)
    if account is None or not account.active:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "This account is deactivated. Ask an admin to turn it on."
        )
    token, expires_at = sessions.start_session(
        db, user_id, settings, request.headers.get("user-agent", "")
    )
    return TokenResponse(token=token, expires_at=expires_at)
