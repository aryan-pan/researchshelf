"""Paper summaries (see ``study.py``)."""


from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import llm, study
from ..config import Settings
from ..deps import get_current_user, get_db, get_paper_with_role, get_settings_dep
from ..models import Paper, PaperSummary, Role, User, utcnow
from ..schemas import (
    JobOut,
    SummaryStatus,
)
from ..server_settings import all_settings

router = APIRouter(prefix="/api", tags=["study"])


def _ready(db: Session) -> tuple[dict, bool, str]:
    conf = all_settings(db)
    ready, reason = llm.readiness(conf)
    return conf, ready, reason


# ------------------------------------------------------------------ summaries


@router.get("/papers/{paper_id}/summary", response_model=SummaryStatus)
def get_summary(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf, ready, reason = _ready(db)
    row = db.scalar(select(PaperSummary).where(PaperSummary.paper_id == paper.id))
    author = db.get(User, row.created_by) if row and row.created_by else None
    return {
        "summary": row.content if row else None,
        "model": row.model if row else "",
        "created_at": row.created_at if row else None,
        "created_by_name": author.name if author else "",
        "ready": ready, "reason": reason,
        "remote": ready and llm.is_remote(conf),
        "endpoint_host": llm.endpoint_host(conf) if ready else "",
    }


@router.post("/papers/{paper_id}/summary", response_model=JobOut, status_code=202)
def make_summary(
    paper_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Write (or rewrite) the paper's summary with the writing-assistant
    model, from the paper's own text. A background job."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf, ready, reason = _ready(db)
    if not ready:
        raise HTTPException(422, reason)
    data_dir, user_id, pid = settings.data_dir, user.id, paper.id

    def work(job_db: Session) -> dict:
        job_paper = job_db.get(Paper, pid)
        text = study.paper_text(job_db, job_paper, data_dir, study.SUMMARY_CHARS)
        try:
            content = study.summarize(conf, job_paper.title, text)
        except llm.LLMError as exc:
            return {"ok": False, "error": str(exc)}
        if not content:
            return {"ok": False, "error": "The model returned an empty summary."}
        row = job_db.scalar(select(PaperSummary).where(PaperSummary.paper_id == pid))
        if row is None:
            row = PaperSummary(paper_id=pid, content="")
            job_db.add(row)
        row.content = content
        row.model = conf.get("llm_model") or ""
        row.created_by = user_id
        row.created_at = utcnow()
        job_db.commit()
        return {"ok": True, "error": ""}

    return request.app.state.jobs.start("summary", 0, work, user_id=user.id)


@router.delete("/papers/{paper_id}/summary", status_code=204)
def delete_summary(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = get_paper_with_role(db, user, paper_id, Role.editor)
    row = db.scalar(select(PaperSummary).where(PaperSummary.paper_id == paper.id))
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=204)
