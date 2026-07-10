from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..bibtex import paper_to_bibtex
from ..citations import replace_references
from ..deps import get_current_user, get_db, get_library_with_role
from ..ingest import ATTACHMENTS_DIR, safe_filename, sha256_bytes, unique_destination
from ..models import Note, Paper, PaperFile, PaperReference, ReadingState, Role, User
from ..schemas import (
    NoteIn,
    NoteOut,
    PaperFileOut,
    PaperOut,
    PaperPatch,
    ReadingStateIn,
    ReadingStateOut,
    ReferenceIn,
    ReferencesPutResult,
)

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


attachments_router = APIRouter(prefix="/api/attachments", tags=["papers"])


def _get_attachment(db: Session, user: User, attachment_id: int, minimum: Role) -> PaperFile:
    attachment = db.get(PaperFile, attachment_id)
    if attachment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Attachment not found")
    _get_paper(db, user, attachment.paper_id, minimum)
    return attachment


@attachments_router.get("/{attachment_id}/file")
def get_attachment_file(
    attachment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    attachment = _get_attachment(db, user, attachment_id, Role.viewer)
    paper = db.get(Paper, attachment.paper_id)
    root = Path(paper.library.folder_path).resolve()
    file_path = (root / attachment.file_path).resolve()
    if not file_path.is_relative_to(root) or not file_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File missing from library folder")
    return FileResponse(file_path, filename=attachment.filename)


@attachments_router.delete("/{attachment_id}", status_code=204)
def delete_attachment(
    attachment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    attachment = _get_attachment(db, user, attachment_id, Role.editor)
    paper = db.get(Paper, attachment.paper_id)
    root = Path(paper.library.folder_path).resolve()
    file_path = (root / attachment.file_path).resolve()
    if file_path.is_relative_to(root):
        file_path.unlink(missing_ok=True)
    db.delete(attachment)
    db.commit()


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


@router.get("/{paper_id}/export.bib", response_class=PlainTextResponse)
def export_paper_bibtex(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = _get_paper(db, user, paper_id, Role.viewer)
    return PlainTextResponse(
        paper_to_bibtex(paper, set()) + "\n", media_type="application/x-bibtex"
    )


@router.get("/{paper_id}/attachments", response_model=list[PaperFileOut])
def list_attachments(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    return db.scalars(
        select(PaperFile).where(PaperFile.paper_id == paper_id).order_by(PaperFile.added_at)
    ).all()


@router.post("/{paper_id}/attachments", response_model=list[PaperFileOut])
def add_attachments(
    paper_id: int,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Attach supplementary files to a paper (any file type). Duplicate
    content on the same paper is skipped."""
    paper = _get_paper(db, user, paper_id, Role.editor)
    library_root = Path(paper.library.folder_path).resolve()
    dest_root = library_root / ATTACHMENTS_DIR / f"paper-{paper.id}"

    created = []
    for upload in files:
        content = upload.file.read()
        if not content:
            continue
        file_hash = sha256_bytes(content)
        exists = db.scalar(
            select(PaperFile.id).where(
                PaperFile.paper_id == paper.id, PaperFile.file_sha256 == file_hash
            )
        )
        if exists:
            continue
        dest_root.mkdir(parents=True, exist_ok=True)
        filename = safe_filename(upload.filename, default="attachment")
        dest = unique_destination(dest_root, filename)
        dest.write_bytes(content)
        attachment = PaperFile(
            paper_id=paper.id,
            filename=filename,
            file_path=dest.relative_to(library_root).as_posix(),
            file_sha256=file_hash,
            file_size=len(content),
        )
        db.add(attachment)
        created.append(attachment)
    db.commit()
    for attachment in created:
        db.refresh(attachment)
    return created


@router.get("/{paper_id}/references", response_model=list[ReferenceIn])
def get_references(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    return db.scalars(
        select(PaperReference).where(PaperReference.paper_id == paper_id)
    ).all()


@router.put("/{paper_id}/references", response_model=ReferencesPutResult)
def put_references(
    paper_id: int,
    references: list[ReferenceIn],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Replace a paper's stored reference list. Open to agents and future
    extraction pipelines (e.g. GROBID) as well as the UI."""
    paper = _get_paper(db, user, paper_id, Role.editor)
    stored = replace_references(
        db, paper, [r.model_dump() for r in references], source="agent"
    )
    db.commit()
    return ReferencesPutResult(stored=stored)


@router.get("/{paper_id}/note", response_model=NoteOut | None)
def get_note(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    return db.scalar(
        select(Note).where(Note.user_id == user.id, Note.paper_id == paper_id)
    )


@router.put("/{paper_id}/note", response_model=NoteOut)
def put_note(
    paper_id: int,
    req: NoteIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    note = db.scalar(
        select(Note).where(Note.user_id == user.id, Note.paper_id == paper_id)
    )
    if note is None:
        note = Note(user_id=user.id, paper_id=paper_id)
        db.add(note)
    note.content_md = req.content_md
    db.commit()
    db.refresh(note)
    return note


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
