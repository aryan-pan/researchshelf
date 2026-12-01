import json

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .. import bibliography
from ..config import Settings
from ..deps import (
    accessible_library_ids,
    get_current_user,
    get_db,
    get_paper_with_role,
    get_settings_dep,
)
from ..models import Paper, Role, User
from ..schemas import BibliographyOut, CitationTarget, JobOut
from ..server_settings import get_int

router = APIRouter(prefix="/api/papers", tags=["papers"])


@router.get("/{paper_id}/bibliography", response_model=BibliographyOut)
def get_bibliography(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The paper's parsed bibliography, or status "missing" until
    POST /bibliography has parsed it."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    row = bibliography.cached(db, paper)
    if row is None:
        return BibliographyOut(status="missing")
    return BibliographyOut(status="ready", style=row.style, entries=json.loads(row.entries_json))


@router.post("/{paper_id}/bibliography", response_model=JobOut, status_code=202)
def parse_bibliography(
    paper_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Read the PDF's reference section into a cached entry list, as a
    background job; poll GET /api/jobs/{id}. Anyone who can read the paper
    may run it — it derives data from the paper and changes nothing else."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        return bibliography.build(job_db, job_db.get(Paper, paper_id), data_dir)

    return request.app.state.jobs.start("bibliography", paper.library_id, work)


@router.get("/{paper_id}/bibliography/lookup", response_model=list[CitationTarget])
def lookup_citation(
    paper_id: int,
    marker: str,
    context: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The works an in-text citation marker cites — `[3, 7–9]`, or
    `(Vaswani et al., 2017)` with the preceding words as `context` for
    narrative citations — each resolved against the libraries the caller
    can read. Empty when the marker maps to no entry with confidence."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    row = bibliography.cached(db, paper)
    if row is None:
        return []
    entries = bibliography.entries_for_marker(
        row.style,
        json.loads(row.entries_json),
        marker[:300],
        context[-200:],
        max_range=get_int(db, "bibliography_max_range"),
    )
    return bibliography.resolve_entries(db, paper, entries, accessible_library_ids(db, user))
