"""Quote anchors: "show me where" links into the reader."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import anchors
from ..config import Settings
from ..deps import get_current_user, get_db, get_paper_with_role, get_settings_dep
from ..models import Anchor, Role, User

router = APIRouter(prefix="/api", tags=["anchors"])


class AnchorOut(BaseModel):
    id: int
    paper_id: int
    page: int | None
    quote: str
    source: str

    model_config = {"from_attributes": True}


class LocateOut(BaseModel):
    page: int
    quote: str
    score: float


class AnchorIn(BaseModel):
    quote: str = Field(min_length=3, max_length=2000)
    page: int | None = Field(default=None, ge=1)


@router.get("/anchors/{anchor_id}", response_model=AnchorOut)
def get_anchor(
    anchor_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    anchor = db.get(Anchor, anchor_id)
    if anchor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_paper_with_role(db, user, anchor.paper_id, Role.viewer)
    return anchor


def _locate(db, user, paper_id, quote, page, settings) -> dict:
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    found = anchors.locate(paper, quote, settings.data_dir, page)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That passage isn't in this paper's text")
    return found


@router.get("/papers/{paper_id}/locate", response_model=LocateOut)
def locate_quote(
    paper_id: int,
    quote: str = Query(min_length=3, max_length=2000),
    page: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """The page a quote is on and its words as printed (for links that
    carry a quote rather than an anchor)."""
    return _locate(db, user, paper_id, quote, page, settings)


@router.post("/papers/{paper_id}/anchors", response_model=AnchorOut, status_code=201)
def create_anchor(
    paper_id: int,
    req: AnchorIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Keep a passage as a link: the quote must be in the paper's text."""
    found = _locate(db, user, paper_id, req.quote, req.page, settings)
    anchor = anchors.create(db, paper_id, found["page"], found["quote"], "link", user.id)
    db.commit()
    return anchor
