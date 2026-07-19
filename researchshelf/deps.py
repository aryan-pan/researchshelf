from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import ROLE_ORDER, ApiKey, AuthToken, Library, LibraryMember, Role, User
from .security import hash_token

bearer = HTTPBearer(auto_error=False)


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request):
    db = request.app.state.sessionmaker()
    try:
        yield db
    finally:
        db.close()


def resolve_token(db: Session, raw_token: str) -> User | None:
    """The user behind a bearer token or API key, or None if invalid."""
    token_hash = hash_token(raw_token)
    token = db.get(AuthToken, token_hash)
    if token is None:
        # API keys (agents/integrations) are long-lived and never expire.
        api_key = db.scalar(select(ApiKey).where(ApiKey.token_hash == token_hash))
        return api_key.user if api_key is not None else None
    expires = token.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        db.delete(token)
        db.commit()
        return None
    return token.user


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    user = resolve_token(db, credentials.credentials)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin required")
    return user


def get_library_with_role(
    db: Session, user: User, library_id: int, minimum: Role
) -> Library:
    """Load a library, enforcing the caller holds at least `minimum` role.
    Server admins implicitly hold owner rights everywhere. Non-members get
    404 (not 403) so library existence isn't leaked."""
    library = db.get(Library, library_id)
    if library is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Library not found")
    if user.is_admin:
        return library
    membership = db.scalar(
        select(LibraryMember).where(
            LibraryMember.library_id == library_id, LibraryMember.user_id == user.id
        )
    )
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Library not found")
    if ROLE_ORDER[membership.role] < ROLE_ORDER[minimum]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires {minimum.value} role")
    return library
