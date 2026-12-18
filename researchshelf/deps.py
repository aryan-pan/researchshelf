from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import sessions
from .config import Settings
from .models import (
    ROLE_ORDER,
    ApiKey,
    AuthToken,
    Library,
    LibraryMember,
    Paper,
    Project,
    ProjectMember,
    Role,
    User,
)
from .security import AttemptLimiter, hash_token

bearer = HTTPBearer(auto_error=False)


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request):
    db = request.app.state.sessionmaker()
    try:
        yield db
    finally:
        db.close()


def resolve_token(db: Session, raw_token: str, user_agent: str | None = None) -> User | None:
    """The user behind a bearer token or API key, or None if invalid. Using a
    sign-in session records when it was last used."""
    token_hash = hash_token(raw_token)
    token = db.get(AuthToken, token_hash)
    if token is None:
        # API keys (agents/integrations) are long-lived and never expire.
        api_key = db.scalar(select(ApiKey).where(ApiKey.token_hash == token_hash))
        return api_key.user if api_key is not None and api_key.user.active else None
    if sessions.as_utc(token.expires_at) < datetime.now(timezone.utc):
        sessions.end_session(db, token_hash)
        return None
    if not token.user.active:
        return None
    sessions.touch(db, token, user_agent)
    return token.user


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    user = resolve_token(db, credentials.credentials, request.headers.get("user-agent"))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token")
    return user


def current_session_hash(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> str | None:
    """Hash of the bearer token on this request, used to tell "this session"
    apart from the user's others (None without a token). For an API key the
    hash matches no session."""
    return hash_token(credentials.credentials) if credentials is not None else None


def _limits(request: Request) -> dict[str, AttemptLimiter]:
    limits = getattr(request.app.state, "auth_limits", None)
    if limits is None:
        limits = request.app.state.auth_limits = {
            # One account (or one email at one address): a handful of guesses.
            "account": AttemptLimiter(max_failures=5, window_seconds=900),
            # One client address across every account it tries.
            "client": AttemptLimiter(max_failures=30, window_seconds=900),
        }
    return limits


class PasswordGuard:
    """Brute-force guard around a password check: refuses with 429 while any
    of its keys is locked out, and counts failures against all of them."""

    def __init__(self, request: Request, account_key: str):
        client = request.client.host if request.client else "unknown"
        self._limits = _limits(request)
        self._keys = [("account", account_key), ("client", f"client:{client}")]

    def check(self) -> None:
        wait = max(self._limits[kind].retry_after(key) for kind, key in self._keys)
        if wait:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many failed password attempts; try again later",
                headers={"Retry-After": str(wait)},
            )

    def failed(self) -> None:
        for kind, key in self._keys:
            self._limits[kind].fail(key)

    def succeeded(self) -> None:
        kind, key = self._keys[0]
        self._limits[kind].reset(key)


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin required")
    return user


def library_role(db: Session, user: User, library_id: int) -> Role | None:
    """The caller's effective role on a library, or None if they have none.
    Server admins implicitly hold owner rights everywhere. This is the single
    definition — both the enforcement below and the `my_role` the API reports
    go through it, so what a client is told always matches what it may do."""
    if user.is_admin:
        return Role.owner
    membership = db.scalar(
        select(LibraryMember).where(
            LibraryMember.library_id == library_id, LibraryMember.user_id == user.id
        )
    )
    return membership.role if membership is not None else None


def get_library_with_role(
    db: Session, user: User, library_id: int, minimum: Role
) -> Library:
    """Load a library, enforcing the caller holds at least `minimum` role.
    Non-members get 404 (not 403) so library existence isn't leaked."""
    library = db.get(Library, library_id)
    if library is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Library not found")
    role = library_role(db, user, library_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Library not found")
    if ROLE_ORDER[role] < ROLE_ORDER[minimum]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires {minimum.value} role")
    return library


def get_paper_with_role(db: Session, user: User, paper_id: int, minimum: Role) -> Paper:
    """Load a paper, enforcing the caller's role on its library. Mirrors
    `get_library_with_role` so paper access has one definition rather than a
    copy per router."""
    paper = db.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    get_library_with_role(db, user, paper.library_id, minimum)
    return paper


def accessible_library_ids(db: Session, user: User) -> list[int] | None:
    """Library ids the caller can read, or None for an admin (meaning all).
    For queries that span libraries rather than open one."""
    if user.is_admin:
        return None
    return list(
        db.scalars(select(LibraryMember.library_id).where(LibraryMember.user_id == user.id))
    )


def accessible_project_ids(db: Session, user: User):
    """Subquery of the projects the caller owns or collaborates on — the one
    rule deciding which projects their lists, manuscripts, and search see."""
    member_ids = select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
    return select(Project.id).where(
        (Project.created_by == user.id) | Project.id.in_(member_ids)
    )


def project_role(db: Session, user: User, project: Project) -> Role:
    """The caller's effective role on a project, or None if they have none."""
    if user.is_admin or project.created_by == user.id:
        return Role.owner
    membership = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    )
    return membership.role if membership is not None else None


def get_project_with_role(
    db: Session, user: User, project_id: int, minimum: Role
) -> Project:
    """Load a project, enforcing the caller holds at least `minimum` role.
    The creator and server admins hold owner rights; other collaborators come
    from ProjectMember. Non-members get 404 so existence isn't leaked."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    role = project_role(db, user, project)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if ROLE_ORDER[role] < ROLE_ORDER[minimum]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires {minimum.value} role")
    return project
