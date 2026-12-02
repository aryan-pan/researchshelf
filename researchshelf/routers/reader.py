"""Reader extras: the paper's text for the reflowable text view, and an
area snapshot transcribed by the caller's model: an equation into LaTeX, a
table into CSV (see ``readerview``)."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from .. import llm, readerview
from ..config import Settings
from ..deps import get_current_user, get_db, get_paper_with_role, get_settings_dep
from ..models import Role, User
from ..schemas import JobOut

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
    png = await file.read(MAX_PNG + 1)
    if len(png) > MAX_PNG or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(422, "Send the area as a PNG image under 5 MB.")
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
