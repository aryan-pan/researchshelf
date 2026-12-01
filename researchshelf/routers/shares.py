"""Share management (authenticated) and the public read-only endpoints.

The two routers here are deliberately separate. `/api/shares` is ordinary
authenticated API surface for owners. `/api/public/shares/{token}` takes no
credentials at all: it resolves the token to a single :class:`Share` row and
serves only that share's scope, read-only, with no route that writes user
data and no route that takes an id outside the scope.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import shares
from ..bibtex import scoped_bibtex
from ..deps import get_current_user, get_db
from ..models import Paper, Share, ShareScope, User
from ..schemas import PublicShareOut, ShareCreate, ShareCreated, ShareOut
from ..security import new_token
from ..server_settings import get_bool, get_int

router = APIRouter(prefix="/api/shares", tags=["shares"])
public_router = APIRouter(prefix="/api/public/shares", tags=["shares"])

SHARE_PATH = "/s/"


def _share_out(db: Session, share: Share) -> ShareOut:
    out = ShareOut.model_validate(share)
    out.paper_count = len(shares.share_papers(db, share))
    return out


@router.get("", response_model=list[ShareOut])
def list_shares(
    scope: ShareScope,
    target_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The live share links on one library, collection, or project."""
    shares.authorize_target(db, user, scope, target_id)
    rows = db.scalars(
        select(Share)
        .where(Share.scope == scope, Share.target_id == target_id)
        .order_by(Share.id)
    ).all()
    return [_share_out(db, share) for share in rows]


@router.post("", response_model=ShareCreated, status_code=201)
def create_share(
    req: ShareCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Mint a public read-only link. Only an owner of the library (or the
    project's creator) may publish, the link is shown once, and PDF
    downloads stay off unless explicitly allowed."""
    name = shares.authorize_target(db, user, req.scope, req.target_id)
    if not shares.sharing_enabled(db):
        raise HTTPException(status.HTTP_403_FORBIDDEN, shares.DISABLED)
    if req.allow_downloads and not get_bool(db, "shares_allow_downloads"):
        raise HTTPException(422, shares.DOWNLOADS_DISABLED)
    expires_in_days = req.expires_in_days
    if expires_in_days is None:
        expires_in_days = get_int(db, "share_default_expiry_days")
    token, token_hash = new_token()
    share = Share(
        token_hash=token_hash,
        scope=req.scope,
        target_id=req.target_id,
        label=req.label.strip() or name,
        allow_downloads=req.allow_downloads,
        created_by=user.id,
    )
    if expires_in_days:
        share.expires_at = datetime.now(timezone.utc) + timedelta(days=expires_in_days)
    db.add(share)
    db.commit()
    db.refresh(share)
    return ShareCreated(
        **_share_out(db, share).model_dump(), token=token, path=f"{SHARE_PATH}{token}"
    )


@router.delete("/{share_id}", status_code=204)
def revoke_share(
    share_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Revoke a link: the row goes, and the token stops resolving at once."""
    share = db.get(Share, share_id)
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found")
    shares.authorize_target(db, user, share.scope, share.target_id)
    db.delete(share)
    db.commit()


def _share_view(db: Session, token: str) -> tuple[Share, list[Paper], str]:
    share = shares.resolve_share(db, token)
    name = shares.target_name(db, share)
    if name is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, shares.NOT_FOUND)
    return share, shares.share_papers(db, share), name


@public_router.get("/{token}", response_model=PublicShareOut)
def read_share(token: str, db: Session = Depends(get_db)):
    """The shared reading list, for anyone holding the link. No credentials,
    no user data, nothing outside this share's scope."""
    share, papers, name = _share_view(db, token)
    shares.record_view(db, share)
    return PublicShareOut(
        title=name,
        kind=share.scope,
        label=share.label,
        allow_downloads=shares.downloads_enabled(db, share),
        paper_count=len(papers),
        papers=[shares.public_paper(paper) for paper in papers],
    )


@public_router.get("/{token}/export.bib", response_class=PlainTextResponse)
def share_bibtex(token: str, db: Session = Depends(get_db)):
    """The shared list as BibTeX, with the same citekeys the sharer sees."""
    _share, papers, _name = _share_view(db, token)
    return PlainTextResponse(
        scoped_bibtex(db, [p.id for p in papers]), media_type="application/x-bibtex"
    )


@public_router.get("/{token}/papers/{paper_id}/file")
def share_paper_file(token: str, paper_id: int, db: Session = Depends(get_db)):
    """A shared paper's PDF — only when the sharer allowed downloads, and
    only for a paper inside this share's scope."""
    share, papers, _name = _share_view(db, token)
    if not shares.downloads_enabled(db, share):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "This link shares reading-list details only."
        )
    paper = next((p for p in papers if p.id == paper_id), None)
    if paper is None or not paper.file_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No PDF for this entry")
    root = Path(paper.library.folder_path).resolve()
    file_path = (root / paper.file_path).resolve()
    if not file_path.is_relative_to(root) or not file_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File missing from library folder")
    return FileResponse(file_path, media_type="application/pdf", filename=file_path.name)
