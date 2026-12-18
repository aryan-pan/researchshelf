"""Getting data out: a member's personal export and admin server backups."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import addons, backup, server_settings, texinstall
from ..config import Settings
from ..deps import get_current_user, get_db, get_settings_dep, require_admin
from ..models import User
from ..schemas import BackupList, BackupOut, BackupRequest, ExportInfo, ExportRequest, JobOut
from ..server_settings import get_int

router = APIRouter(prefix="/api", tags=["data"])


def _mtime(path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


@router.get("/me/export", response_model=ExportInfo)
def export_info(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    path = backup.export_path(settings.data_dir, user.id)
    if not path.is_file():
        return ExportInfo(ready=False)
    return ExportInfo(ready=True, created_at=_mtime(path), bytes=path.stat().st_size)


@router.post("/me/export", response_model=JobOut, status_code=202)
def start_export(
    req: ExportRequest,
    request: Request,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Build "all my data" as a zip: references, notes, highlights, project
    briefs, manuscripts, and optionally PDFs. Background job; download the
    result from GET /api/me/export/file. Kept for a week."""
    user_id, data_dir = user.id, settings.data_dir

    def work(job_db: Session) -> dict:
        return backup.export_user_data(
            job_db, job_db.get(User, user_id), data_dir, req.include_pdfs
        )

    return request.app.state.jobs.start("data-export", 0, work, user_id=user.id)


@router.get("/me/export/file")
def download_export(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    path = backup.export_path(settings.data_dir, user.id)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No export yet")
    stamp = _mtime(path).strftime("%Y-%m-%d")
    return FileResponse(
        path, media_type="application/zip", filename=f"researchshelf-export-{stamp}.zip"
    )


@router.delete("/me/export", status_code=204)
def delete_export(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    backup.export_path(settings.data_dir, user.id).unlink(missing_ok=True)


@router.get("/admin/backups", response_model=BackupList)
def list_backups(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    folder = backup.backup_dir(db, settings.data_dir)
    return BackupList(
        folder=str(folder),
        interval_hours=get_int(db, "backup_interval_hours"),
        keep=get_int(db, "backup_keep"),
        backups=[
            BackupOut(name=p.name, bytes=p.stat().st_size, created_at=_mtime(p))
            for p in backup.list_backups(folder)
        ],
    )


@router.post("/admin/backups", response_model=JobOut, status_code=202)
def take_backup(
    req: BackupRequest,
    request: Request,
    admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    """Back up now. Background job; the report names the new file."""
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        return backup.create_backup(job_db, data_dir, req.include_files)

    return request.app.state.jobs.start("backup", 0, work, user_id=admin.id)


@router.post("/admin/latex-engine", response_model=JobOut, status_code=202)
def install_latex_engine(request: Request, admin: User = Depends(require_admin)):
    """Download tectonic into the data directory (from github.com, checked
    against a pinned checksum). Background job; the report says whether it
    is installed."""

    def work(job_db: Session) -> dict:
        try:
            texinstall.install()
        except texinstall.InstallError as exc:
            return {"installed": False, "error": str(exc)}
        return {"installed": True, "version": texinstall.VERSION}

    return request.app.state.jobs.start("latex-engine", 0, work, user_id=admin.id)


@router.post("/admin/addons/{name}", response_model=JobOut, status_code=202)
def install_addon(name: str, request: Request, admin: User = Depends(require_admin)):
    """Have the server install an optional part for itself: ``tectonic``,
    ``kokoro`` (local narration), ``chatterbox`` (GPU voice models), ``ocr``
    or ``grobid`` (a Docker container). Background job; the report says whether it is installed.
    Installing narration or GROBID also switches it on if nothing else is."""
    if name != "tectonic" and not addons.installable(name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing to install by that name here")

    def work(job_db: Session) -> dict:
        try:
            if name == "tectonic":
                texinstall.install()
            else:
                addons.install(name)
        except (addons.InstallError, texinstall.InstallError) as exc:
            return {"installed": False, "error": str(exc)}
        conf = server_settings.all_settings(job_db)
        if name in ("kokoro", "chatterbox") and not conf.get("tts_provider"):
            server_settings.update_settings(job_db, {"tts_provider": name})
        if name == "grobid" and not conf.get("grobid_url"):
            server_settings.update_settings(job_db, {"grobid_url": addons.GROBID_URL})
        return {"installed": True}

    return request.app.state.jobs.start("install", 0, work, user_id=admin.id)


def _backup(db: Session, settings: Settings, name: str):
    path = backup.backup_file(backup.backup_dir(db, settings.data_dir), name)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Backup not found")
    return path


@router.get("/admin/backups/{name}")
def download_backup(
    name: str,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    return FileResponse(_backup(db, settings, name), media_type="application/zip", filename=name)


@router.delete("/admin/backups/{name}", status_code=204)
def delete_backup(
    name: str,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    _backup(db, settings, name).unlink(missing_ok=True)
