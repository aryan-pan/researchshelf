import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import sessions
from ..deps import PasswordGuard, current_session_hash, get_current_user, get_db
from ..models import (
    Library,
    LibraryMember,
    Paper,
    ProjectMember,
    ReadingState,
    ReadingStatus,
    SessionInfo,
    User,
    UserPref,
)
from ..schemas import (
    ContinueReadingItem,
    PasswordChange,
    PasswordChanged,
    PersonOut,
    Prefs,
    ProfilePatch,
    ReadingGoalOut,
    ReadingWeek,
    SessionOut,
    SessionsEnded,
    UserOut,
)
from ..security import hash_password, verify_password
from ..server_settings import get_bool

router = APIRouter(prefix="/api/me", tags=["me"])


def stored_prefs(row: UserPref | None) -> Prefs:
    """A user's saved prefs over the defaults. Keys saved before a field
    existed fall back to its default, and a stored value that no longer
    validates is dropped on its own rather than resetting everything."""
    try:
        raw = json.loads(row.prefs_json) if row else {}
    except ValueError:
        raw = {}
    valid = {}
    for key, value in (raw if isinstance(raw, dict) else {}).items():
        if key not in Prefs.model_fields:
            continue
        try:
            Prefs(**{key: value})
        except ValidationError:
            continue
        valid[key] = value
    return Prefs(**valid)


@router.get("/prefs", response_model=Prefs)
def get_prefs(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return stored_prefs(db.get(UserPref, user.id))


@router.put("/prefs", response_model=Prefs)
def put_prefs(
    prefs: Prefs,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Partial updates: only the keys in the body change."""
    row = db.get(UserPref, user.id)
    merged = Prefs(
        **{**stored_prefs(row).model_dump(), **prefs.model_dump(exclude_unset=True)}
    )
    if row is None:
        row = UserPref(user_id=user.id)
        db.add(row)
    row.prefs_json = merged.model_dump_json()
    db.commit()
    return merged


def _check_password(request: Request, user: User, password: str | None) -> None:
    """403 (not 401, which clients treat as "signed out") on a wrong
    password; repeated failures are throttled."""
    guard = PasswordGuard(request, f"user:{user.id}")
    guard.check()
    if not password or not verify_password(password, user.password_hash):
        guard.failed()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is incorrect")
    guard.succeeded()


@router.patch("", response_model=UserOut)
def update_profile(
    req: ProfilePatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Change your own display name and/or email. A new email needs the
    current password and must not belong to another account."""
    if req.email is not None and req.email != user.email:
        _check_password(request, user, req.current_password)
        clash = db.scalar(
            select(User.id).where(
                func.lower(User.email) == req.email.lower(), User.id != user.id
            )
        )
        if clash is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "That email is already in use")
        user.email = req.email
    if req.name is not None:
        if not req.name.strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Name cannot be blank")
        user.name = req.name.strip()
    db.commit()
    db.refresh(user)
    return user


@router.post("/password", response_model=PasswordChanged)
def change_password(
    req: PasswordChange,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    current_hash: str | None = Depends(current_session_hash),
):
    """Change your own password. Every other sign-in session of yours ends;
    this one stays signed in. API keys keep working."""
    _check_password(request, user, req.current_password)
    user.password_hash = hash_password(req.new_password)
    db.commit()
    ended = sessions.end_sessions(db, user.id, keep_hash=current_hash)
    noun = "session was" if ended == 1 else "sessions were"
    return PasswordChanged(
        other_sessions_ended=ended,
        detail=(
            f"Password changed. {ended} other sign-in {noun} signed out; "
            "this one stays signed in. API keys are unaffected."
        ),
    )


@router.get("/sessions", response_model=list[SessionOut])
def list_my_sessions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    current_hash: str | None = Depends(current_session_hash),
):
    """Your active sign-in sessions (not API keys), most recently used first."""
    return [
        SessionOut(
            id=info.id,
            current=token.token_hash == current_hash,
            client=sessions.client_label(info.user_agent),
            user_agent=info.user_agent,
            created_at=sessions.as_utc(info.created_at),
            last_used_at=sessions.as_utc(info.last_used_at),
            expires_at=sessions.as_utc(token.expires_at),
        )
        for token, info in sessions.list_sessions(db, user.id)
    ]


@router.post("/sessions/revoke-others", response_model=SessionsEnded)
def revoke_other_sessions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    current_hash: str | None = Depends(current_session_hash),
):
    """Sign out everywhere else: end every session but this one."""
    return SessionsEnded(ended=sessions.end_sessions(db, user.id, keep_hash=current_hash))


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """End one session. Ending the current one signs this client out."""
    info = db.get(SessionInfo, session_id)
    if info is None or info.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    sessions.end_session(db, info.token_hash)


@router.get("/reading-goal", response_model=ReadingGoalOut)
def reading_goal(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Papers marked read this week (weeks start Monday, UTC) against the
    member's weekly goal, with the last eight weeks for context."""
    goal = stored_prefs(db.get(UserPref, user.id)).reading_goal_per_week
    today = datetime.now(timezone.utc).date()
    monday = today - timedelta(days=today.weekday())
    first = monday - timedelta(weeks=7)
    finished = db.scalars(select(ReadingState.updated_at).where(
        ReadingState.user_id == user.id, ReadingState.status == ReadingStatus.read,
        ReadingState.updated_at >= datetime.combine(first, datetime.min.time()))).all()
    counts = {first + timedelta(weeks=i): 0 for i in range(8)}
    for when in finished:
        day = when.date()
        counts[day - timedelta(days=day.weekday())] = counts.get(
            day - timedelta(days=day.weekday()), 0) + 1
    weeks = [ReadingWeek(week_start=w.isoformat(), read=n) for w, n in sorted(counts.items())]
    return ReadingGoalOut(goal=goal, read_this_week=counts.get(monday, 0), weeks=weeks)


@router.get("/reading", response_model=list[ContinueReadingItem])
def continue_reading(
    limit: int = 10,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Papers the user is mid-way through, most recently touched first,
    across every library they can still access."""
    query = (
        select(ReadingState, Paper, Library.name)
        .join(Paper, ReadingState.paper_id == Paper.id)
        .join(Library, Paper.library_id == Library.id)
        .where(
            ReadingState.user_id == user.id,
            ReadingState.status == ReadingStatus.reading,
        )
        .order_by(ReadingState.updated_at.desc())
        .limit(limit)
    )
    if not user.is_admin:
        query = query.join(
            LibraryMember,
            (LibraryMember.library_id == Library.id)
            & (LibraryMember.user_id == user.id),
        )
    return [
        ContinueReadingItem(
            paper=paper, library_name=library_name, page=state.page, updated_at=state.updated_at
        )
        for state, paper, library_name in db.execute(query)
    ]


@router.get("/people", response_model=list[PersonOut])
def people(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Accounts to pick from when adding someone to a library or project:
    everyone for admins or when the member directory is on, otherwise the
    people the caller already shares a library or project with."""
    query = select(User).where(User.id != user.id).order_by(User.name, User.email)
    if not (user.is_admin or get_bool(db, "member_directory")):
        my_libraries = select(LibraryMember.library_id).where(LibraryMember.user_id == user.id)
        my_projects = select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
        colleagues = select(LibraryMember.user_id).where(
            LibraryMember.library_id.in_(my_libraries)
        ).union(
            select(ProjectMember.user_id).where(ProjectMember.project_id.in_(my_projects))
        )
        query = query.where(User.id.in_(colleagues))
    return db.scalars(query).all()
