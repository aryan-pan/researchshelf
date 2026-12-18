from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import fts, integrity, itemtypes, journal, ocr, retractionwatch, tts
from ..annotated_pdf import annotated_pdf
from ..bibtex import paper_to_bibtex
from ..citations import replace_references
from ..config import Settings
from ..deps import (
    get_current_user,
    get_db,
    get_library_with_role,
    get_project_with_role,
    get_settings_dep,
    resolve_token,
)
from ..ingest import (
    ATTACHMENTS_DIR,
    attach_pdf,
    safe_filename,
    set_paper_tags,
    sha256_bytes,
    unique_destination,
)
from ..models import (
    Collection,
    CollectionPaper,
    ListeningPosition,
    Note,
    Paper,
    PaperAudio,
    PaperFile,
    PaperOcr,
    PaperReference,
    PaperTag,
    ProjectPaper,
    ReadingState,
    RetractionStatus,
    Role,
    SuggestionStatus,
    Tag,
    User,
    utcnow,
)
from ..removal import delete_paper
from ..schemas import (
    ItemTypeOut,
    JobOut,
    ListeningPositionIn,
    ListeningPositionOut,
    NoteIn,
    NoteOut,
    NoticeOut,
    OcrStatusOut,
    PaperAudioOut,
    PaperBulkIn,
    PaperBulkResult,
    PaperFileOut,
    PaperLinks,
    PaperOcrOut,
    PaperOut,
    PaperPatch,
    PublishedUpdateOut,
    ReadingStateIn,
    ReadingStateOut,
    ReferenceIn,
    ReferencesPutResult,
    TagsPut,
)
from ..server_settings import all_settings, oversized_upload

router = APIRouter(prefix="/api/papers", tags=["papers"])


def _get_paper(db: Session, user: User, paper_id: int, minimum: Role) -> Paper:
    paper = db.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    get_library_with_role(db, user, paper.library_id, minimum)
    return paper


def _paper_out(db: Session, paper: Paper) -> PaperOut:
    """PaperOut plus the cached research-integrity signals (retraction
    status, external cited-by count) for this one paper."""
    out = PaperOut.model_validate(paper)
    retraction = integrity.retractions_for(db, [paper.id]).get(paper.id)
    if retraction is not None:
        out.retracted = retraction.status == RetractionStatus.retracted
        out.retraction_source_url = retraction.source_url
        out.retraction_checked_at = retraction.checked_at
        out.retraction_source = retraction.source
    if paper.doi:
        out.notices = [NoticeOut(**n) for n in retractionwatch.notices_for(
            db, [paper.doi]).get(paper.doi.lower(), [])]
    metric = integrity.citation_metrics_for(db, [paper.id]).get(paper.id)
    if metric is not None:
        out.cited_by_count = metric.cited_by_count
        out.cited_by_checked_at = metric.checked_at
    itemtypes.decorate(out, itemtypes.details_for(db, [paper.id]).get(paper.id))
    return out


def paper_out(db: Session, paper: Paper) -> PaperOut:
    return _paper_out(db, paper)


