from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..deps import get_current_user, get_db, get_library_with_role
from ..models import Annotation, AnnotationComment, Paper, Role, User
from ..schemas import (
    AnnotationCommentIn,
    AnnotationCommentOut,
    AnnotationIn,
    AnnotationOut,
)

paper_router = APIRouter(prefix="/api/papers", tags=["annotations"])
router = APIRouter(prefix="/api/annotations", tags=["annotations"])


def _check_paper_access(db: Session, user: User, paper_id: int) -> Paper:
    paper = db.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    get_library_with_role(db, user, paper.library_id, Role.viewer)
    return paper


def _annotation_out(db: Session, annotation: Annotation) -> AnnotationOut:
    comments = db.scalars(
        select(AnnotationComment)
        .options(selectinload(AnnotationComment.user))
        .where(AnnotationComment.annotation_id == annotation.id)
        .order_by(AnnotationComment.created_at, AnnotationComment.id)
    ).all()
    out = AnnotationOut.model_validate(annotation)
    out.rects = annotation.rects
    out.comments = [AnnotationCommentOut.model_validate(c) for c in comments]
    return out


@paper_router.get("/{paper_id}/annotations", response_model=list[AnnotationOut])
def list_annotations(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """All highlights on the paper — shared across everyone with access,
    like comments on a shared document."""
    _check_paper_access(db, user, paper_id)
    annotations = db.scalars(
        select(Annotation)
        .options(selectinload(Annotation.user))
        .where(Annotation.paper_id == paper_id)
        .order_by(Annotation.page, Annotation.id)
    ).all()
    return [_annotation_out(db, a) for a in annotations]


@paper_router.post(
    "/{paper_id}/annotations", response_model=AnnotationOut, status_code=201
)
def create_annotation(
    paper_id: int,
    req: AnnotationIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _check_paper_access(db, user, paper_id)
    for rect in req.rects:
        if len(rect) != 4:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Rects need 4 values")
    annotation = Annotation(
        paper_id=paper_id,
        user_id=user.id,
        page=req.page,
        quote=req.quote[:2000],
        color=req.color,
    )
    annotation.rects = req.rects
    db.add(annotation)
    db.flush()
    if req.comment and req.comment.strip():
        db.add(
            AnnotationComment(
                annotation_id=annotation.id, user_id=user.id, content=req.comment.strip()
            )
        )
    db.commit()
    db.refresh(annotation)
    return _annotation_out(db, annotation)


def _get_annotation(db: Session, user: User, annotation_id: int) -> Annotation:
    annotation = db.get(Annotation, annotation_id)
    if annotation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Annotation not found")
    _check_paper_access(db, user, annotation.paper_id)
    return annotation


@router.delete("/{annotation_id}", status_code=204)
def delete_annotation(
    annotation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    annotation = _get_annotation(db, user, annotation_id)
    if annotation.user_id != user.id and not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the author can delete a highlight")
    for comment in db.scalars(
        select(AnnotationComment).where(AnnotationComment.annotation_id == annotation.id)
    ):
        db.delete(comment)
    db.delete(annotation)
    db.commit()


@router.post(
    "/{annotation_id}/comments", response_model=AnnotationOut, status_code=201
)
def add_comment(
    annotation_id: int,
    req: AnnotationCommentIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    annotation = _get_annotation(db, user, annotation_id)
    db.add(
        AnnotationComment(
            annotation_id=annotation.id, user_id=user.id, content=req.content.strip()
        )
    )
    db.commit()
    return _annotation_out(db, annotation)


@router.delete("/{annotation_id}/comments/{comment_id}", status_code=204)
def delete_comment(
    annotation_id: int,
    comment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    annotation = _get_annotation(db, user, annotation_id)
    comment = db.get(AnnotationComment, comment_id)
    if comment is None or comment.annotation_id != annotation.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Comment not found")
    if comment.user_id != user.id and not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the author can delete a comment")
    db.delete(comment)
    db.commit()
