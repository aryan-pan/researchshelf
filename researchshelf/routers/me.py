import json

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db
from ..models import (
    Library,
    LibraryMember,
    Paper,
    ReadingState,
    ReadingStatus,
    User,
    UserPref,
)
from ..schemas import ContinueReadingItem, Prefs

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("/prefs", response_model=Prefs)
def get_prefs(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(UserPref, user.id)
    try:
        return Prefs(**json.loads(row.prefs_json)) if row else Prefs()
    except Exception:
        return Prefs()


@router.put("/prefs", response_model=Prefs)
def put_prefs(
    prefs: Prefs,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.get(UserPref, user.id)
    if row is None:
        row = UserPref(user_id=user.id)
        db.add(row)
    row.prefs_json = prefs.model_dump_json()
    db.commit()
    return prefs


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
