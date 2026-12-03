import re
import shutil
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import bundle, citestyles, drafting, llm, overlap, templates
from .. import manuscript_history as history
from ..config import Settings
from ..deps import (
    accessible_library_ids,
    accessible_project_ids,
    get_current_user,
    get_db,
    get_project_with_role,
    get_settings_dep,
    project_role,
)
from ..domains import DOMAINS
from ..latex import (
    MANUSCRIPTS_DIR,
    TEMPLATE,
    build_bibliography,
    citekey_map,
    compile_manuscript,
    detect_engine,
    files_dir,
    missing_engine_message,
    papers_with_citekeys,
    safe_project_filename,
)
from ..manuscript_audit import audit as run_audit
from ..models import ROLE_ORDER, Manuscript, Paper, Project, ProjectDomain, Role, User
from ..richtext import (
    DOCX_MISSING,
    MODE_RICH,
    RICH_TEMPLATE,
    citation_labels,
    cited_keys,
    clear_mode,
    docx_available,
    docx_path,
    get_mode,
    markdown_to_latex,
    mode_map,
    render_docx,
    set_mode,
)
from ..schemas import (
    BundleCheck,
    CitationSuggestionsOut,
    CitationSuggestRequest,
    DraftingStatus,
    JobOut,
    ManuscriptAudit,
    ManuscriptCreate,
    ManuscriptDetail,
    ManuscriptFileOut,
    ManuscriptFileRename,
    ManuscriptOut,
    ManuscriptPatch,
    RelatedWorkRequest,
)
from ..server_settings import conf_value, get_int, get_str
from ..suggest import suggest_citations

router = APIRouter(prefix="/api/manuscripts", tags=["manuscripts"])


def _get_manuscript(
    db: Session, user: User, manuscript_id: int, minimum: Role = Role.viewer
) -> Manuscript:
    """The manuscript's own author and admins always have full access. A
    manuscript bound to a shared project is reachable by that project's
    collaborators, at the role the endpoint requires (read vs write)."""
    manuscript = db.get(Manuscript, manuscript_id)
    if manuscript is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Manuscript not found")
    if manuscript.owner_id == user.id or user.is_admin:
        return manuscript
    if manuscript.project_id is not None:
        project = db.get(Project, manuscript.project_id)
        role = project_role(db, user, project) if project is not None else None
        if role is not None:
            if ROLE_ORDER[role] >= ROLE_ORDER[minimum]:
                return manuscript
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires {minimum.value} role")
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Manuscript not found")


def _domain_style(domain_key: str) -> str | None:
    domain = DOMAINS.get(domain_key)
    style = domain.citation_style if domain else None
    return style if style in citestyles.STYLES else None


def _caller_role(db: Session, user: User, manuscript: Manuscript) -> Role:
    if manuscript.owner_id == user.id or user.is_admin:
        return Role.owner
    project = db.get(Project, manuscript.project_id) if manuscript.project_id else None
    role = project_role(db, user, project) if project is not None else None
    return role or Role.viewer


def _out(manuscript: Manuscript, settings: Settings, mode: str) -> ManuscriptOut:
    out = ManuscriptOut.model_validate(manuscript)
    out.has_pdf = (settings.data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}.pdf").is_file()
    out.has_docx = docx_path(settings.data_dir, manuscript).is_file()
    out.mode = mode
    return out


