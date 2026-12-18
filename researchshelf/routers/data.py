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


def _start_install(name: str, request: Request, admin: User) -> dict:
    """The job installing ``name``: the one already running, or a new one."""
    jobs = request.app.state.jobs

    def work(job_db: Session) -> dict:
        error = ""
        try:
            if name == "tectonic":
                addons.report(name, "Downloading tectonic")
                texinstall.install()
            else:
                addons.install(name)
        except (addons.InstallError, texinstall.InstallError) as exc:
            error = str(exc)
            return {"installed": False, "error": error}
        except Exception as exc:
            error = "The install stopped unexpectedly."
            raise exc
        finally:
            addons.finish(name, error)
        conf = server_settings.all_settings(job_db)
        if name in ("kokoro", "chatterbox") and not conf.get("tts_provider"):
            server_settings.update_settings(job_db, {"tts_provider": name})
        if name == "grobid" and not conf.get("grobid_url"):
            server_settings.update_settings(job_db, {"grobid_url": addons.GROBID_URL})
        return {"installed": True}

    job_id, _started = addons.claim(
        name, lambda: jobs.start("install", 0, work, user_id=admin.id)["id"]
    )
    return jobs.get(job_id)


@router.post("/admin/latex-engine", response_model=JobOut, status_code=202)
def install_latex_engine(request: Request, admin: User = Depends(require_admin)):
    """Download tectonic into the data directory (from github.com, checked
    against a pinned checksum). Background job; the report says whether it
    is installed."""
    return _start_install("tectonic", request, admin)


@router.post("/admin/addons/{name}", response_model=JobOut, status_code=202)
def install_addon(name: str, request: Request, admin: User = Depends(require_admin)):
    """Have the server install an optional part for itself: ``tectonic``,
    ``kokoro`` (local narration), ``chatterbox`` (GPU voice models), ``ocr``
    or ``grobid`` (a Docker container). Background job; the report says
    whether it is installed. Asking again while it runs returns the same
    job. Installing narration or GROBID also switches it on if nothing
    else is."""
    if name != "tectonic" and not addons.installable(name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing to install by that name here")
    return _start_install(name, request, admin)


@router.get("/admin/addons/{name}")
def addon_state(name: str, _admin: User = Depends(require_admin)):
    """Whether an install is running, what it is doing, and how the last
    one ended."""
    if name != "tectonic" and name not in addons.ADDONS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing to install by that name here")
    installed = (texinstall.installed() is not None if name == "tectonic"
                 else addons.installed(name))
    return {"installed": installed, **addons.install_state(name)}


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
