from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import server_settings
from ..config import Settings
from ..deps import get_current_user, get_db, get_settings_dep, require_admin
from ..models import AuthToken, User
from ..schemas import AuthStatus, LoginRequest, RegisterRequest, TokenResponse, UserOut
from ..security import hash_password, new_token, verify_password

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
    return AuthStatus(
        setup_required=not db.scalar(select(func.count(User.id))),
        server_name=server_settings.server_name(db),
        registration_open=server_settings.registration_open(db),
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
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    user = db.scalar(select(User).where(User.email == req.email))
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
    token, token_hash = new_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.token_ttl_days)
    db.add(AuthToken(token_hash=token_hash, user_id=user.id, expires_at=expires_at))
    db.commit()
    return TokenResponse(token=token, expires_at=expires_at)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
