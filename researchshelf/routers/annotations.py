from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..claims import delete_annotation_evidence
from ..config import Settings
from ..deps import get_current_user, get_db, get_paper_with_role, get_settings_dep
from ..models import (
    Annotation,
    AnnotationArea,
    AnnotationComment,
    Flashcard,
    Paper,
    Role,
    User,
)
from ..notify import library_member_ids, notify
from ..schemas import (
    AnnotationCommentIn,
    AnnotationCommentOut,
    AnnotationIn,
    AnnotationOut,
)

paper_router = APIRouter(prefix="/api/papers", tags=["annotations"])
router = APIRouter(prefix="/api/annotations", tags=["annotations"])


def _check_paper_access(db: Session, user: User, paper_id: int) -> Paper:
    return get_paper_with_role(db, user, paper_id, Role.viewer)


def _comments_for(db: Session, annotation_ids: list[int]) -> dict[int, list[AnnotationComment]]:
    """Comments grouped by annotation, in one query — a reader opening a
    heavily-highlighted paper would otherwise issue one query per highlight."""
    if not annotation_ids:
        return {}
    grouped: dict[int, list[AnnotationComment]] = {}
    for comment in db.scalars(
        select(AnnotationComment)
        .options(selectinload(AnnotationComment.user))
        .where(AnnotationComment.annotation_id.in_(annotation_ids))
        .order_by(AnnotationComment.created_at, AnnotationComment.id)
    ):
        grouped.setdefault(comment.annotation_id, []).append(comment)
    return grouped


AREA_DIR = "annotations"
MAX_AREA_IMAGE = 5 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _areas_for(db: Session, annotation_ids: list[int]) -> dict[int, AnnotationArea]:
    if not annotation_ids:
        return {}
    return {
        a.annotation_id: a
        for a in db.scalars(
            select(AnnotationArea).where(AnnotationArea.annotation_id.in_(annotation_ids))
        )
    }


def _annotation_out(
    db: Session,
    annotation: Annotation,
    comments: list[AnnotationComment] | None = None,
    areas: dict[int, AnnotationArea] | None = None,
) -> AnnotationOut:
    if comments is None:
        comments = _comments_for(db, [annotation.id]).get(annotation.id, [])
    if areas is None:
        areas = _areas_for(db, [annotation.id])
    out = AnnotationOut.model_validate(annotation)
    out.rects = annotation.rects
    out.comments = [AnnotationCommentOut.model_validate(c) for c in comments]
    area = areas.get(annotation.id)
    if area is not None:
        out.kind = "area"
        out.has_image = bool(area.image_path)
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
    ids = [a.id for a in annotations]
    by_annotation = _comments_for(db, ids)
    areas = _areas_for(db, ids)
    return [_annotation_out(db, a, by_annotation.get(a.id, []), areas) for a in annotations]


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
    if req.kind == "area" and len(req.rects) != 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "An area is one rectangle")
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
    if req.kind == "area":
        db.add(AnnotationArea(annotation_id=annotation.id))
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


@router.put("/{annotation_id}/image", response_model=AnnotationOut)
async def upload_area_image(
    annotation_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """The snapshot of an area highlight (PNG, from the reader)."""
    annotation = _get_annotation(db, user, annotation_id)
    if annotation.user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the author can set the image")
    area = db.scalar(select(AnnotationArea).where(AnnotationArea.annotation_id == annotation.id))
    if area is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Not an area highlight")
    data = await file.read(MAX_AREA_IMAGE + 1)
    if len(data) > MAX_AREA_IMAGE or not data.startswith(PNG_MAGIC):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Send a PNG under 5 MB")
    relative = f"{AREA_DIR}/area-{annotation.id}.png"
    target = settings.data_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    area.image_path = relative
    db.commit()
    return _annotation_out(db, annotation)


@router.get("/{annotation_id}/image")
def area_image(
    annotation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    annotation = _get_annotation(db, user, annotation_id)
    area = db.scalar(select(AnnotationArea).where(AnnotationArea.annotation_id == annotation.id))
    path = settings.data_dir / area.image_path if area and area.image_path else None
    if path is None or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No image for this highlight")
    return FileResponse(path, media_type="image/png")


def remove_area(db: Session, annotation_id: int, data_dir) -> None:
    """Delete an annotation's area row and snapshot, and unlink its cards."""
    area = db.scalar(select(AnnotationArea).where(AnnotationArea.annotation_id == annotation_id))
    if area is not None:
        if area.image_path:
            (data_dir / area.image_path).unlink(missing_ok=True)
        db.delete(area)
    for card in db.scalars(select(Flashcard).where(Flashcard.annotation_id == annotation_id)):
        card.annotation_id = None


@router.delete("/{annotation_id}", status_code=204)
def delete_annotation(
    annotation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    annotation = _get_annotation(db, user, annotation_id)
    if annotation.user_id != user.id and not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the author can delete a highlight")
    remove_area(db, annotation.id, settings.data_dir)
    for comment in db.scalars(
        select(AnnotationComment).where(AnnotationComment.annotation_id == annotation.id)
    ):
        db.delete(comment)
    delete_annotation_evidence(db, annotation.id)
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
    content = req.content.strip()
    db.add(AnnotationComment(annotation_id=annotation.id, user_id=user.id, content=content))
    _announce_reply(db, user, annotation, content)
    db.commit()
    return _annotation_out(db, annotation)


def _announce_reply(db: Session, user: User, annotation: Annotation, content: str) -> None:
    """Tell the highlight's author and everyone already in the thread, as
    long as they can still open the paper."""
    paper = db.get(Paper, annotation.paper_id)
    participants = {annotation.user_id} | set(
        db.scalars(
            select(AnnotationComment.user_id).where(
                AnnotationComment.annotation_id == annotation.id
            )
        )
    )
    members = set(library_member_ids(db, paper.library_id))
    admins = set(db.scalars(select(User.id).where(User.is_admin.is_(True))))
    recipients = participants & (members | admins)
    excerpt = content if len(content) <= 280 else content[:277] + "…"
    notify(
        db, recipients, "reply",
        f"{user.name} commented on “{paper.title}”",
        excerpt,
        f"/papers/{paper.id}/read?page={annotation.page}&hl={annotation.id}",
        actor_id=user.id,
    )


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
