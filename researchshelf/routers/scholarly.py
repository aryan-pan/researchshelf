"""Open scholarly data about any work: cached OpenAlex metrics and the
Semantic Scholar summary, and how the work sits on the caller's shelf."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .. import scholarly
from ..deps import get_current_user, get_db
from ..models import User
from ..schemas import JobOut, ScholarlyOut, ScholarlyRefresh

router = APIRouter(prefix="/api/scholarly", tags=["scholarly"])


def _ids(doi: str | None, arxiv_id: str | None) -> tuple[str | None, str | None]:
    doi = (doi or "").strip() or None
    arxiv_id = (arxiv_id or "").strip() or None
    if not doi and not arxiv_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give a DOI or an arXiv id")
    return doi, arxiv_id


@router.get("", response_model=ScholarlyOut)
def get_work(
    doi: str | None = None,
    arxiv_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """What is cached about a work. Never calls out; ``pending`` names the
    sources a refresh would ask."""
    doi, arxiv_id = _ids(doi, arxiv_id)
    return scholarly.summary(db, user, doi, arxiv_id)


@router.post("/refresh", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def refresh_work(
    req: ScholarlyRefresh,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fetch the stale sources for a work in the background; the job's
    report is the refreshed summary."""
    doi, arxiv_id = _ids(req.doi, req.arxiv_id)
    if not scholarly.allowed_sources(db):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Paper metrics and summaries are turned off on this server")
    user_id = user.id

    def work(job_db: Session) -> dict:
        scholarly.refresh(job_db, doi, arxiv_id)
        member = job_db.get(User, user_id)
        return ScholarlyOut(**scholarly.summary(job_db, member, doi, arxiv_id)).model_dump(
            mode="json")

    return request.app.state.jobs.start("scholarly", 0, work, user_id=user.id)
