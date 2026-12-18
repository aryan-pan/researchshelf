"""Project domain, systematic review (protocol, screening, PRISMA) and the
literature matrix. Viewers read everything; editors screen, resolve and
fill the matrix; the protocol and domain take editor rights too."""

import csv
import io
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import domains, refimport, review, searches
from ..deps import (
    ROLE_ORDER,
    accessible_library_ids,
    get_current_user,
    get_db,
    get_library_with_role,
    get_project_with_role,
    project_role,
)
from ..models import (
    Library,
    MatrixCell,
    MatrixColumn,
    Paper,
    Project,
    ProjectPaper,
    ReviewDuplicateCandidate,
    ReviewProtocol,
    ReviewSearch,
    Role,
    ScreeningDecision,
    ScreeningResolution,
    User,
)
from ..schemas import (
    DomainOut,
    DuplicateDecisionIn,
    JobOut,
    MatrixCellIn,
    MatrixColumnIn,
    MatrixColumnOut,
    MatrixColumnPatch,
    MatrixOut,
    PrismaOut,
    ProjectDomainIn,
    ProtocolIn,
    ReviewOverview,
    ReviewSearchIn,
    ReviewSearchPatch,
    ScreeningList,
    ScreeningResolveIn,
    ScreeningStage,
    ScreeningVoteIn,
)

REFERENCE_FILE_MAX_MB = 100

router = APIRouter(prefix="/api/projects", tags=["review"])
domains_router = APIRouter(prefix="/api/project-domains", tags=["review"])


@domains_router.get("", response_model=list[DomainOut])
def list_domains(user: User = Depends(get_current_user)):
    """The domain presets a project can pick, with what each sets up."""
    return [domains.domain_out(d) for d in domains.DOMAINS.values()]


def _protocol_out(db: Session, project_id: int, protocol: ReviewProtocol | None) -> dict:
    base = protocol or ReviewProtocol(
        enabled=False, question="", population="", intervention="", comparison="",
        outcome="", inclusion_md="", exclusion_md="", dual_screening=False,
        records_other_sources=0, duplicates_removed=0,
    )
    return {
        "enabled": bool(base.enabled),
        "question": base.question or "",
        "population": base.population or "",
        "intervention": base.intervention or "",
        "comparison": base.comparison or "",
        "outcome": base.outcome or "",
        "inclusion_md": base.inclusion_md or "",
        "exclusion_md": base.exclusion_md or "",
        "exclusion_reasons": review.exclusion_reasons(db, project_id, protocol),
        "dual_screening": bool(base.dual_screening),
        "records_other_sources": base.records_other_sources or 0,
        "duplicates_removed": base.duplicates_removed or 0,
        "exists": protocol is not None,
    }


def _overview(db: Session, user: User, project: Project) -> dict:
    role = project_role(db, user, project)
    return {
        "domain": domains.domain_out(domains.domain_of(db, project.id)),
        "protocol": _protocol_out(db, project.id, review.protocol_for(db, project.id)),
        "my_role": role.value,
        "can_screen": ROLE_ORDER[role] >= ROLE_ORDER[Role.editor],
    }


