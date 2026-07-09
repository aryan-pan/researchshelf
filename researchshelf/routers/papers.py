from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db, get_library_with_role
from ..models import Paper, ReadingState, Role, User
from ..schemas import PaperOut, PaperPatch, ReadingStateIn, ReadingStateOut

router = APIRouter(prefix="/api/papers", tags=["papers"])


def _get_paper(db: Session, user: User, paper_id: int, minimum: Role) -> Paper:
    paper = db.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    get_library_with_role(db, user, paper.library_id, minimum)
    return paper


@router.get("/{paper_id}", response_model=PaperOut)
def get_paper(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return _get_paper(db, user, paper_id, Role.viewer)


@router.patch("/{paper_id}", response_model=PaperOut)
def patch_paper(
    paper_id: int,
    req: PaperPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = _get_paper(db, user, paper_id, Role.editor)
    updates = req.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(paper, field, value)
    if updates:
        paper.metadata_source = "manual"
    db.commit()
    db.refresh(paper)
    return paper


@router.get("/{paper_id}/file")
def get_paper_file(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = _get_paper(db, user, paper_id, Role.viewer)
    root = Path(paper.library.folder_path).resolve()
    file_path = (root / paper.file_path).resolve()
    if not file_path.is_relative_to(root) or not file_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File missing from library folder")
    return FileResponse(file_path, media_type="application/pdf", filename=file_path.name)


@router.put("/{paper_id}/reading-state", response_model=ReadingStateOut)
def put_reading_state(
    paper_id: int,
    req: ReadingStateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    state = db.scalar(
        select(ReadingState).where(
            ReadingState.user_id == user.id, ReadingState.paper_id == paper_id
        )
    )
    if state is None:
        state = ReadingState(user_id=user.id, paper_id=paper_id)
        db.add(state)
    state.status = req.status
    state.page = req.page
    db.commit()
    db.refresh(state)
    return state


@router.get("/{paper_id}/reading-state", response_model=ReadingStateOut | None)
def get_reading_state(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    return db.scalar(
        select(ReadingState).where(
            ReadingState.user_id == user.id, ReadingState.paper_id == paper_id
        )
    )
