import shutil

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_current_user, get_db, get_settings_dep
from ..latex import (
    MANUSCRIPTS_DIR,
    MAX_FILE_BYTES,
    MAX_FILES,
    TEMPLATE,
    build_bibliography,
    citekey_map,
    compile_manuscript,
    detect_engine,
    files_dir,
    safe_project_filename,
)
from ..models import Manuscript, Project, User
from ..schemas import (
    JobOut,
    ManuscriptCreate,
    ManuscriptDetail,
    ManuscriptFileOut,
    ManuscriptFileRename,
    ManuscriptOut,
    ManuscriptPatch,
)

router = APIRouter(prefix="/api/manuscripts", tags=["manuscripts"])


def _get_manuscript(db: Session, user: User, manuscript_id: int) -> Manuscript:
    manuscript = db.get(Manuscript, manuscript_id)
    if manuscript is None or (manuscript.owner_id != user.id and not user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Manuscript not found")
    return manuscript


def _out(manuscript: Manuscript, settings: Settings) -> ManuscriptOut:
    pdf = settings.data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}.pdf"
    out = ManuscriptOut.model_validate(manuscript)
    out.has_pdf = pdf.is_file()
    return out


@router.get("", response_model=list[ManuscriptOut])
def list_manuscripts(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscripts = db.scalars(
        select(Manuscript)
        .where(Manuscript.owner_id == user.id)
        .order_by(Manuscript.updated_at.desc())
    ).all()
    return [_out(m, settings) for m in manuscripts]


@router.post("", response_model=ManuscriptDetail, status_code=201)
def create_manuscript(
    req: ManuscriptCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    if req.project_id is not None:
        project = db.get(Project, req.project_id)
        if project is None or project.created_by != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    manuscript = Manuscript(
        owner_id=user.id,
        project_id=req.project_id,
        name=req.name.strip(),
        content=TEMPLATE % req.name.strip().replace("\\", ""),
    )
    db.add(manuscript)
    db.commit()
    db.refresh(manuscript)
    detail = ManuscriptDetail.model_validate(manuscript)
    detail.engine = detect_engine()
    return detail


@router.get("/citekeys", response_model=dict[int, str])
def my_citekeys(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """paper id → citekey, exactly as the compile-time bibliography will
    name them. Backs the editor's cite picker."""
    return citekey_map(db, user)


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
    detail.engine = detect_engine()
    return detail


@router.patch("/{manuscript_id}", response_model=ManuscriptOut)
def update_manuscript(
    manuscript_id: int,
    req: ManuscriptPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    updates = req.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(manuscript, field, value)
    db.commit()
    db.refresh(manuscript)
    return _out(manuscript, settings)


@router.delete("/{manuscript_id}", status_code=204)
def delete_manuscript(
    manuscript_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    manuscript = _get_manuscript(db, user, manuscript_id)
    base = settings.data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}"
    base.with_suffix(".pdf").unlink(missing_ok=True)
    base.with_suffix(".log").unlink(missing_ok=True)
    shutil.rmtree(files_dir(settings.data_dir, manuscript.id), ignore_errors=True)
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
    manuscript = _get_manuscript(db, user, manuscript_id)
    directory = files_dir(settings.data_dir, manuscript.id)
    directory.mkdir(parents=True, exist_ok=True)
    existing = sum(1 for f in directory.iterdir() if f.is_file())
    for upload in files:
        content = upload.file.read()
        if not content or len(content) > MAX_FILE_BYTES:
            raise HTTPException(422, f"{upload.filename}: empty or over 25 MB.")
        name = safe_project_filename(upload.filename)
        if name in ("main.tex",):
            raise HTTPException(
                422, "main.tex is the editor's document — edit it there."
            )
        if not (directory / name).exists():
            existing += 1
            if existing > MAX_FILES:
                raise HTTPException(422, f"A manuscript holds at most {MAX_FILES} files.")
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
    manuscript = _get_manuscript(db, user, manuscript_id)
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
    manuscript = _get_manuscript(db, user, manuscript_id)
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
    land in the report's log_tail, not as a job failure."""
    manuscript = _get_manuscript(db, user, manuscript_id)
    if detect_engine() is None:
        raise HTTPException(
            422,
            "No LaTeX engine on the server. Install tectonic (a single "
            "binary — tectonic-typesetting.github.io) or TeX Live, then "
            "restart ResearchShelf.",
        )
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        job_manuscript = job_db.get(Manuscript, manuscript.id)
        return compile_manuscript(job_db, job_manuscript, data_dir)

    return request.app.state.jobs.start("latex", 0, work, user_id=user.id)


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