@router.get("/{project_id}/review", response_model=ReviewOverview)
def get_review(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    return _overview(db, user, project)


@router.put("/{project_id}/domain", response_model=ReviewOverview)
def put_domain(
    project_id: int,
    req: ProjectDomainIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    if req.domain not in domains.DOMAINS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown domain")
    domains.set_domain(db, project.id, req.domain)
    db.commit()
    return _overview(db, user, project)


@router.put("/{project_id}/review", response_model=ReviewOverview)
def put_protocol(
    project_id: int,
    req: ProtocolIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create or update the review protocol (partial)."""
    project = get_project_with_role(db, user, project_id, Role.editor)
    protocol = review.protocol_for(db, project.id)
    if protocol is None:
        protocol = ReviewProtocol(project_id=project.id)
        db.add(protocol)
    updates = req.model_dump(exclude_unset=True)
    reasons = updates.pop("exclusion_reasons", None)
    if reasons is not None:
        cleaned = []
        for reason in reasons:
            text = str(reason).strip()[:200]
            if text and text not in cleaned:
                cleaned.append(text)
        protocol.exclusion_reasons_json = json.dumps(cleaned, ensure_ascii=False)
    for field, value in updates.items():
        if value is not None:
            setattr(protocol, field, value)
    db.commit()
    return _overview(db, user, project)


def _dual(db: Session, project_id: int) -> bool:
    protocol = review.protocol_for(db, project_id)
    return bool(protocol and protocol.dual_screening)


@router.get("/{project_id}/screening", response_model=ScreeningList)
def list_screening(
    project_id: int,
    stage: ScreeningStage = "ta",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Every paper eligible for the stage with its screening state. Under
    dual screening, others' decisions on a paper stay hidden from a
    reviewer until they've recorded their own (or it's in conflict)."""
    project = get_project_with_role(db, user, project_id, Role.viewer)
    dual = _dual(db, project.id)
    return {
        "stage": stage,
        "dual": dual,
        "records": review.records(db, user, project.id, stage, dual),
        "agreement": review.agreement(db, project.id, stage),
    }


def _eligible(db: Session, project_id: int, paper_id: int, stage: str) -> None:
    states = review.states(db, project_id, stage, _dual(db, project_id))
    if paper_id not in states:
        detail = (
            "Only papers included at title/abstract screening go to full text"
            if stage == "ft" else "Paper is not in this project"
        )
        raise HTTPException(status.HTTP_409_CONFLICT if stage == "ft" else 404, detail)


@router.put("/{project_id}/screening/{paper_id}", status_code=204)
def vote(
    project_id: int,
    paper_id: int,
    req: ScreeningVoteIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    _eligible(db, project.id, paper_id, req.stage)
    row = db.scalar(
        select(ScreeningDecision).where(
            ScreeningDecision.project_id == project.id,
            ScreeningDecision.paper_id == paper_id,
            ScreeningDecision.stage == req.stage,
            ScreeningDecision.user_id == user.id,
        )
    )
    if req.decision is None:
        if row is not None:
            db.delete(row)
        db.commit()
        return
    if row is None:
        row = ScreeningDecision(
            project_id=project.id, paper_id=paper_id, stage=req.stage, user_id=user.id
        )
        db.add(row)
    row.decision = req.decision
    row.reason = req.reason.strip() if req.decision == "exclude" else ""
    row.note = req.note
    db.commit()


@router.put("/{project_id}/screening/{paper_id}/resolve", status_code=204)
def resolve(
    project_id: int,
    paper_id: int,
    req: ScreeningResolveIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Settle a paper at a stage (overriding the votes), or with no
    decision, reopen it."""
    project = get_project_with_role(db, user, project_id, Role.editor)
    _eligible(db, project.id, paper_id, req.stage)
    row = db.scalar(
        select(ScreeningResolution).where(
            ScreeningResolution.project_id == project.id,
            ScreeningResolution.paper_id == paper_id,
            ScreeningResolution.stage == req.stage,
        )
    )
    if req.decision is None:
        if row is not None:
            db.delete(row)
        db.commit()
        return
    if req.decision == "maybe":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Resolve to include or exclude")
    if row is None:
        row = ScreeningResolution(project_id=project.id, paper_id=paper_id, stage=req.stage)
        db.add(row)
    row.decision = req.decision
    row.reason = req.reason.strip() if req.decision == "exclude" else ""
    row.resolved_by = user.id
    db.commit()


@router.get("/{project_id}/prisma", response_model=PrismaOut)
def get_prisma(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    return review.prisma(db, project.id)


# ---------------------------------------------------------------- search log (PRISMA-S)


def _search(db: Session, user: User, project_id: int, search_id: int,
            minimum: Role) -> ReviewSearch:
    project = get_project_with_role(db, user, project_id, minimum)
    row = db.get(ReviewSearch, search_id)
    if row is None or row.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Search not found")
    return row


@router.get("/{project_id}/searches")
def list_searches(project_id: int, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    pending = searches.pending_counts(db, project.id)
    return {
        "searches": [searches.search_out(r, pending.get(r.id, 0))
                     for r in searches.searches(db, project.id)],
        "kinds": searches.KINDS,
        "dedupe_method": searches.dedupe.FUZZY_METHOD,
    }


@router.post("/{project_id}/searches", status_code=201)
def add_search(project_id: int, body: ReviewSearchIn, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    """Log a search run elsewhere (records counted by hand)."""
    project = get_project_with_role(db, user, project_id, Role.editor)
    row = ReviewSearch(project_id=project.id, created_by=user.id, **body.model_dump())
    row.source = row.source.strip()
    db.add(row)
    db.commit()
    return searches.search_out(row)


@router.patch("/{project_id}/searches/{search_id}")
def update_search(project_id: int, search_id: int, body: ReviewSearchPatch,
                  db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _search(db, user, project_id, search_id, Role.editor)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(row, key, value)
    db.commit()
    return searches.search_out(row, searches.pending_counts(db, row.project_id).get(row.id, 0))


@router.delete("/{project_id}/searches/{search_id}", status_code=204)
def delete_search(project_id: int, search_id: int, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """Remove a search from the log. Records it imported stay in the
    project; its undecided probable duplicates are dropped."""
    row = _search(db, user, project_id, search_id, Role.editor)
    for candidate in db.scalars(select(ReviewDuplicateCandidate).where(
            ReviewDuplicateCandidate.search_id == row.id)):
        db.delete(candidate)
    db.delete(row)
    db.commit()


@router.post("/{project_id}/searches/import", response_model=JobOut, status_code=202)
def import_search(
    project_id: int,
    request: Request,
    file: UploadFile = File(...),
    library_id: int = Form(...),
    source: str = Form(..., min_length=1, max_length=200),
    kind: str = Form("database"),
    platform: str = Form("", max_length=200),
    query: str = Form("", max_length=20000),
    searched_on: str = Form("", max_length=20),
    limits: str = Form("", max_length=2000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Import a database export (RIS, BibTeX or CSL-JSON) as one logged
    search: its records go into ``library_id`` and the project, exact
    duplicates of records already in the review are removed, and probable
    duplicates wait for a decision. Background job."""
    project = get_project_with_role(db, user, project_id, Role.editor)
    library = get_library_with_role(db, user, library_id, Role.editor)
    if kind not in searches.KINDS:
        raise HTTPException(422, "kind must be database, register or other")
    raw = file.file.read(REFERENCE_FILE_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > REFERENCE_FILE_MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"Search exports are limited to {REFERENCE_FILE_MAX_MB} MB")
    filename = file.filename or ""
    if refimport.detect_format(filename, raw[:65536].decode("utf-8", "replace")) is None:
        raise HTTPException(422, "That isn't a RIS, BibTeX or CSL-JSON file")
    row = ReviewSearch(project_id=project.id, created_by=user.id, kind=kind,
                       source=source.strip(), platform=platform.strip(), query=query.strip(),
                       searched_on=searched_on.strip(), limits=limits.strip())
    db.add(row)
    db.commit()
    search_id, lib_id, user_id = row.id, library.id, user.id

    def work(job_db: Session) -> dict:
        search = job_db.get(ReviewSearch, search_id)
        try:
            fmt, entries = refimport.parse_file(filename, raw)
        except ValueError as exc:
            return {"search_id": search_id, "error": str(exc)}
        report = searches.import_search(job_db, search, job_db.get(Library, lib_id), entries,
                                        user_id)
        return {"search_id": search_id, "format": fmt, **report, "error": ""}

    return request.app.state.jobs.start("review-search-import", 0, work, user_id=user.id)


@router.get("/{project_id}/duplicate-candidates")
def duplicate_candidates(project_id: int, db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    readable_ids = accessible_library_ids(db, user)
    rows = db.scalars(select(ReviewDuplicateCandidate).where(
        ReviewDuplicateCandidate.project_id == project.id,
        ReviewDuplicateCandidate.status == "pending").order_by(
        ReviewDuplicateCandidate.id)).all()
    return [searches.candidate_out(
        db, r, lambda lib: readable_ids is None or lib in readable_ids) for r in rows]


@router.put("/{project_id}/duplicate-candidates/{candidate_id}")
def decide_duplicate(project_id: int, candidate_id: int, body: DuplicateDecisionIn,
                     db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    row = db.get(ReviewDuplicateCandidate, candidate_id)
    if row is None or row.project_id != project.id or row.status != "pending":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing to decide here")
    if body.decision == "keep":
        # Keeping the record files it in the library the search went into.
        try:
            get_library_with_role(db, user, row.library_id, Role.editor)
        except HTTPException as exc:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Keeping this record adds it to a library you can't add papers to. "
                "Ask someone who can, such as whoever imported the search.",
            ) from exc
    searches.decide(db, row, body.decision, user.id)
    return {"ok": True}


@router.get("/{project_id}/searches.csv", response_class=PlainTextResponse)
def searches_csv(project_id: int, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    """The search log in the shape PRISMA-S reports it."""
    project = get_project_with_role(db, user, project_id, Role.viewer)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["kind", "source", "platform", "date", "search", "limits", "records",
                     "duplicates_removed", "added", "notes"])
    for r in searches.searches(db, project.id):
        writer.writerow([r.kind, r.source, r.platform, r.searched_on, r.query, r.limits,
                         r.records, r.duplicates, r.imported, r.notes])
    writer.writerow([])
    writer.writerow(["deduplication", searches.dedupe.FUZZY_METHOD])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="search-log.csv"'})


@router.get("/{project_id}/screening/export.csv", response_class=PlainTextResponse)
def export_screening(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Every paper with its decision at each stage and every reviewer's
    vote — the screening log a review's methods section reports from."""
    project = get_project_with_role(db, user, project_id, Role.viewer)
    dual = _dual(db, project.id)
    ta = review.states(db, project.id, "ta", dual)
    ft = review.states(db, project.id, "ft", dual)
    papers = {p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_(list(ta))))}
    names = dict(db.execute(select(User.id, User.name)).all())
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "paper_id", "title", "year", "doi", "ta_status", "ta_reason", "ta_votes",
        "ft_status", "ft_reason", "ft_votes",
    ])

    def votes(state) -> str:
        return "; ".join(
            f"{names.get(v.user_id, v.user_id)}: {v.decision}"
            + (f" ({v.reason})" if v.reason else "")
            for v in state.votes
        )

    for pid, state in ta.items():
        paper = papers[pid]
        full = ft.get(pid)
        writer.writerow([
            pid, paper.title, paper.year or "", paper.doi or "",
            state.status, state.reason, votes(state),
            full.status if full else "", full.reason if full else "",
            votes(full) if full else "",
        ])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")


# ------------------------------------------------------------------ matrix


def _column_out(column: MatrixColumn) -> dict:
    try:
        options = json.loads(column.options_json or "[]")
    except ValueError:
        options = []
    return {
        "id": column.id, "name": column.name, "kind": column.kind,
        "options": options, "position": column.position,
    }


def _columns(db: Session, project_id: int) -> list[MatrixColumn]:
    return list(
        db.scalars(
            select(MatrixColumn)
            .where(MatrixColumn.project_id == project_id)
            .order_by(MatrixColumn.position, MatrixColumn.id)
        )
    )


def _clean_options(options: list[str]) -> str:
    cleaned = []
    for option in options:
        text = str(option).strip()[:120]
        if text and text not in cleaned:
            cleaned.append(text)
    return json.dumps(cleaned, ensure_ascii=False)


def _matrix(db: Session, project_id: int, included_only: bool) -> dict:
    columns = _columns(db, project_id)
    paper_ids = review.project_paper_ids(db, project_id)
    protocol = review.protocol_for(db, project_id)
    included = review.included_ids(db, project_id) if protocol is not None else None
    if included_only and included is not None:
        paper_ids = [pid for pid in paper_ids if pid in included]
    papers = {p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_(paper_ids)))}
    cells: dict[int, dict[str, str]] = {}
    if columns and paper_ids:
        for cell in db.scalars(
            select(MatrixCell).where(
                MatrixCell.column_id.in_([c.id for c in columns]),
                MatrixCell.paper_id.in_(paper_ids),
            )
        ):
            cells.setdefault(cell.paper_id, {})[str(cell.column_id)] = cell.value
    return {
        "columns": [_column_out(c) for c in columns],
        "rows": [
            {
                "paper_id": pid,
                "title": papers[pid].title,
                "authors": papers[pid].authors,
                "year": papers[pid].year,
                "included": (pid in included) if included is not None else None,
                "cells": cells.get(pid, {}),
            }
            for pid in paper_ids
        ],
    }


@router.get("/{project_id}/matrix", response_model=MatrixOut)
def get_matrix(
    project_id: int,
    included_only: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The literature matrix: one row per project paper, one column per
    extraction field. ``included_only`` narrows to papers the review
    included."""
    project = get_project_with_role(db, user, project_id, Role.viewer)
    return _matrix(db, project.id, included_only)


@router.post("/{project_id}/matrix/columns", response_model=MatrixColumnOut, status_code=201)
def add_column(
    project_id: int,
    req: MatrixColumnIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    position = db.scalar(
        select(func.max(MatrixColumn.position)).where(MatrixColumn.project_id == project.id)
    )
    column = MatrixColumn(
        project_id=project.id, name=req.name.strip(), kind=req.kind,
        options_json=_clean_options(req.options),
        position=(position + 1) if position is not None else 0,
    )
    db.add(column)
    db.commit()
    db.refresh(column)
    return _column_out(column)


@router.post("/{project_id}/matrix/columns/suggested", response_model=MatrixOut)
def add_suggested_columns(
    project_id: int,
    included_only: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Add the domain preset's columns the matrix doesn't have yet."""
    project = get_project_with_role(db, user, project_id, Role.editor)
    existing = {c.name.lower() for c in _columns(db, project.id)}
    position = len(existing)
    for preset in domains.domain_of(db, project.id).columns:
        if preset.name.lower() in existing:
            continue
        db.add(MatrixColumn(
            project_id=project.id, name=preset.name, kind=preset.kind,
            options_json=json.dumps(list(preset.options)), position=position,
        ))
        position += 1
    db.commit()
    return _matrix(db, project.id, included_only)


def _column(db: Session, project_id: int, column_id: int) -> MatrixColumn:
    column = db.get(MatrixColumn, column_id)
    if column is None or column.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Column not found")
    return column


@router.patch("/{project_id}/matrix/columns/{column_id}", response_model=MatrixColumnOut)
def patch_column(
    project_id: int,
    column_id: int,
    req: MatrixColumnPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    column = _column(db, project.id, column_id)
    updates = req.model_dump(exclude_unset=True)
    if updates.get("name"):
        column.name = updates["name"].strip()
    if updates.get("kind"):
        column.kind = updates["kind"]
    if updates.get("options") is not None:
        column.options_json = _clean_options(updates["options"])
    if updates.get("position") is not None:
        ordered = [c for c in _columns(db, project.id) if c.id != column.id]
        index = max(0, min(updates["position"], len(ordered)))
        ordered.insert(index, column)
        for position, item in enumerate(ordered):
            item.position = position
    db.commit()
    db.refresh(column)
    return _column_out(column)


@router.delete("/{project_id}/matrix/columns/{column_id}", status_code=204)
def delete_column(
    project_id: int,
    column_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    column = _column(db, project.id, column_id)
    for cell in db.scalars(select(MatrixCell).where(MatrixCell.column_id == column.id)):
        db.delete(cell)
    db.delete(column)
    db.commit()


@router.put("/{project_id}/matrix/cells", status_code=204)
def put_cell(
    project_id: int,
    req: MatrixCellIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    _column(db, project.id, req.column_id)
    in_project = db.scalar(
        select(ProjectPaper.id).where(
            ProjectPaper.project_id == project.id, ProjectPaper.paper_id == req.paper_id
        )
    )
    if in_project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper is not in this project")
    cell = db.scalar(
        select(MatrixCell).where(
            MatrixCell.column_id == req.column_id, MatrixCell.paper_id == req.paper_id
        )
    )
    if not req.value.strip():
        if cell is not None:
            db.delete(cell)
        db.commit()
        return
    if cell is None:
        cell = MatrixCell(column_id=req.column_id, paper_id=req.paper_id)
        db.add(cell)
    cell.value = req.value
    cell.updated_by = user.id
    db.commit()


@router.get("/{project_id}/matrix.csv", response_class=PlainTextResponse)
def export_matrix(
    project_id: int,
    included_only: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    matrix = _matrix(db, project.id, included_only)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Title", "Authors", "Year"] + [c["name"] for c in matrix["columns"]])
    for row in matrix["rows"]:
        writer.writerow(
            [row["title"], "; ".join(row["authors"]), row["year"] or ""]
            + [row["cells"].get(str(c["id"]), "") for c in matrix["columns"]]
        )
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")
