from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import oidc, server_settings, sessions
from ..config import Settings
from ..deps import (
    PasswordGuard,
    current_session_hash,
    get_current_user,
    get_db,
    get_settings_dep,
    require_admin,
)
from ..models import User
from ..schemas import AuthStatus, LoginRequest, RegisterRequest, TokenResponse, UserOut
from ..security import hash_password, verify_password_or_dummy

router = APIRouter(prefix="/api", tags=["auth"])


def _create_user(db: Session, req: RegisterRequest, is_admin: bool) -> User:
    if db.scalar(select(User).where(User.email == req.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    user = User(
        email=req.email,
        name=req.name,
        password_hash=hash_password(req.password),
        is_admin=is_admin,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.get("/auth/status", response_model=AuthStatus)
def auth_status(db: Session = Depends(get_db)):
    sso = oidc.config(server_settings.all_settings(db))
    return AuthStatus(
        setup_required=not db.scalar(select(func.count(User.id))),
        server_name=server_settings.server_name(db),
        registration_open=server_settings.registration_open(db),
        sso_enabled=sso is not None,
        sso_label=sso.label if sso else "",
    )


@router.post("/auth/register", response_model=UserOut, status_code=201)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    """The first user becomes admin. After that, self-registration works only
    while an admin has opened it in server settings; otherwise accounts are
    created by an admin via POST /api/users."""
    if not db.scalar(select(func.count(User.id))):
        return _create_user(db, req, is_admin=True)
    if server_settings.registration_open(db):
        return _create_user(db, req, is_admin=False)
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        "Registration is closed; ask an admin to create your account",
    )


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    req: RegisterRequest,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    return _create_user(db, req, is_admin=False)


@router.post("/auth/login", response_model=TokenResponse)
def login(
    req: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    """Unknown emails and wrong passwords get the same answer in the same
    time, and repeated failures are throttled per email and per client."""
    client = request.client.host if request.client else "unknown"
    guard = PasswordGuard(request, f"login:{client}:{req.email.lower()}")
    guard.check()
    user = db.scalar(select(User).where(User.email == req.email))
    if not verify_password_or_dummy(req.password, user.password_hash if user else None):
        guard.failed()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
    guard.succeeded()
    if not user.active:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "This account is deactivated. Ask an admin to turn it on."
        )
    token, expires_at = sessions.start_session(
        db, user.id, settings, request.headers.get("user-agent", "")
    )
    return TokenResponse(token=token, expires_at=expires_at)


@router.post("/auth/logout", status_code=204)
def logout(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
    current_hash: str | None = Depends(current_session_hash),
):
    """End the session this request signed in with. An API key is not a
    session and keeps working."""
    if current_hash:
        sessions.end_session(db, current_hash)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
