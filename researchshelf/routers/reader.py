"""Reader extras: the paper's text for the reflowable text view, an area
snapshot transcribed by the caller's model (an equation into LaTeX, a table
into CSV; see ``readerview``), and how the paper is cited by others in its
library (``citecontext``)."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from .. import citecontext, explain, llm, readerview
from ..config import Settings
from ..deps import get_current_user, get_db, get_paper_with_role, get_settings_dep
from ..models import Paper, Role, User
from ..schemas import CitationContextIn, JobOut

router = APIRouter(prefix="/api", tags=["reader"])
MAX_PNG = 5 * 1024 * 1024


@router.get("/papers/{paper_id}/text")
def paper_text(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """The paper's text as paragraphs per page, for reading without the PDF
    layout. Empty when the file has no extractable text."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    if not paper.file_path:
        return {"pages": []}
    return {"pages": readerview.page_texts(paper, settings.data_dir)}


@router.post("/papers/{paper_id}/transcribe", response_model=JobOut, status_code=202)
async def transcribe_area(
    paper_id: int,
    request: Request,
    file: UploadFile = File(...),
    target: str = Form("latex"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Transcribe an area snapshot (PNG) with the caller's model, which must
    read images: ``target`` latex for an equation, csv for a table. A
    background job whose report carries ``text``."""
    get_paper_with_role(db, user, paper_id, Role.viewer)
    if target not in readerview.TARGETS:
        raise HTTPException(422, "target must be latex or csv.")
    png = await _png(file)
    conf = llm.for_user(db, user.id)
    ready, reason = llm.readiness(conf)
    if not ready:
        raise HTTPException(422, reason)

    def work(_db: Session) -> dict:
        try:
            text = readerview.transcribe_area(conf, png, target)
        except llm.LLMError as exc:
            return {"ok": False, "error": str(exc), "target": target}
        return {"ok": True, "error": "", "target": target, "text": text}

    return request.app.state.jobs.start("transcribe", 0, work, user_id=user.id)


async def _png(file: UploadFile) -> bytes:
    png = await file.read(MAX_PNG + 1)
    if len(png) > MAX_PNG or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(422, "Send the area as a PNG image under 5 MB.")
    return png


@router.post("/papers/{paper_id}/explain-area", response_model=JobOut, status_code=202)
async def explain_area(
    paper_id: int,
    request: Request,
    file: UploadFile = File(...),
    mode: str = Form("explain"),
    page: int | None = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Explain an area snapshot (PNG) — a figure, chart or diagram — with
    the caller's model, which must read images, using the text of ``page``
    for its caption and discussion. ``mode`` is explain or simplify. A
    background job whose report carries ``answer``."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    if mode not in explain.AREA_MODES:
        raise HTTPException(422, "mode must be explain or simplify.")
    png = await _png(file)
    conf = llm.for_user(db, user.id)
    ready, reason = llm.readiness(conf)
    if not ready:
        raise HTTPException(422, reason)
    pid, data_dir = paper.id, settings.data_dir

    def work(job_db: Session) -> dict:
        job_paper = job_db.get(Paper, pid)
        context = explain.page_context(job_db, job_paper, data_dir, page)
        try:
            answer = explain.explain_area(conf, job_paper.title, png, context, mode)
        except llm.LLMError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "error": "", "answer": answer, "model": llm.model_name(conf),
                "provider": llm.provider_label(conf)}

    return request.app.state.jobs.start("explain", 0, work, user_id=user.id)


@router.post("/papers/{paper_id}/citation-contexts", response_model=JobOut, status_code=202)
def citation_contexts(
    paper_id: int,
    body: CitationContextIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """The sentences in which other papers of this library cite this one,
    labelled supports / contrasts / mentions by the caller's model when
    ``classify`` is set and a model is available. A background job."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf = llm.for_user(db, user.id) if body.classify else None
    ready = bool(conf) and llm.readiness(conf)[0]
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        target = job_db.get(Paper, paper.id)
        items = citecontext.contexts(job_db, target, data_dir)
        classified = citecontext.classify(conf, target.title, items) if ready else False
        return {"items": items, "classified": classified}

    return request.app.state.jobs.start("citation-contexts", paper.library_id, work,
                                        user_id=user.id)
