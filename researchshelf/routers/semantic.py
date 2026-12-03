"""Semantic search, similar papers, indexing, and asking questions of a
paper or a project (see ``semantic.py``)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import anchors, llm, semantic
from ..config import Settings
from ..deps import (
    accessible_library_ids,
    get_current_user,
    get_db,
    get_library_with_role,
    get_paper_with_role,
    get_project_with_role,
    get_settings_dep,
)
from ..models import Paper, ProjectPaper, Role, User
from ..schemas import AskRequest, JobOut, SemanticHit, SemanticStatus
from ..server_settings import all_settings

router = APIRouter(prefix="/api", tags=["semantic"])


def _hit(paper: Paper, score: float, passage: str = "") -> dict:
    return {
        "paper_id": paper.id, "title": paper.title, "authors": paper.authors,
        "year": paper.year, "venue": paper.venue, "library_id": paper.library_id,
        "score": score, "passage": passage,
    }


def _readable_paper_ids(db: Session, user: User) -> list[int]:
    query = select(Paper.id)
    library_ids = accessible_library_ids(db, user)
    if library_ids is not None:
        query = query.where(Paper.library_id.in_(library_ids))
    return list(db.scalars(query))


@router.get("/semantic/status", response_model=SemanticStatus)
def semantic_status(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    conf = llm.for_user(db, user.id)
    search_ready, search_reason = llm.embeddings_ready(conf)
    ask_ready, ask_reason = llm.readiness(conf)
    model = llm.embedding_model(conf) if search_ready else ""
    indexed, total = semantic.coverage(db, model, accessible_library_ids(db, user))
    return {
        "search_ready": search_ready,
        "search_reason": search_reason,
        "ask_ready": ask_ready,
        "ask_reason": ask_reason,
        "remote": ask_ready and llm.is_remote(conf),
        "endpoint_host": llm.endpoint_host(conf) if ask_ready else "",
        "model": model,
        "indexed": indexed,
        "total": total,
    }


@router.get("/search/semantic", response_model=list[SemanticHit])
def search_semantic(
    q: str,
    limit: int = 20,
    library_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Papers on the caller's shelves ranked by meaning, each with the
    passage that matched best. Only papers already indexed are found."""
    conf = all_settings(db)
    ready, reason = llm.embeddings_ready(conf)
    if not ready:
        raise HTTPException(422, reason)
    if len(q.strip()) < 3:
        return []
    if library_id is not None:
        get_library_with_role(db, user, library_id, Role.viewer)
        ids = list(db.scalars(select(Paper.id).where(Paper.library_id == library_id)))
    else:
        ids = _readable_paper_ids(db, user)
    try:
        hits = semantic.search(db, conf, q.strip(), ids, max(1, min(limit, 50)))
    except llm.LLMError as exc:
        raise HTTPException(502, str(exc)) from exc
    papers = {p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_([h[0] for h in hits])))}
    return [_hit(papers[pid], score, passage) for pid, score, passage in hits if pid in papers]


@router.get("/papers/{paper_id}/similar", response_model=list[SemanticHit])
def similar_papers(
    paper_id: int,
    limit: int = 8,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The papers on the caller's shelves closest in meaning to this one
    (empty until both are indexed)."""
    get_paper_with_role(db, user, paper_id, Role.viewer)
    conf = all_settings(db)
    ranked = semantic.similar(
        db, conf, paper_id, _readable_paper_ids(db, user), max(1, min(limit, 30))
    )
    papers = {
        p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_([pid for _, pid in ranked])))
    }
    return [_hit(papers[pid], score) for score, pid in ranked if pid in papers]


@router.post("/libraries/{library_id}/semantic-index", response_model=JobOut, status_code=202)
def index_library(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Embed every paper of the library not yet indexed for the current
    embedding model, as a background job."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    conf = all_settings(db)
    ready, reason = llm.embeddings_ready(conf)
    if not ready:
        raise HTTPException(422, reason)
    model = llm.embedding_model(conf)
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        ids = semantic.unindexed_ids(job_db, model, [library.id])
        return semantic.index_papers(job_db, all_settings(job_db), data_dir, ids)

    return request.app.state.jobs.start("semantic-index", library.id, work)


def _ask_job(request: Request, user: User, conf: dict, question: str, paper_ids: list[int],
             data_dir, scope: str) -> dict:
    k = semantic.max_passages(conf)

    def work(job_db: Session) -> dict:
        papers = list(job_db.scalars(select(Paper).where(Paper.id.in_(paper_ids))))
        titles = {p.id: p.title for p in papers}
        passages, method = semantic.retrieve(job_db, conf, question, papers, data_dir, k)
        empty = {"answer": "", "grounded": False, "abstained": False, "citations": [],
                 "dropped_quotes": 0, "method": method, "scope": scope}
        if not passages:
            return {**empty, "error": "There is no text to answer from yet."}
        try:
            result = semantic.answer(conf, question, passages, titles)
        except llm.LLMError as exc:
            return {**empty, "error": str(exc)}
        for cite in result["citations"]:
            for quote in cite["quotes"]:
                quote["anchor_id"] = anchors.create(
                    job_db, cite["paper_id"], cite["page"], quote["text"], "ask", user.id
                ).id
        job_db.commit()
        return {**result, "method": method, "scope": scope, "error": ""}

    return request.app.state.jobs.start("ask", 0, work, user_id=user.id)


@router.post("/papers/{paper_id}/ask", response_model=JobOut, status_code=202)
def ask_paper(
    paper_id: int,
    req: AskRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Answer a question from this paper's own text, citing the passages
    (with pages) it used. A background job; poll GET /api/jobs/{id}."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf = llm.for_user(db, user.id)
    ready, reason = llm.readiness(conf)
    if not ready:
        raise HTTPException(422, reason)
    return _ask_job(request, user, conf, req.question, [paper.id], settings.data_dir, "paper")


@router.post("/projects/{project_id}/ask", response_model=JobOut, status_code=202)
def ask_project(
    project_id: int,
    req: AskRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Answer a question across the project's papers the caller can read,
    citing passages by paper and page."""
    project = get_project_with_role(db, user, project_id, Role.viewer)
    conf = llm.for_user(db, user.id)
    ready, reason = llm.readiness(conf)
    if not ready:
        raise HTTPException(422, reason)
    query = (
        select(Paper.id)
        .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
        .where(ProjectPaper.project_id == project.id)
    )
    library_ids = accessible_library_ids(db, user)
    if library_ids is not None:
        query = query.where(Paper.library_id.in_(library_ids))
    ids = list(db.scalars(query))
    if not ids:
        raise HTTPException(422, "This project has no papers you can read yet.")
    return _ask_job(request, user, conf, req.question, ids, settings.data_dir, "project")