@router.get("", response_model=list[ManuscriptOut])
def list_manuscripts(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscripts = db.scalars(
        select(Manuscript)
        .where(
            (Manuscript.owner_id == user.id)
            | Manuscript.project_id.in_(accessible_project_ids(db, user))
        )
        .order_by(Manuscript.updated_at.desc())
    ).all()
    modes = mode_map(db, [m.id for m in manuscripts])
    return [_out(m, settings, modes[m.id]) for m in manuscripts]


@router.post("", response_model=ManuscriptDetail, status_code=201)
def create_manuscript(
    req: ManuscriptCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    if req.project_id is not None:
        get_project_with_role(db, user, req.project_id, Role.editor)
    name = req.name.strip()
    rich = req.mode == MODE_RICH
    manuscript = Manuscript(
        owner_id=user.id,
        project_id=req.project_id,
        name=name,
        content=RICH_TEMPLATE if rich else (
            TEMPLATE % name.replace("\\", "") if req.template not in templates.BY_ID
            or req.template == "article" else templates.render(req.template, name)
        ),
    )
    db.add(manuscript)
    db.commit()
    db.refresh(manuscript)
    set_mode(db, manuscript.id, req.mode)
    if req.project_id is not None:
        domain = db.scalar(
            select(ProjectDomain).where(ProjectDomain.project_id == req.project_id)
        )
        if domain is not None:
            preset = _domain_style(domain.domain)
            if preset:
                citestyles.set_style(db, manuscript.id, preset)
    db.commit()
    detail = ManuscriptDetail.model_validate(manuscript)
    detail.mode = req.mode
    detail.engine = detect_engine(get_str(db, "latex_engine"))
    detail.docx_available = docx_available()
    return detail


@router.get("/templates")
def list_templates(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Starter documents for new LaTeX manuscripts, each marked available
    when the server's LaTeX engine can compile it."""
    return templates.listing(detect_engine(get_str(db, "latex_engine")))


@router.get("/citekeys", response_model=dict[int, str])
def my_citekeys(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """paper id → citekey, exactly as the compile-time bibliography will
    name them. Backs the editor's cite picker."""
    return citekey_map(db, user)


@router.get("/citations", response_model=dict[str, str])
def my_citation_labels(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """citekey → in-text label ("Vaswani et al., 2017"). Rich-text manuscripts
    show these where LaTeX shows \\cite keys."""
    return citation_labels(db, user)


@router.get("/bibliography.bib", response_class=PlainTextResponse)
def my_bibliography(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The references.bib generated for this user's compiles."""
    return PlainTextResponse(
        build_bibliography(db, user), media_type="application/x-bibtex"
    )


@router.get("/{manuscript_id}", response_model=ManuscriptDetail)
def get_manuscript(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    detail = ManuscriptDetail.model_validate(manuscript)
    detail.has_pdf = (
        settings.data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}.pdf"
    ).is_file()
    detail.has_docx = docx_path(settings.data_dir, manuscript).is_file()
    detail.mode = get_mode(db, manuscript.id)
    detail.engine = detect_engine(get_str(db, "latex_engine"))
    detail.docx_available = docx_available()
    detail.role = _caller_role(db, user, manuscript).value
    return detail


@router.patch("/{manuscript_id}", response_model=ManuscriptOut)
def update_manuscript(
    manuscript_id: int,
    req: ManuscriptPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    updates = req.model_dump(exclude_unset=True)
    if "project_id" in updates and updates["project_id"] != manuscript.project_id:
        # Re-binding decides who can reach this manuscript, so only its author
        # may do it, and only into a project they can already write.
        if manuscript.owner_id != user.id and not user.is_admin:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Only the author can move a manuscript"
            )
        if updates["project_id"] is not None:
            get_project_with_role(db, user, updates["project_id"], Role.editor)
    content_changed = "content" in updates and updates["content"] != manuscript.content
    if content_changed:
        history.before_edit(db, manuscript)
    for field, value in updates.items():
        setattr(manuscript, field, value)
    if content_changed:
        history.record(db, manuscript, user.id)
    db.commit()
    db.refresh(manuscript)
    return _out(manuscript, settings, get_mode(db, manuscript.id))


@router.delete("/{manuscript_id}", status_code=204)
def delete_manuscript(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.owner)
    base = settings.data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}"
    base.with_suffix(".pdf").unlink(missing_ok=True)
    base.with_suffix(".log").unlink(missing_ok=True)
    base.with_suffix(".docx").unlink(missing_ok=True)
    base.with_suffix(".bbl").unlink(missing_ok=True)
    shutil.rmtree(files_dir(settings.data_dir, manuscript.id), ignore_errors=True)
    clear_mode(db, manuscript.id)
    citestyles.clear_style(db, manuscript.id)
    history.delete_manuscript_history(db, manuscript.id)
    db.flush()
    db.delete(manuscript)
    db.commit()


@router.get("/{manuscript_id}/files", response_model=list[ManuscriptFileOut])
def list_files(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    directory = files_dir(settings.data_dir, manuscript.id)
    if not directory.is_dir():
        return []
    return sorted(
        (
            ManuscriptFileOut(name=f.name, size=f.stat().st_size)
            for f in directory.iterdir()
            if f.is_file()
        ),
        key=lambda f: f.name,
    )


@router.post("/{manuscript_id}/files", response_model=list[ManuscriptFileOut])
def upload_files(
    manuscript_id: int,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Project files for the compile — figures, custom .sty/.cls, extra
    .tex includes, or your own references.bib (which then replaces the
    generated one). Same names overwrite."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    directory = files_dir(settings.data_dir, manuscript.id)
    directory.mkdir(parents=True, exist_ok=True)
    existing = sum(1 for f in directory.iterdir() if f.is_file())
    max_mb, max_files = get_int(db, "latex_max_file_mb"), get_int(db, "latex_max_files")
    for upload in files:
        content = upload.file.read()
        if not content or len(content) > max_mb * 1024 * 1024:
            raise HTTPException(422, f"{upload.filename}: empty or over {max_mb} MB.")
        name = safe_project_filename(upload.filename)
        if name in ("main.tex",):
            raise HTTPException(
                422, "main.tex is the editor's document — edit it there."
            )
        if not (directory / name).exists():
            existing += 1
            if existing > max_files:
                raise HTTPException(422, f"A manuscript holds at most {max_files} files.")
        (directory / name).write_bytes(content)
    return list_files(manuscript_id, db, user, settings)


@router.patch("/{manuscript_id}/files/{name}", response_model=ManuscriptFileOut)
def rename_file(
    manuscript_id: int,
    name: str,
    req: ManuscriptFileRename,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    directory = files_dir(settings.data_dir, manuscript.id)
    source = directory / safe_project_filename(name)
    target = directory / safe_project_filename(req.new_name)
    if not source.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    if target.name == "main.tex":
        raise HTTPException(422, "main.tex is the editor's document — edit it there.")
    if target.exists():
        raise HTTPException(409, f"{target.name} already exists.")
    source.rename(target)
    return ManuscriptFileOut(name=target.name, size=target.stat().st_size)


@router.delete("/{manuscript_id}/files/{name}", status_code=204)
def delete_file(
    manuscript_id: int,
    name: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    target = files_dir(settings.data_dir, manuscript.id) / safe_project_filename(name)
    target.unlink(missing_ok=True)


@router.post("/{manuscript_id}/compile", response_model=JobOut, status_code=202)
def compile_endpoint(
    manuscript_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Compile as a background job; poll GET /api/jobs/{id}. LaTeX errors
    land in the report's log_tail, not as a job failure. Rich-text
    manuscripts are converted to LaTeX first and take the same path."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    if detect_engine(get_str(db, "latex_engine")) is None:
        raise HTTPException(
            422,
            "No usable LaTeX engine on the server, so PDF export is unavailable. "
            + missing_engine_message(),
        )
    data_dir = settings.data_dir
    rich = get_mode(db, manuscript.id) == MODE_RICH
    style = citestyles.style_of(db, manuscript.id)

    author_id = user.id

    def work(job_db: Session) -> dict:
        job_manuscript = job_db.get(Manuscript, manuscript.id)
        source = (
            markdown_to_latex(
                job_manuscript.content, job_manuscript.name, style.natbib, style.numeric
            )
            if rich
            else None
        )
        return compile_manuscript(
            job_db,
            job_manuscript,
            data_dir,
            source=source,
            author=job_db.get(User, author_id),
        )

    return request.app.state.jobs.start("latex", 0, work, user_id=user.id)


def _bundle_files(db: Session, user: User, manuscript: Manuscript, data_dir: Path,
                  strip: bool) -> tuple[str, dict[str, bytes]]:
    if get_mode(db, manuscript.id) == MODE_RICH:
        style = citestyles.style_of(db, manuscript.id)
        tex = markdown_to_latex(manuscript.content, manuscript.name, style.natbib, style.numeric)
    else:
        tex = manuscript.content
    if strip:
        tex = bundle.strip_comments(tex)
    own_bib = (files_dir(data_dir, manuscript.id) / "references.bib").is_file()
    files = bundle.contents(tex, data_dir, manuscript.id,
                            "" if own_bib else build_bibliography(db, user), own_bib)
    return tex, files


@router.get("/{manuscript_id}/bundle", response_model=BundleCheck)
def bundle_check(
    manuscript_id: int,
    strip: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """What a submission bundle would hold, and what arXiv or a journal's
    system would object to."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    tex, files = _bundle_files(db, user, manuscript, settings.data_dir, strip)
    return BundleCheck(
        files=[{"name": n, "size": len(b)} for n, b in sorted(files.items())],
        warnings=bundle.check(tex, files),
    )


@router.get("/{manuscript_id}/bundle.zip")
def bundle_zip(
    manuscript_id: int,
    strip: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """The source as a flat zip for arXiv or a journal: main.tex (comments
    stripped unless strip=false), the bibliography, the last compile's
    main.bbl, and the manuscript's files."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    _, files = _bundle_files(db, user, manuscript, settings.data_dir, strip)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", manuscript.name).strip("-").lower()[:60] or "manuscript"
    return Response(bundle.zip_bytes(files), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{slug}-source.zip"'})


@router.post("/{manuscript_id}/overlap", response_model=JobOut, status_code=202)
def overlap_check(
    manuscript_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Passages the manuscript shares word for word with papers in the
    caller's libraries, from the full-text index. A background job."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    latex_mode = get_mode(db, manuscript.id) != MODE_RICH
    libraries = accessible_library_ids(db, user)

    def work(job_db: Session) -> dict:
        job_manuscript = job_db.get(Manuscript, manuscript.id)
        return overlap.check(job_db, job_manuscript.content, latex_mode, libraries)

    return request.app.state.jobs.start("overlap", 0, work, user_id=user.id)


@router.get("/{manuscript_id}/latex", response_class=PlainTextResponse)
def get_latex(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The LaTeX a rich-text manuscript compiles to — an escape hatch for
    anyone who wants to take the draft to a journal template."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    if get_mode(db, manuscript.id) != MODE_RICH:
        return PlainTextResponse(manuscript.content, media_type="application/x-tex")
    style = citestyles.style_of(db, manuscript.id)
    return PlainTextResponse(
        markdown_to_latex(manuscript.content, manuscript.name, style.natbib, style.numeric),
        media_type="application/x-tex",
    )


@router.post("/{manuscript_id}/docx", response_model=JobOut, status_code=202)
def export_docx(
    manuscript_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Export to Word as a background job; poll GET /api/jobs/{id}, then
    download GET /api/manuscripts/{id}/docx."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    if not docx_available():
        raise HTTPException(422, DOCX_MISSING)
    data_dir = settings.data_dir
    style = citestyles.style_of(db, manuscript.id)
    papers = {key: paper for paper, key in papers_with_citekeys(db, user)}
    cited = cited_keys(manuscript.content)
    labels = citestyles.labels(style, papers, cited)
    references = citestyles.references(style, papers, cited)
    wrap = (style.open, style.close, style.separator)
    assets = files_dir(data_dir, manuscript.id)
    rich = get_mode(db, manuscript.id) == MODE_RICH

    def work(job_db: Session) -> dict:
        job_manuscript = job_db.get(Manuscript, manuscript.id)
        data = render_docx(
            job_manuscript.content,
            job_manuscript.name,
            labels,
            references,
            assets_dir=assets if assets.is_dir() else None,
            wrap=wrap,
        )
        target = docx_path(data_dir, job_manuscript)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return {"ok": True, "bytes": len(data), "mode": "rich" if rich else "latex"}

    return request.app.state.jobs.start("docx", 0, work, user_id=user.id)


@router.get("/{manuscript_id}/docx")
def download_docx(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    target = docx_path(settings.data_dir, manuscript)
    if not target.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not exported yet")
    return FileResponse(
        target,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=f"{manuscript.name}.docx",
    )


@router.get("/{manuscript_id}/pdf")
def get_pdf(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    pdf = settings.data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}.pdf"
    if not pdf.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not compiled yet")
    return FileResponse(pdf, media_type="application/pdf", filename=f"{manuscript.name}.pdf")


@router.get("/{manuscript_id}/log", response_class=PlainTextResponse)
def get_log(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    log = settings.data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}.log"
    if not log.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No compile log yet")
    return PlainTextResponse(log.read_text(encoding="utf-8", errors="replace"))


@router.get("/{manuscript_id}/audit", response_model=ManuscriptAudit)
def audit_manuscript(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Pre-submission check: cite keys that resolve to nothing, citations of
    retracted or superseded papers, and project reading the draft never used.
    Pure database work — no network, no job."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    return run_audit(db, manuscript, user)


@router.post("/{manuscript_id}/suggest-citations", response_model=CitationSuggestionsOut)
def suggest_citations_endpoint(
    manuscript_id: int,
    req: CitationSuggestRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Papers worth citing in the passage being written, ranked on passage
    relevance, co-citation with the draft's current references, and the
    writer's own reading. Each suggestion says why it surfaced; papers the
    draft already cites are left out. Local data only — no network."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    return suggest_citations(db, user, manuscript, req.text, req.limit)


@router.get("/{manuscript_id}/draft-related-work", response_model=DraftingStatus)
def drafting_status(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Whether the writing assistant is on, whether its endpoint is outside
    this server's network (so the dialog can say what gets sent), and the
    papers a draft can be grounded in."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    conf = llm.for_user(db, user.id)
    ready, reason = llm.readiness(conf)
    return DraftingStatus(
        ready=ready,
        reason=reason,
        provider=llm.chat_config(conf).provider if ready else "",
        model=llm.model_name(conf) if ready else "",
        endpoint_host=llm.endpoint_host(conf) if ready else "",
        remote=ready and llm.is_remote(conf),
        mode=get_mode(db, manuscript.id),
        papers=drafting.candidates(db, user, manuscript),
        includes_notes=conf_value(conf, "drafting_include_notes"),
        includes_highlights=conf_value(conf, "drafting_include_highlights"),
    )


@router.post("/{manuscript_id}/draft-related-work", response_model=JobOut, status_code=202)
def draft_related_work(
    manuscript_id: int,
    req: RelatedWorkRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Draft a related-work passage grounded in the chosen papers, as a
    background job; poll GET /api/jobs/{id}. The report carries the text,
    the citations kept, any citations stripped because they named papers
    outside the set, and whether the draft is grounded at all."""
    manuscript = _get_manuscript(db, user, manuscript_id, Role.editor)
    conf = llm.for_user(db, user.id)
    ready, reason = llm.readiness(conf)
    if not ready:
        raise HTTPException(422, reason)
    chosen, skipped = drafting.select_papers(db, user, manuscript, req.paper_ids, conf)
    if not chosen:
        raise HTTPException(
            422,
            "This draft doesn't cite any of your papers yet — choose the papers to draft from."
            if req.paper_ids is None
            else "None of the chosen papers are on shelves you can read.",
        )
    rich = get_mode(db, manuscript.id) == MODE_RICH
    blocks = drafting.paper_context(db, user, chosen, conf)
    system, prompt = drafting.build_prompt(blocks, rich, req.instruction, manuscript.name, conf)
    allowed = {key for _, key in chosen}
    papers = [{"paper_id": p.id, "citekey": key, "title": p.title} for p, key in chosen]
    mode = MODE_RICH if rich else "latex"

    paper_keys = [(p.id, key) for p, key in chosen]
    user_id = user.id
    data_dir = request.app.state.settings.data_dir

    def work(job_db: Session) -> dict:
        report = drafting.draft(conf, system, prompt, allowed, rich)
        report["support"] = []
        if report["text"]:
            rows = {p.id: p for p in job_db.scalars(
                select(Paper).where(Paper.id.in_([pid for pid, _ in paper_keys])))}
            mine = [(rows[pid], key) for pid, key in paper_keys if pid in rows]
            report["support"] = drafting.support(
                job_db, job_db.get(User, user_id), report["text"], mine, rich, data_dir)
        return {**report, "papers": papers, "skipped_papers": skipped, "mode": mode}

    return request.app.state.jobs.start("draft", 0, work, user_id=user.id)