@router.get("/{paper_id}", response_model=PaperOut)
def get_paper(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = _get_paper(db, user, paper_id, Role.viewer)
    return _paper_out(db, paper)


@router.patch("/{paper_id}", response_model=PaperOut)
def patch_paper(
    paper_id: int,
    req: PaperPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = _get_paper(db, user, paper_id, Role.editor)
    updates = req.model_dump(exclude_unset=True)
    item_type = updates.pop("item_type", None)
    details = updates.pop("details", None)
    if item_type is not None and item_type not in itemtypes.TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown item type")
    if details:
        _, current = itemtypes.type_and_fields(
            itemtypes.details_for(db, [paper.id]).get(paper.id)
        )
        try:
            details = itemtypes.check_typed_fields(details, current)
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, itemtypes.field_error("isbn", str(exc))
            ) from exc
    fields = list(updates) + (["details"] if item_type is not None or details else [])
    before = journal.snapshot(db, [paper], fields)
    for field, value in updates.items():
        setattr(paper, field, value)
    if item_type is not None or details:
        itemtypes.set_details(db, paper, item_type, details)
    if updates or item_type is not None or details:
        paper.metadata_source = "manual"
    op = journal.record(db, user, paper.library_id, "edit", "", before, [paper])
    if op is not None:
        changed = list(dict.fromkeys(c["field"] for c in journal.changes(op)))
        op.summary = (f"Edited the {journal.describe_fields(changed)} of "
                      f"{journal.paper_title(paper)}")
    db.commit()
    db.refresh(paper)
    return _paper_out(db, paper)


@router.get("/{paper_id}/file")
def get_paper_file(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = _get_paper(db, user, paper_id, Role.viewer)
    if not paper.file_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This entry has no PDF yet")
    root = Path(paper.library.folder_path).resolve()
    file_path = (root / paper.file_path).resolve()
    if not file_path.is_relative_to(root) or not file_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File missing from library folder")
    return FileResponse(file_path, media_type="application/pdf", filename=file_path.name)


@router.post("/{paper_id}/file", response_model=PaperOut)
def attach_paper_file(
    paper_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Attach the PDF to a metadata-only entry."""
    paper = _get_paper(db, user, paper_id, Role.editor)
    if paper.file_path:
        raise HTTPException(409, "This paper already has a PDF.")
    if refusal := oversized_upload(db, [file]):
        raise HTTPException(413, refusal)
    content = file.file.read()
    if not content.startswith(b"%PDF"):
        raise HTTPException(422, "Not a valid PDF file.")
    filename = file.filename or f"{paper.title[:80]}.pdf"
    if attach_pdf(db, paper, content, filename) is None:
        raise HTTPException(409, "This PDF is already another paper in the library.")
    db.commit()
    db.refresh(paper)
    return paper


@router.get("/{paper_id}/export.pdf")
def export_annotated_pdf(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The paper's PDF with all shared highlights embedded as standard PDF
    annotations (comments in the popup notes) — readable in Acrobat,
    Zotero, or any tablet reader."""
    paper = _get_paper(db, user, paper_id, Role.viewer)
    if not paper.file_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This entry has no PDF yet")
    root = Path(paper.library.folder_path).resolve()
    pdf_path = (root / paper.file_path).resolve()
    if not pdf_path.is_relative_to(root) or not pdf_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File missing from library folder")
    content = annotated_pdf(db, paper, pdf_path)
    filename = f"{Path(paper.file_path).stem}-annotated.pdf"
    return Response(
        content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/{paper_id}/audio", response_model=JobOut, status_code=202)
def generate_audio(
    paper_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Narrate the paper with the configured text-to-speech provider, as a
    background job; poll GET /api/jobs/{id}."""
    paper = _get_paper(db, user, paper_id, Role.editor)
    conf = all_settings(db)
    ready, reason = tts.readiness(conf)
    if not ready:
        raise HTTPException(422, reason)
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        job_paper = job_db.get(Paper, paper_id)
        return tts.generate_paper_audio(job_db, job_paper, all_settings(job_db), data_dir)

    return request.app.state.jobs.start("tts", paper.library_id, work)


@router.get("/{paper_id}/audio", response_model=PaperAudioOut | None)
def get_audio(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    audio = db.scalar(select(PaperAudio).where(PaperAudio.paper_id == paper_id))
    if audio is None:
        return None
    out = PaperAudioOut.model_validate(audio)
    out.media_type = "audio/wav" if audio.file_path.endswith(".wav") else "audio/mpeg"
    return out


@router.get("/{paper_id}/audio/file")
def get_audio_file(
    paper_id: int,
    request: Request,
    token: str = "",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    """Stream the narration. Accepts the token as a query parameter because
    the browser's <audio> element cannot send an Authorization header (and
    range requests for seeking must come from the element itself)."""
    auth_header = request.headers.get("authorization", "")
    raw = token or auth_header.removeprefix("Bearer ").strip()
    user = resolve_token(db, raw) if raw else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    _get_paper(db, user, paper_id, Role.viewer)
    audio = db.scalar(select(PaperAudio).where(PaperAudio.paper_id == paper_id))
    file_path = (settings.data_dir / audio.file_path) if audio else None
    if file_path is None or not file_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No narration for this paper yet")
    media_type = "audio/wav" if audio.file_path.endswith(".wav") else "audio/mpeg"
    return FileResponse(file_path, media_type=media_type)


@router.get("/{paper_id}/audio/transcript", response_class=PlainTextResponse)
def get_audio_transcript(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """The exact text that was narrated. The reader maps a clicked passage
    to its offset here, then seeks the audio proportionally."""
    _get_paper(db, user, paper_id, Role.viewer)
    audio = db.scalar(select(PaperAudio).where(PaperAudio.paper_id == paper_id))
    path = (settings.data_dir / audio.file_path).with_suffix(".txt") if audio else None
    if path is None or not path.is_file():
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No transcript for this narration (regenerate to get one)",
        )
    return PlainTextResponse(path.read_text(encoding="utf-8"))


@router.delete("/{paper_id}/audio", status_code=204)
def delete_audio(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    _get_paper(db, user, paper_id, Role.editor)
    audio = db.scalar(select(PaperAudio).where(PaperAudio.paper_id == paper_id))
    if audio is not None:
        file_path = settings.data_dir / audio.file_path
        file_path.unlink(missing_ok=True)
        file_path.with_suffix(".txt").unlink(missing_ok=True)
        db.delete(audio)
        tts.forget_positions(db, paper_id)
        db.commit()


@router.get("/{paper_id}/audio/position", response_model=ListeningPositionOut)
def get_listening_position(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Where the caller stopped listening, on any device (0 if nowhere)."""
    _get_paper(db, user, paper_id, Role.viewer)
    row = db.scalar(
        select(ListeningPosition).where(
            ListeningPosition.paper_id == paper_id, ListeningPosition.user_id == user.id
        )
    )
    return ListeningPositionOut(seconds=row.seconds if row else 0.0,
                                updated_at=row.updated_at if row else None)


@router.put("/{paper_id}/audio/position", response_model=ListeningPositionOut)
def put_listening_position(
    paper_id: int,
    req: ListeningPositionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    row = db.scalar(
        select(ListeningPosition).where(
            ListeningPosition.paper_id == paper_id, ListeningPosition.user_id == user.id
        )
    )
    if row is None:
        row = ListeningPosition(paper_id=paper_id, user_id=user.id)
        db.add(row)
    row.seconds = req.seconds
    row.updated_at = utcnow()
    db.commit()
    return ListeningPositionOut(seconds=row.seconds, updated_at=row.updated_at)


@router.get("/{paper_id}/ocr", response_model=OcrStatusOut)
def get_ocr_status(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Whether this paper has searchable text yet, and whether OCR can
    run on this server if not."""
    paper = _get_paper(db, user, paper_id, Role.viewer)
    has_text = paper.id in fts.indexed_paper_ids(db)
    record = db.scalar(select(PaperOcr).where(PaperOcr.paper_id == paper.id))
    available, reason = ocr.readiness(db)
    return OcrStatusOut(
        has_text=has_text,
        ocr=PaperOcrOut.model_validate(record) if record else None,
        available=available,
        reason=reason,
    )


@router.post("/{paper_id}/ocr", response_model=JobOut, status_code=202)
def run_ocr(
    paper_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Recognize text in a scanned PDF and index it for search, as a
    background job; poll GET /api/jobs/{id}."""
    paper = _get_paper(db, user, paper_id, Role.editor)
    available, reason = ocr.readiness(db)
    if not available:
        raise HTTPException(422, reason)
    if not paper.file_path:
        raise HTTPException(422, "This paper has no PDF to OCR.")
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        job_paper = job_db.get(Paper, paper_id)
        return ocr.run_ocr(job_db, job_paper, data_dir)

    return request.app.state.jobs.start("ocr", paper.library_id, work)


@router.delete("/{paper_id}/ocr", status_code=204)
def delete_ocr(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    paper = _get_paper(db, user, paper_id, Role.editor)
    ocr.delete_ocr(db, paper, settings.data_dir)


attachments_router = APIRouter(prefix="/api/attachments", tags=["papers"])
types_router = APIRouter(prefix="/api/item-types", tags=["papers"])


@types_router.get("", response_model=list[ItemTypeOut])
def list_item_types(user: User = Depends(get_current_user)):
    """The kinds of item an entry can be, each with the label of its venue
    field and the extra fields it has, in the order a picker shows them."""
    return itemtypes.schema()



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
        paper_to_bibtex(paper, set(), itemtypes.details_for(db, [paper.id]).get(paper.id))
        + "\n",
        media_type="application/x-bibtex",
    )


@router.get("/{paper_id}/tags", response_model=list[str])
def get_tags(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.viewer)
    return db.scalars(
        select(Tag.name)
        .join(PaperTag, PaperTag.tag_id == Tag.id)
        .where(PaperTag.paper_id == paper_id)
        .order_by(Tag.name)
    ).all()


@router.put("/{paper_id}/tags", response_model=list[str])
def put_tags(
    paper_id: int,
    req: TagsPut,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = _get_paper(db, user, paper_id, Role.editor)
    before = journal.snapshot(db, [paper], ["tags"])
    set_paper_tags(db, paper, req.tags)
    journal.record(db, user, paper.library_id, "tags",
                   f"Changed the tags of {journal.paper_title(paper)}", before, [paper])
    db.commit()
    return get_tags(paper_id, db, user)


@router.get("/{paper_id}/links", response_model=PaperLinks)
def paper_links(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """How this paper connects within its library: stored references that
    match other papers, and papers whose references match this one."""
    paper = _get_paper(db, user, paper_id, Role.viewer)
    library_papers = db.scalars(
        select(Paper).where(Paper.library_id == paper.library_id)
    ).all()
    by_doi = {p.doi.lower(): p for p in library_papers if p.doi}
    by_arxiv = {p.arxiv_id: p for p in library_papers if p.arxiv_id}

    references, matched_ref_ids = [], set()
    refs = db.scalars(
        select(PaperReference).where(PaperReference.paper_id == paper.id)
    ).all()
    for ref in refs:
        target = None
        if ref.doi and ref.doi.lower() in by_doi:
            target = by_doi[ref.doi.lower()]
        elif ref.arxiv_id and ref.arxiv_id in by_arxiv:
            target = by_arxiv[ref.arxiv_id]
        if target and target.id != paper.id and target.id not in matched_ref_ids:
            matched_ref_ids.add(target.id)
            references.append(target)

    cited_by_query = select(PaperReference.paper_id).where(
        PaperReference.paper_id.in_([p.id for p in library_papers])
    )
    conditions = []
    if paper.doi:
        conditions.append(func.lower(PaperReference.doi) == paper.doi.lower())
    if paper.arxiv_id:
        conditions.append(PaperReference.arxiv_id == paper.arxiv_id)
    cited_by = []
    if conditions:
        citing_ids = set(
            db.scalars(cited_by_query.where(or_(*conditions))).all()
        ) - {paper.id}
        cited_by = [p for p in library_papers if p.id in citing_ids]

    return PaperLinks(
        references=references,
        cited_by=cited_by,
        external_reference_count=len(refs) - len(references),
    )


@router.get("/{paper_id}/collections", response_model=list[int])
def paper_collections(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Ids of the collections this paper belongs to."""
    _get_paper(db, user, paper_id, Role.viewer)
    return db.scalars(
        select(CollectionPaper.collection_id).where(CollectionPaper.paper_id == paper_id)
    ).all()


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
    if refusal := oversized_upload(db, files):
        raise HTTPException(413, refusal)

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


@router.get("/{paper_id}/published-update", response_model=PublishedUpdateOut | None)
def get_published_update(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """A detected peer-reviewed version of this arXiv paper, if the
    library's preprint sweep found one and it hasn't been accepted or
    dismissed."""
    _get_paper(db, user, paper_id, Role.viewer)
    update = integrity.published_update_for(db, paper_id)
    if update is None or update.status != SuggestionStatus.pending:
        return None
    return update


@router.post("/{paper_id}/published-update/accept", response_model=PaperOut)
def accept_published_update(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fill in the detected DOI/venue/year — an explicit, user-initiated
    write, never automatic."""
    paper = _get_paper(db, user, paper_id, Role.editor)
    update = integrity.published_update_for(db, paper_id)
    if update is None or update.status != SuggestionStatus.pending:
        raise HTTPException(404, "No pending published-version update for this paper.")
    before = journal.snapshot(db, [paper], ["doi", "venue", "year"])
    paper.doi = update.doi
    if update.venue:
        paper.venue = update.venue
    if update.year:
        paper.year = update.year
    paper.metadata_source = "manual"
    update.status = SuggestionStatus.accepted
    journal.record(db, user, paper.library_id, "edit",
                   f"Filled in the published version of {journal.paper_title(paper)}",
                   before, [paper])
    db.commit()
    db.refresh(paper)
    return _paper_out(db, paper)


@router.post("/{paper_id}/published-update/dismiss", status_code=204)
def dismiss_published_update(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _get_paper(db, user, paper_id, Role.editor)
    update = integrity.published_update_for(db, paper_id)
    if update is not None:
        update.status = SuggestionStatus.dismissed
        db.commit()


@router.delete("/{paper_id}", status_code=204)
def delete_one_paper(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Delete a paper with its highlights, notes, tags and derived files.
    Library editors may delete. Files in a folder the user chose stay on
    disk and won't be re-imported by scans."""
    paper = _get_paper(db, user, paper_id, Role.editor)
    delete_paper(db, paper, settings.data_dir)
    db.commit()


_BULK_ROLE = {
    "delete": Role.editor,
    "set_status": Role.viewer,
    "add_tags": Role.editor,
    "remove_tags": Role.editor,
    "add_to_collection": Role.editor,
    "remove_from_collection": Role.editor,
    "add_to_project": Role.viewer,
    # Project editors may drop any paper from their project, including ones
    # from libraries they can't open.
    "remove_from_project": None,
}


@router.post("/bulk", response_model=PaperBulkResult)
def bulk_papers(
    req: PaperBulkIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Apply one action to many papers in a single transaction. Every paper
    must exist and allow the action, otherwise nothing changes (404)."""
    ids = list(dict.fromkeys(req.paper_ids))
    papers = {p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_(ids)))}
    if len(papers) != len(ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Some papers were not found")
    checked: set[int] = set()
    for paper in papers.values():
        if _BULK_ROLE[req.action] is not None and paper.library_id not in checked:
            get_library_with_role(db, user, paper.library_id, _BULK_ROLE[req.action])
            checked.add(paper.library_id)
    ordered = [papers[i] for i in ids]

    if req.action == "delete":
        for paper in ordered:
            delete_paper(db, paper, settings.data_dir)
    elif req.action == "set_status":
        if req.status is None:
            raise HTTPException(422, "Choose a reading status.")
        states = {
            s.paper_id: s
            for s in db.scalars(
                select(ReadingState).where(
                    ReadingState.user_id == user.id, ReadingState.paper_id.in_(ids)
                )
            )
        }
        for paper in ordered:
            state = states.get(paper.id)
            if state is None:
                db.add(ReadingState(user_id=user.id, paper_id=paper.id, status=req.status))
            else:
                state.status = req.status
    elif req.action in ("add_tags", "remove_tags"):
        wanted = [" ".join(t.split()) for t in req.tags if t.strip()]
        if not wanted:
            raise HTTPException(422, "Enter at least one tag.")
        lowered = {t.lower() for t in wanted}
        before = journal.snapshot(db, ordered, ["tags"])
        for paper in ordered:
            current = list(
                db.scalars(
                    select(Tag.name)
                    .join(PaperTag, PaperTag.tag_id == Tag.id)
                    .where(PaperTag.paper_id == paper.id)
                )
            )
            if req.action == "add_tags":
                names = current + wanted
            else:
                names = [t for t in current if t.lower() not in lowered]
            set_paper_tags(db, paper, names)
        quoted = ", ".join(f"“{t}”" for t in wanted)
        _journal_bulk(db, user, ordered, before, lambda n: (
            f"Added {quoted} to the tags of {n}" if req.action == "add_tags"
            else f"Removed {quoted} from the tags of {n}"
        ))
    elif req.action in ("add_to_collection", "remove_from_collection"):
        collection = db.get(Collection, req.collection_id) if req.collection_id else None
        if collection is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not found")
        get_library_with_role(db, user, collection.library_id, Role.editor)
        if any(p.library_id != collection.library_id for p in ordered):
            raise HTTPException(422, "A collection can only hold papers from its own library.")
        links = {
            link.paper_id: link
            for link in db.scalars(
                select(CollectionPaper).where(
                    CollectionPaper.collection_id == collection.id,
                    CollectionPaper.paper_id.in_(ids),
                )
            )
        }
        before = journal.snapshot(db, ordered, [f"collection:{collection.id}"])
        for paper in ordered:
            if req.action == "add_to_collection" and paper.id not in links:
                db.add(CollectionPaper(collection_id=collection.id, paper_id=paper.id))
            elif req.action == "remove_from_collection" and paper.id in links:
                db.delete(links[paper.id])
        _journal_bulk(db, user, ordered, before, lambda n: (
            f"Added {n} to {collection.name}" if req.action == "add_to_collection"
            else f"Removed {n} from {collection.name}"
        ))
    else:
        if req.project_id is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
        project = get_project_with_role(db, user, req.project_id, Role.editor)
        links = {
            link.paper_id: link
            for link in db.scalars(
                select(ProjectPaper).where(
                    ProjectPaper.project_id == project.id, ProjectPaper.paper_id.in_(ids)
                )
            )
        }
        if req.action == "remove_from_project" and len(links) != len(ordered):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Some papers are not in this project")
        for paper in ordered:
            if req.action == "add_to_project" and paper.id not in links:
                db.add(ProjectPaper(project_id=project.id, paper_id=paper.id))
            elif req.action == "remove_from_project" and paper.id in links:
                db.delete(links[paper.id])
    db.commit()
    return PaperBulkResult(action=req.action, count=len(ordered))


def _journal_bulk(db: Session, user: User, papers: list[Paper], before: dict, summary) -> None:
    """Record a bulk tag or collection change in each library's journal, so
    it can be undone like any other edit."""
    by_library: dict[int, list[Paper]] = {}
    for paper in papers:
        by_library.setdefault(paper.library_id, []).append(paper)
    for library_id, group in by_library.items():
        ids = {p.id for p in group}
        part = {key: value for key, value in before.items() if key[0] in ids}
        op = journal.record(db, user, library_id, "batch", "", part, group)
        if op is not None:
            changed = len({c["paper_id"] for c in journal.changes(op)})
            op.summary = summary(f"{changed} paper{'' if changed == 1 else 's'}")[:300]
