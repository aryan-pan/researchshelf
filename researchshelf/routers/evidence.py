"""Cite from your own reading: search your highlights and notes."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db
from ..evidence import DEFAULT_LIMIT, search_evidence
from ..models import User
from ..schemas import EvidenceHit

router = APIRouter(prefix="/api", tags=["evidence"])


@router.get("/evidence", response_model=list[EvidenceHit])
def evidence(
    q: str = "",
    limit: int = DEFAULT_LIMIT,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The caller's own highlights and notes matching `q`, each carrying the
    paper, the page, and the citekey to cite it by. A plain DB read — no
    external calls, so it answers inline while the writer types."""
    return search_evidence(db, user, q, limit)
