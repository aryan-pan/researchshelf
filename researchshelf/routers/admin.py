import platform

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import __version__, server_settings
from ..config import Settings
from ..deps import (
    get_current_user,
    get_db,
    get_library_with_role,
    get_settings_dep,
    require_admin,
)
from ..models import Annotation, ApiKey, Library, Paper, Role, User
from ..schemas import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    JobOut,
    ServerInfo,
    ServerSettingsModel,
    UserOut,
    UserPatch,
)
from ..security import hash_password, new_token

router = APIRouter(prefix="/api", tags=["admin"])


@router.get("/server-settings", response_model=ServerSettingsModel)
def get_server_settings(
    db: Session = Depends(get_db), _admin: User = Depends(require_admin)
):
    return server_settings.all_settings(db)


@router.put("/server-settings", response_model=ServerSettingsModel)
def put_server_settings(
    req: ServerSettingsModel,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    return server_settings.update_settings(db, req.model_dump(exclude_unset=True))


@router.get("/server-info", response_model=ServerInfo)
def server_info(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings_dep),
):
    db_file = settings.data_dir / "researchshelf.db"
    count = lambda model: db.scalar(select(func.count(model.id))) or 0  # noqa: E731
    return ServerInfo(
        version=__version__,
        data_dir=str(settings.data_dir.resolve()),
        database_bytes=db_file.stat().st_size if db_file.exists() else 0,
        users=count(User),
        libraries=count(Library),
        papers=count(Paper),
        annotations=count(Annotation),
        platform=f"Python {platform.python_version()} on {platform.system()}",
    )


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(request: Request, _admin: User = Depends(require_admin)):
    """Recent background jobs across all libraries (admin transparency view)."""
    return request.app.state.jobs.recent()


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    if job.get("user_id"):
        if job["user_id"] != user.id and not user.is_admin:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    else:
        get_library_with_role(db, user, job["library_id"], Role.viewer)
    return job


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    return db.scalars(select(User).order_by(User.name)).all()


@router.patch("/users/{user_id}", response_model=UserOut)
def patch_user(
    user_id: int,
    req: UserPatch,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if req.is_admin is not None:
        if user.id == admin.id and not req.is_admin:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "You cannot remove your own admin role"
            )
        user.is_admin = req.is_admin
    if req.password:
        user.password_hash = hash_password(req.password)
    db.commit()
    db.refresh(user)
    return user


@router.get("/keys", response_model=list[ApiKeyOut])
def list_keys(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.scalars(
        select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.created_at)
    ).all()


@router.post("/keys", response_model=ApiKeyCreated, status_code=201)
def create_key(
    req: ApiKeyCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Mint a long-lived API key for agents/integrations. The plaintext
    token appears only in this response."""
    token, token_hash = new_token()
    key = ApiKey(user_id=user.id, name=req.name.strip(), token_hash=token_hash)
    db.add(key)
    db.commit()
    db.refresh(key)
    return ApiKeyCreated(id=key.id, name=key.name, created_at=key.created_at, token=token)


@router.delete("/keys/{key_id}", status_code=204)
def revoke_key(
    key_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    key = db.get(ApiKey, key_id)
    if key is None or (key.user_id != user.id and not user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Key not found")
    db.delete(key)
    db.commit()
