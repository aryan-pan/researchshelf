import json
import os
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import clipping, fts, integrity, itemtypes, journal, ocr, refimport, removal
from .. import sync as sync_module
from .. import watch as watch_module
from ..bibtex import library_to_bibtex, scoped_bibtex
from ..citations import build_graph, refresh_papers
from ..config import Settings
from ..dedupe import find_duplicates, merge_papers
from ..deps import (
    get_current_user,
    get_db,
    get_library_with_role,
    get_settings_dep,
    library_role,
)
from ..exports import library_to_csl_json, library_to_ris, notes_markdown
from ..ingest import create_fileless, ingest_pdf, set_paper_tags
from ..models import (
    ROLE_ORDER,
    Annotation,
    AnnotationComment,
    Collection,
    CollectionPaper,
    Library,
    LibraryMember,
    LibrarySync,
    LibraryWatch,
    Note,
    Paper,
    PaperDetail,
    PaperTag,
    ReadingState,
    ReadingStatus,
    RetractionStatus,
    Role,
    SavedSearch,
    Share,
    ShareScope,
    Tag,
    User,
)
from ..notify import notify
from ..resolver import ResolveError, resolve_and_add
from ..scanner import scan_library
from ..schemas import (
    ActivityEvent,
    CitationRefreshReport,
    ClipIn,
    CollectionCreate,
    CollectionOut,
    GraphOut,
    JobOut,
    LibraryCreate,
    LibraryDetailOut,
    LibraryOut,
    LibraryPatch,
    LibraryStats,
    MemberUpsert,
    MergeRequest,
    NameCount,
    PaperCreate,
    PaperListItem,
    PaperOut,
    ReadingBreakdown,
    ResolveRequest,
    SavedSearchIn,
    SavedSearchOut,
    SyncIn,
    SyncOut,
    TagOut,
    UploadReport,
    WatchIn,
    WatchOut,
    YearCount,
    ZoteroImportRequest,
    ZoteroUploadBatch,
    ZoteroUploadOut,
)
from ..server_settings import (
    all_settings,
    effective_settings,
    get_bool,
    get_float,
    get_setting,
    oversized_upload,
)
from ..zotero import import_zotero
from .papers import paper_out

router = APIRouter(prefix="/api/libraries", tags=["libraries"])


def _export(db: Session, user: User, library_id: int, formatter, media_type: str):
    """Every whole-library export reads the same papers in the same order;
    only the formatter differs."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    papers = db.scalars(
        select(Paper).where(Paper.library_id == library.id).order_by(Paper.id)
    ).all()
    return PlainTextResponse(formatter(papers), media_type=media_type)


def _paper_count(db: Session, library_id: int) -> int:
    return db.scalar(select(func.count(Paper.id)).where(Paper.library_id == library_id)) or 0


def _my_role(db: Session, user: User, library_id: int) -> Role | None:
    return library_role(db, user, library_id)


@router.get("", response_model=list[LibraryOut])
def list_libraries(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.is_admin:
        libraries = db.scalars(select(Library)).all()
    else:
        libraries = db.scalars(
            select(Library)
            .join(LibraryMember)
            .where(LibraryMember.user_id == user.id)
        ).all()
    library_ids = [lib.id for lib in libraries]
    counts = dict(
        db.execute(
            select(Paper.library_id, func.count(Paper.id))
            .where(Paper.library_id.in_(library_ids))
            .group_by(Paper.library_id)
        ).all()
    ) if library_ids else {}
    roles = dict(
        db.execute(
            select(LibraryMember.library_id, LibraryMember.role).where(
                LibraryMember.library_id.in_(library_ids),
                LibraryMember.user_id == user.id,
            )
        ).all()
    ) if library_ids else {}
    return [
        LibraryOut(
            id=lib.id,
            name=lib.name,
            folder_path=lib.folder_path,
            paper_count=counts.get(lib.id, 0),
            my_role=Role.owner if user.is_admin else roles.get(lib.id),
        )
        for lib in libraries
    ]


FOLDER_MISSING = "FOLDER_MISSING: "
SERVER_PATH_ADMIN_ONLY = (
    "Only a server admin can point ResearchShelf at a folder on the server. "
)


def _require_server_path_admin(user: User, hint: str) -> None:
    """Naming an arbitrary server path lets the server read (and scan,
    import or serve) whatever lives there, so only admins may do it."""
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SERVER_PATH_ADMIN_ONLY + hint)


def _resolve_folder(
    settings: Settings, name: str, folder_path: str | None, create_folder: bool
) -> str:
    """Normalize the library folder. No path given → a managed folder under
    the server's data directory. A missing path → 422 the UI turns into a
    'create it?' prompt, unless create_folder is set."""
    if not folder_path or not folder_path.strip():
        slug = re.sub(r"[^\w\- ]", "", name).strip().replace(" ", "-").lower() or "library"
        base = (settings.data_dir / "libraries").resolve()
        folder = base / slug
        counter = 2
        while folder.exists():
            folder = base / f"{slug}-{counter}"
            counter += 1
        folder.mkdir(parents=True)
        return str(folder)

    folder = Path(folder_path).expanduser()
    try:
        folder = folder.resolve()
        if folder.exists():
            if not folder.is_dir():
                raise HTTPException(
                    422, f"{folder} is not a directory"
                )
        elif create_folder:
            folder.mkdir(parents=True)
        else:
            raise HTTPException(
                422, f"{FOLDER_MISSING}{folder}"
            )
    except OSError as exc:
        raise HTTPException(422, f"Cannot use {folder}: {exc}") from exc
    return str(folder)


def _same_folder(requested: str, current: str) -> bool:
    try:
        return Path(requested.strip()).expanduser().resolve() == Path(current).resolve()
    except OSError:
        return False


@router.post("", response_model=LibraryOut, status_code=201)
def create_library(
    req: LibraryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    if req.folder_path and req.folder_path.strip():
        _require_server_path_admin(
            user,
            "Leave the folder empty and ResearchShelf will manage one for this library.",
        )
    folder = _resolve_folder(settings, req.name, req.folder_path, req.create_folder)
    library = Library(name=req.name, folder_path=folder, created_by=user.id)
    library.members.append(LibraryMember(user_id=user.id, role=Role.owner))
    db.add(library)
    db.commit()
    db.refresh(library)
    return LibraryOut(
        id=library.id,
        name=library.name,
        folder_path=library.folder_path,
        my_role=Role.owner,
    )


DEFAULT_LIBRARY_NAME = "My papers"


@router.post("/default", response_model=LibraryOut)
def default_library(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """The library the caller's new papers go to when they don't choose
    one: the first they can add to. Someone with none gets one, in a folder
    ResearchShelf manages."""
    rows = db.execute(
        select(Library, LibraryMember.role)
        .join(LibraryMember, LibraryMember.library_id == Library.id)
        .where(LibraryMember.user_id == user.id)
        .order_by(Library.id)
    ).all()
    for library, role in rows:
        if ROLE_ORDER[role] >= ROLE_ORDER[Role.editor]:
            return LibraryOut(id=library.id, name=library.name,
                              folder_path=library.folder_path, my_role=role)
    folder = _resolve_folder(settings, DEFAULT_LIBRARY_NAME, None, False)
    library = Library(name=DEFAULT_LIBRARY_NAME, folder_path=folder, created_by=user.id)
    library.members.append(LibraryMember(user_id=user.id, role=Role.owner))
    db.add(library)
    db.commit()
    db.refresh(library)
    return LibraryOut(id=library.id, name=library.name, folder_path=library.folder_path,
                      my_role=Role.owner)


@router.patch("/{library_id}", response_model=LibraryOut)
def patch_library(
    library_id: int,
    req: LibraryPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    library = get_library_with_role(db, user, library_id, Role.owner)
    if req.name is not None and req.name.strip():
        library.name = req.name.strip()
    if req.folder_path is not None and req.folder_path.strip() and not _same_folder(
        req.folder_path, library.folder_path
    ):
        _require_server_path_admin(user, "Ask an admin to move this library's folder.")
        library.folder_path = _resolve_folder(
            settings, library.name, req.folder_path, req.create_folder
        )
    db.commit()
    db.refresh(library)
    return LibraryOut(
        id=library.id,
        name=library.name,
        folder_path=library.folder_path,
        paper_count=_paper_count(db, library.id),
        my_role=_my_role(db, user, library.id),
    )


@router.get("/{library_id}", response_model=LibraryDetailOut)
def get_library(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return LibraryDetailOut(
        id=library.id,
        name=library.name,
        folder_path=library.folder_path,
        paper_count=_paper_count(db, library.id),
        my_role=_my_role(db, user, library.id),
        members=[{"user": m.user, "role": m.role} for m in library.members],
    )


@router.post("/{library_id}/members", status_code=204)
def upsert_member(
    library_id: int,
    req: MemberUpsert,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.owner)
    member_user = db.scalar(select(User).where(User.email == req.email))
    if member_user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No user with that email")
    membership = db.scalar(
        select(LibraryMember).where(
            LibraryMember.library_id == library.id,
            LibraryMember.user_id == member_user.id,
        )
    )
    if membership:
        membership.role = req.role
    else:
        db.add(LibraryMember(library_id=library.id, user_id=member_user.id, role=req.role))
        notify(
            db, [member_user.id], "membership",
            f"{user.name} added you to the library {library.name}",
            f"Your role: {req.role.value}.",
            f"/libraries/{library.id}",
            actor_id=user.id,
        )
    db.commit()


@router.delete("/{library_id}/members/{user_id}", status_code=204)
def remove_member(
    library_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Take someone off a library. The last owner stays."""
    library = get_library_with_role(db, user, library_id, Role.owner)
    membership = db.scalar(
        select(LibraryMember).where(
            LibraryMember.library_id == library.id, LibraryMember.user_id == user_id
        )
    )
    if membership is None:
        return
    if membership.role == Role.owner:
        owners = [m for m in library.members if m.role == Role.owner]
        if len(owners) < 2:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "A library needs at least one owner"
            )
    db.delete(membership)
    db.commit()


@router.delete("/{library_id}", status_code=204)
def delete_library(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Delete a library and its papers. Files in a folder the user chose
    stay on disk; a folder the server made is removed."""
    library = get_library_with_role(db, user, library_id, Role.owner)
    removal.delete_library(db, library, settings.data_dir)
    db.commit()


@router.post("/{library_id}/scan", response_model=JobOut, status_code=202)
def scan(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Start a folder scan as a background job; poll GET /api/jobs/{id}."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    library_id = library.id

    def work(job_db: Session) -> dict:
        job_library = job_db.get(Library, library_id)
        return scan_library(job_db, job_library, effective_settings(job_db, settings))

    return request.app.state.jobs.start("scan", library_id, work)


@router.get("/{library_id}/jobs", response_model=list[JobOut])
def library_jobs(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return request.app.state.jobs.for_library(library.id)


@router.post("/{library_id}/upload", response_model=UploadReport)
def upload_papers(
    library_id: int,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Upload PDFs directly: each file is stored in the library's uploads
    folder and indexed through the same pipeline as a scan."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    if refusal := oversized_upload(db, files):
        raise HTTPException(413, refusal)
    settings = effective_settings(db, settings)
    report = UploadReport()
    for upload in files:
        name = upload.filename or "upload.pdf"
        content = upload.file.read()
        if not name.lower().endswith(".pdf") or not content.startswith(b"%PDF"):
            report.invalid.append(name)
            continue
        paper = ingest_pdf(db, library, content, name, settings)
        if paper is None:
            report.duplicates += 1
        else:
            report.added.append(PaperOut.model_validate(paper))
    db.commit()
    return report


@router.post("/{library_id}/resolve", response_model=PaperOut, status_code=201)
def resolve_paper(
    library_id: int,
    req: ResolveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Add a paper by DOI/arXiv id/URL: metadata from Crossref/arXiv (and
    any keyed publisher APIs), PDF from legal open-access sources (arXiv,
    Unpaywall). With allow_fileless, paywalled papers are kept as
    metadata-only entries."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    try:
        paper = resolve_and_add(
            db,
            library,
            req.query,
            effective_settings(db, settings),
            all_settings(db),
            allow_fileless=req.allow_fileless,
        )
    except ResolveError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return paper_out(db, paper)


@router.post("/{library_id}/clips", response_model=PaperOut, status_code=201)
def save_clip(
    library_id: int,
    req: ClipIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Save a web page from the browser button: a Web page item, its
    readable text as a Markdown snapshot attachment (searchable), and the
    selected passage as the caller's note. 409 when the address is already
    saved in this library."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    if existing := clipping.find_clip(db, library.id, req.url):
        raise HTTPException(409, f"Already saved as “{existing.title}” (paper {existing.id}).")
    paper = clipping.save_clip(db, library, user.id, req.model_dump())
    db.commit()
    db.refresh(paper)
    return paper_out(db, paper)


@router.post("/{library_id}/papers", response_model=PaperOut, status_code=201)
def create_paper(
    library_id: int,
    req: PaperCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create a metadata-only entry (no PDF yet). Used by the connector for
    captures without a file and open to agents; attach the PDF later via
    POST /api/papers/{id}/file."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    if req.item_type not in itemtypes.TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown item type")
    try:
        details = itemtypes.check_typed_fields(req.details)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, itemtypes.field_error("isbn", str(exc))
        ) from exc
    paper = create_fileless(db, library, req.model_dump(), source="manual")
    if paper is None:
        raise HTTPException(409, "A paper with this DOI/arXiv id is already in the library.")
    if req.tags:
        set_paper_tags(db, paper, req.tags)
    itemtypes.set_details(db, paper, req.item_type, details)
    db.commit()
    db.refresh(paper)
    return paper_out(db, paper)


@router.get("/{library_id}/collections", response_model=list[CollectionOut])
def list_collections(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    counts = dict(
        db.execute(
            select(CollectionPaper.collection_id, func.count(CollectionPaper.id))
            .join(Collection, Collection.id == CollectionPaper.collection_id)
            .where(Collection.library_id == library.id)
            .group_by(CollectionPaper.collection_id)
        ).all()
    )
    return [
        CollectionOut(
            id=c.id, name=c.name, parent_id=c.parent_id, paper_count=counts.get(c.id, 0)
        )
        for c in db.scalars(
            select(Collection)
            .where(Collection.library_id == library.id)
            .order_by(Collection.name)
        )
    ]


@router.post("/{library_id}/collections", response_model=CollectionOut, status_code=201)
def create_collection(
    library_id: int,
    req: CollectionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.editor)
    if req.parent_id is not None:
        parent = db.get(Collection, req.parent_id)
        if parent is None or parent.library_id != library.id:
            raise HTTPException(422, "Parent collection is not in this library.")
    collection = Collection(
        library_id=library.id, name=req.name.strip(), parent_id=req.parent_id
    )
    db.add(collection)
    db.commit()
    db.refresh(collection)
    return CollectionOut(
        id=collection.id, name=collection.name, parent_id=collection.parent_id
    )


@router.post("/{library_id}/import/zotero", response_model=JobOut, status_code=202)
def zotero_import(
    library_id: int,
    req: ZoteroImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Import a Zotero library from its data directory on the server (the
    folder containing zotero.sqlite and storage/), as a background job.
    Items with PDF attachments become papers; their child notes become the
    importing user's notes; collections and tags are preserved. Server
    paths are admin-only; everyone else uploads an archive."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    _require_server_path_admin(user, "Upload a zip of your Zotero folder instead.")
    zotero_dir = Path(req.zotero_dir).expanduser()
    if not (zotero_dir / "zotero.sqlite").is_file():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"no zotero.sqlite in {zotero_dir}"
        )
    library_id, user_id = library.id, user.id

    def work(job_db: Session) -> dict:
        job_library = job_db.get(Library, library_id)
        return import_zotero(
            job_db, job_library, zotero_dir, user_id, include_fileless=req.include_fileless
        )

    return request.app.state.jobs.start("zotero-import", library_id, work)


@router.post(
    "/{library_id}/import/zotero-archive", response_model=JobOut, status_code=202
)
def zotero_import_archive(
    library_id: int,
    request: Request,
    archive: UploadFile = File(...),
    include_fileless: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Import from an uploaded zip of the Zotero data directory (background
    job) — for when the Zotero folder isn't on the server's filesystem."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    workdir = Path(tempfile.mkdtemp(prefix="researchshelf-zotero-"))
    zip_path = workdir / "zotero-archive.zip"
    with zip_path.open("wb") as out:
        shutil.copyfileobj(archive.file, out)

    extracted = workdir / "extracted"
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                target = extracted / member.filename
                if not target.resolve().is_relative_to(extracted.resolve()):
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST, "Archive contains unsafe paths"
                    )
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    except zipfile.BadZipFile as exc:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Not a valid zip archive") from exc

    sqlite_file = next(extracted.rglob("zotero.sqlite"), None)
    if sqlite_file is None:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No zotero.sqlite found in the archive — zip your whole Zotero "
            "data folder including storage/",
        )

    library_id, user_id, zotero_dir = library.id, user.id, sqlite_file.parent

    def work(job_db: Session) -> dict:
        try:
            job_library = job_db.get(Library, library_id)
            return import_zotero(
                job_db, job_library, zotero_dir, user_id, confine=True,
                include_fileless=include_fileless,
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    return request.app.state.jobs.start("zotero-import", library_id, work)


ZOTERO_STAGE_TTL_HOURS = 24
_ZOTERO_STAGE_PATH = re.compile(r"^(zotero\.sqlite|storage/[A-Za-z0-9]{8}/[^/\\]+\.pdf)$", re.I)
_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")


def _zotero_stage_root(settings: Settings) -> Path:
    return settings.data_dir / "uploads"


def _prune_zotero_stages(settings: Settings) -> None:
    root = _zotero_stage_root(settings)
    if not root.is_dir():
        return
    cutoff = time.time() - ZOTERO_STAGE_TTL_HOURS * 3600
    for child in root.glob("zotero-*"):
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
        except OSError:
            continue


def _zotero_stage(settings: Settings, library_id: int, user_id: int, upload_id: str) -> Path:
    """The staging folder of one folder upload, only for whoever started it
    and for the library it was started on."""
    stage = _zotero_stage_root(settings) / f"zotero-{upload_id}"
    meta = stage / "upload.json"
    if not _UPLOAD_ID.match(upload_id) or not meta.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Upload not found")
    info = json.loads(meta.read_text())
    if info.get("user_id") != user_id or info.get("library_id") != library_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Upload not found")
    return stage


@router.post(
    "/{library_id}/import/zotero-folder", response_model=ZoteroUploadOut, status_code=201
)
def start_zotero_folder_upload(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Begin importing a Zotero data folder picked in the browser. The page
    sends ``zotero.sqlite`` and the PDFs under ``storage/`` in batches
    (``.../files``), then ``.../finish`` starts the import job. Nothing
    needs zipping, and only the files the import reads are sent."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    _prune_zotero_stages(settings)
    upload_id = uuid.uuid4().hex
    stage = _zotero_stage_root(settings) / f"zotero-{upload_id}"
    (stage / "data").mkdir(parents=True)
    (stage / "upload.json").write_text(
        json.dumps({"user_id": user.id, "library_id": library.id})
    )
    return ZoteroUploadOut(upload_id=upload_id)


@router.post(
    "/{library_id}/import/zotero-folder/{upload_id}/files", response_model=ZoteroUploadBatch
)
def add_zotero_folder_files(
    library_id: int,
    upload_id: str,
    files: list[UploadFile] = File(...),
    paths: list[str] = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """One batch of files, each with its path inside the Zotero folder
    (``zotero.sqlite`` or ``storage/<KEY>/<name>.pdf``)."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    stage = _zotero_stage(settings, library.id, user.id, upload_id)
    if len(paths) != len(files):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "One path per file")
    root = (stage / "data").resolve()
    targets = []
    for rel in paths:
        rel = rel.replace("\\", "/").lstrip("/")
        target = (root / rel).resolve()
        if not _ZOTERO_STAGE_PATH.match(rel) or not target.is_relative_to(root):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"{rel} isn't part of a Zotero data folder this import reads",
            )
        targets.append(target)
    pdfs = [f for f, rel in zip(files, paths, strict=True) if rel.lower().endswith(".pdf")]
    if refusal := oversized_upload(db, pdfs):
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, refusal)
    for upload, target in zip(files, targets, strict=True):
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            shutil.copyfileobj(upload.file, out)
    os.utime(stage)
    return ZoteroUploadBatch(received=len(files))


@router.post(
    "/{library_id}/import/zotero-folder/{upload_id}/finish",
    response_model=JobOut,
    status_code=202,
)
def finish_zotero_folder_upload(
    library_id: int,
    upload_id: str,
    request: Request,
    include_fileless: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    library = get_library_with_role(db, user, library_id, Role.editor)
    stage = _zotero_stage(settings, library.id, user.id, upload_id)
    zotero_dir = stage / "data"
    if not (zotero_dir / "zotero.sqlite").is_file():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No zotero.sqlite arrived — choose the Zotero data folder itself, the "
            "one holding zotero.sqlite and storage/",
        )
    library_id, user_id = library.id, user.id

    def work(job_db: Session) -> dict:
        try:
            job_library = job_db.get(Library, library_id)
            return import_zotero(
                job_db, job_library, zotero_dir, user_id, confine=True,
                include_fileless=include_fileless,
            )
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    return request.app.state.jobs.start("zotero-import", library_id, work)


@router.delete("/{library_id}/import/zotero-folder/{upload_id}", status_code=204)
def cancel_zotero_folder_upload(
    library_id: int,
    upload_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    library = get_library_with_role(db, user, library_id, Role.editor)
    shutil.rmtree(_zotero_stage(settings, library.id, user.id, upload_id), ignore_errors=True)


REFERENCE_FILE_MAX_MB = 100


@router.post("/{library_id}/import/references", response_model=JobOut, status_code=202)
def import_reference_file(
    library_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Import a BibTeX (.bib), RIS (.ris) or CSL-JSON (.json) file — exports
    from Mendeley, EndNote, Paperpile, JabRef or Zotero — as metadata-only
    entries. Background job; the report counts added, duplicate and skipped
    entries."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    raw = file.file.read(REFERENCE_FILE_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > REFERENCE_FILE_MAX_MB * 1024 * 1024:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Reference files are limited to {REFERENCE_FILE_MAX_MB} MB",
        )
    filename = file.filename or ""
    try:
        fmt = refimport.detect_format(filename, raw[:65536].decode("utf-8", "replace"))
    except Exception:
        fmt = None
    if fmt is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "That isn't a BibTeX, RIS or CSL-JSON file",
        )
    library_id, user_id = library.id, user.id

    def work(job_db: Session) -> dict:
        try:
            fmt, entries = refimport.parse_file(filename, raw)
        except ValueError as exc:
            return {"format": "", "added": 0, "duplicates": 0, "skipped": 0,
                    "error": str(exc)}
        job_library = job_db.get(Library, library_id)
        report = refimport.import_entries(
            job_db, job_library, entries, user_id, source=f"import-{fmt}"
        )
        report.pop("paper_ids", None)
        return {"format": fmt, **report, "error": ""}

    return request.app.state.jobs.start("reference-import", library_id, work)


@router.get("/{library_id}/papers", response_model=list[PaperListItem])
def list_papers(
    library_id: int,
    q: str | None = None,
    status: ReadingStatus | None = None,
    collection_id: int | None = None,
    tag: str | None = None,
    item_type: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    query = (
        select(Paper, ReadingState, Note.id)
        .outerjoin(
            ReadingState,
            (ReadingState.paper_id == Paper.id) & (ReadingState.user_id == user.id),
        )
        .outerjoin(Note, (Note.paper_id == Paper.id) & (Note.user_id == user.id))
        .where(Paper.library_id == library.id)
    )
    if collection_id is not None:
        query = query.join(
            CollectionPaper,
            (CollectionPaper.paper_id == Paper.id)
            & (CollectionPaper.collection_id == collection_id),
        )
    if item_type == itemtypes.DEFAULT_TYPE:
        typed = select(PaperDetail.paper_id).where(PaperDetail.item_type != item_type)
        query = query.where(Paper.id.not_in(typed))
    elif item_type:
        query = query.where(
            Paper.id.in_(
                select(PaperDetail.paper_id).where(PaperDetail.item_type == item_type)
            )
        )
    if tag:
        query = query.join(PaperTag, PaperTag.paper_id == Paper.id).join(
            Tag, (Tag.id == PaperTag.tag_id) & (Tag.name == tag)
        )
    fts_hits: dict[int, str] = {}
    if q:
        fts_hits = fts.search(db, q)
        pattern = f"%{q}%"
        query = query.where(
            or_(
                Paper.title.ilike(pattern),
                Paper.authors_json.ilike(pattern),
                Paper.venue.ilike(pattern),
                Paper.doi.ilike(pattern),
                Paper.id.in_(fts_hits.keys()) if fts_hits else False,
            )
        )
    if status == ReadingStatus.unread:
        query = query.where(
            or_(ReadingState.status.is_(None), ReadingState.status == status)
        )
    elif status is not None:
        query = query.where(ReadingState.status == status)

    rows = db.execute(query.order_by(Paper.added_at.desc())).all()
    paper_ids = [paper.id for paper, _, _ in rows]
    tags_by_paper = _tags_for_papers(db, paper_ids)
    retractions = integrity.retractions_for(db, paper_ids)
    metrics = integrity.citation_metrics_for(db, paper_ids)
    details = itemtypes.details_for(db, paper_ids)
    items = []
    for paper, state, note_id in rows:
        item = PaperListItem.model_validate(paper)
        itemtypes.decorate(item, details.get(paper.id))
        if state:
            item.reading_status = state.status
            item.reading_page = state.page
        item.has_note = note_id is not None
        item.tags = tags_by_paper.get(paper.id, [])
        item.snippet = fts_hits.get(paper.id)
        retraction = retractions.get(paper.id)
        if retraction is not None:
            item.retracted = retraction.status == RetractionStatus.retracted
            item.retraction_source_url = retraction.source_url
            item.retraction_checked_at = retraction.checked_at
        metric = metrics.get(paper.id)
        if metric is not None:
            item.cited_by_count = metric.cited_by_count
            item.cited_by_checked_at = metric.checked_at
        items.append(item)
    return items


def _tags_for_papers(db: Session, paper_ids: list[int]) -> dict[int, list[str]]:
    if not paper_ids:
        return {}
    result: dict[int, list[str]] = {}
    for paper_id, name in db.execute(
        select(PaperTag.paper_id, Tag.name)
        .join(Tag, Tag.id == PaperTag.tag_id)
        .where(PaperTag.paper_id.in_(paper_ids))
        .order_by(Tag.name)
    ):
        result.setdefault(paper_id, []).append(name)
    return result


@router.get("/{library_id}/tags", response_model=list[TagOut])
def list_tags(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    rows = db.execute(
        select(Tag.name, func.count(PaperTag.id))
        .outerjoin(PaperTag, PaperTag.tag_id == Tag.id)
        .where(Tag.library_id == library.id)
        .group_by(Tag.id)
        .order_by(func.count(PaperTag.id).desc(), Tag.name)
    ).all()
    return [TagOut(name=name, paper_count=count) for name, count in rows]


@router.get("/{library_id}/stats", response_model=LibraryStats)
def library_stats(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    # Year and venue histograms are aggregates SQLite can do itself; only the
    # author lists have to come back row by row, and just that one column.
    paper_count = (
        db.scalar(select(func.count(Paper.id)).where(Paper.library_id == library.id)) or 0
    )
    years = {
        year: count
        for year, count in db.execute(
            select(Paper.year, func.count(Paper.id))
            .where(Paper.library_id == library.id, Paper.year.is_not(None))
            .group_by(Paper.year)
        )
    }
    venues = {
        venue: count
        for venue, count in db.execute(
            select(Paper.venue, func.count(Paper.id))
            .where(Paper.library_id == library.id, Paper.venue.is_not(None))
            .group_by(Paper.venue)
        )
    }
    authors: dict[str, int] = {}
    for (authors_json,) in db.execute(
        select(Paper.authors_json).where(Paper.library_id == library.id)
    ):
        for author in json.loads(authors_json or "[]"):
            authors[author] = authors.get(author, 0) + 1

    reading = ReadingBreakdown(unread=paper_count)
    for status_value, count in db.execute(
        select(ReadingState.status, func.count(ReadingState.id))
        .join(Paper, Paper.id == ReadingState.paper_id)
        .where(Paper.library_id == library.id, ReadingState.user_id == user.id)
        .group_by(ReadingState.status)
    ):
        if status_value == ReadingStatus.reading:
            reading.reading = count
            reading.unread -= count
        elif status_value == ReadingStatus.read:
            reading.read = count
            reading.unread -= count

    top = lambda counter, n=5: [  # noqa: E731
        NameCount(name=name, count=count)
        for name, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
    ]
    return LibraryStats(
        paper_count=paper_count,
        papers_by_year=[
            YearCount(year=year, count=count) for year, count in sorted(years.items())
        ],
        top_venues=top(venues),
        top_authors=top(authors),
        reading=reading,
    )


@router.get("/{library_id}/activity", response_model=list[ActivityEvent])
def activity(
    library_id: int,
    limit: int = 30,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Team pulse: papers added, members' reading milestones, and shared
    highlights/comments. Notes stay private and never appear here."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    events = [
        ActivityEvent(type="added", paper_id=p.id, paper_title=p.title, at=p.added_at)
        for p in db.scalars(
            select(Paper)
            .where(Paper.library_id == library.id)
            .order_by(Paper.added_at.desc())
            .limit(limit)
        )
    ]
    reading = db.execute(
        select(ReadingState, User.name, Paper)
        .join(Paper, ReadingState.paper_id == Paper.id)
        .join(User, ReadingState.user_id == User.id)
        .where(
            Paper.library_id == library.id,
            ReadingState.status != ReadingStatus.unread,
        )
        .order_by(ReadingState.updated_at.desc())
        .limit(limit)
    )
    events += [
        ActivityEvent(
            type=state.status.value,
            paper_id=paper.id,
            paper_title=paper.title,
            user_name=user_name,
            at=state.updated_at,
        )
        for state, user_name, paper in reading
    ]
    highlights = db.execute(
        select(Annotation, User.name, Paper)
        .join(Paper, Annotation.paper_id == Paper.id)
        .join(User, Annotation.user_id == User.id)
        .where(Paper.library_id == library.id)
        .order_by(Annotation.created_at.desc())
        .limit(limit)
    )
    events += [
        ActivityEvent(
            type="highlighted",
            paper_id=paper.id,
            paper_title=paper.title,
            user_name=user_name,
            at=annotation.created_at,
        )
        for annotation, user_name, paper in highlights
    ]
    comments = db.execute(
        select(AnnotationComment, User.name, Paper)
        .join(Annotation, AnnotationComment.annotation_id == Annotation.id)
        .join(Paper, Annotation.paper_id == Paper.id)
        .join(User, AnnotationComment.user_id == User.id)
        .where(Paper.library_id == library.id)
        .order_by(AnnotationComment.created_at.desc())
        .limit(limit)
    )
    events += [
        ActivityEvent(
            type="commented",
            paper_id=paper.id,
            paper_title=paper.title,
            user_name=user_name,
            at=comment.created_at,
        )
        for comment, user_name, paper in comments
    ]
    events.sort(key=lambda e: e.at, reverse=True)
    return events[:limit]


@router.get("/{library_id}/notes/export.md", response_class=PlainTextResponse)
def export_notes(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The requesting user's notes and highlights across the library,
    assembled into a single literature-review Markdown document."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return PlainTextResponse(notes_markdown(db, user, library), media_type="text/markdown")


@router.get("/{library_id}/graph", response_model=GraphOut)
def library_graph(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    papers = db.scalars(select(Paper).where(Paper.library_id == library.id)).all()
    return build_graph(db, papers, user.id)


@router.post("/{library_id}/citations/refresh", response_model=JobOut, status_code=202)
def refresh_citations(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fetch reference lists for papers with none stored yet — Semantic
    Scholar by DOI/arXiv id, then GROBID parsing the PDFs when configured.
    Background job; poll GET /api/jobs/{id} for a CitationRefreshReport."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    library_id = library.id

    def work(job_db: Session) -> dict:
        papers = job_db.scalars(select(Paper).where(Paper.library_id == library_id)).all()
        report = refresh_papers(job_db, papers)
        return CitationRefreshReport(**report).model_dump()

    return request.app.state.jobs.start("citations-refresh", library_id, work)


_INTEGRITY_CHECKS = {
    "integrity_retractions_enabled": "Retraction checks",
    "integrity_preprints_enabled": "Preprint → published checks",
    "integrity_cited_by_enabled": "Cited-by counts",
}


def _require_integrity_enabled(db: Session, switch: str) -> None:
    if not get_bool(db, "research_integrity_enabled"):
        raise HTTPException(
            422,
            "Research integrity checks are disabled by the admin. An admin can "
            "turn them back on under Settings → Server → External services & privacy.",
        )
    if not get_bool(db, switch):
        raise HTTPException(
            422,
            f"{_INTEGRITY_CHECKS[switch]} are turned off on this server. An admin "
            "can turn them back on under Settings → Server → External services & privacy.",
        )


@router.post("/{library_id}/retractions/check", response_model=JobOut, status_code=202)
def check_retractions(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Sweep every paper with a DOI against Crossref's retraction data
    (which also carries the Retraction Watch dataset) and flag any that
    have been retracted. Background job; poll GET /api/jobs/{id}."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    _require_integrity_enabled(db, "integrity_retractions_enabled")
    library_id, user_id = library.id, user.id

    def work(job_db: Session) -> dict:
        papers = job_db.scalars(select(Paper).where(Paper.library_id == library_id)).all()
        return integrity.sweep_retractions(
            job_db, papers, timeout=get_float(job_db, "external_timeout"), actor_id=user_id
        )

    return request.app.state.jobs.start("retraction-check", library_id, work)


@router.post("/{library_id}/preprints/check", response_model=JobOut, status_code=202)
def check_preprints(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Sweep DOI-less arXiv papers for a peer-reviewed version, matched by
    title against Crossref. Results wait on the paper page for the user to
    accept or dismiss — nothing is overwritten automatically. Background
    job; poll GET /api/jobs/{id}."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    _require_integrity_enabled(db, "integrity_preprints_enabled")
    library_id, user_id = library.id, user.id

    def work(job_db: Session) -> dict:
        papers = job_db.scalars(select(Paper).where(Paper.library_id == library_id)).all()
        return integrity.sweep_published_updates(
            job_db,
            papers,
            timeout=get_float(job_db, "external_timeout"),
            threshold=get_float(job_db, "integrity_title_threshold"),
            actor_id=user_id,
        )

    return request.app.state.jobs.start("preprint-check", library_id, work)


@router.post("/{library_id}/citation-metrics/refresh", response_model=JobOut, status_code=202)
def refresh_citation_metrics(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Refresh OpenAlex cited-by counts for papers with a DOI or arXiv id.
    Cached, not fetched on ordinary page loads — this is the on-demand
    refresh. Background job; poll GET /api/jobs/{id}."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    _require_integrity_enabled(db, "integrity_cited_by_enabled")
    library_id = library.id

    def work(job_db: Session) -> dict:
        papers = job_db.scalars(select(Paper).where(Paper.library_id == library_id)).all()
        return integrity.refresh_citation_metrics(
            job_db,
            papers,
            email=get_setting(job_db, "contact_email"),
            timeout=get_float(job_db, "external_timeout"),
        )

    return request.app.state.jobs.start("citation-metrics-refresh", library_id, work)


@router.get("/{library_id}/searches", response_model=list[SavedSearchOut])
def list_saved_searches(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return db.scalars(
        select(SavedSearch)
        .where(SavedSearch.library_id == library.id, SavedSearch.user_id == user.id)
        .order_by(SavedSearch.id)
    ).all()


@router.post("/{library_id}/searches", response_model=SavedSearchOut, status_code=201)
def create_saved_search(
    library_id: int,
    req: SavedSearchIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Save the current query + filters as a named search (per user)."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    search = SavedSearch(
        user_id=user.id, library_id=library.id, **req.model_dump()
    )
    db.add(search)
    db.commit()
    db.refresh(search)
    return search


@router.delete("/{library_id}/searches/{search_id}", status_code=204)
def delete_saved_search(
    library_id: int,
    search_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    get_library_with_role(db, user, library_id, Role.viewer)
    search = db.get(SavedSearch, search_id)
    if search is not None and search.user_id == user.id and search.library_id == library_id:
        db.delete(search)
        db.commit()


@router.get("/{library_id}/sync", response_model=SyncOut | None)
def get_sync(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return db.scalar(select(LibrarySync).where(LibrarySync.library_id == library.id))


@router.put("/{library_id}/sync", response_model=SyncOut)
def put_sync(
    library_id: int,
    req: SyncIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Keep this library in sync with a Zotero data directory: the server
    re-imports on the interval, and imports are idempotent so only new
    items land. The directory must be readable by the server, and only
    admins may name one."""
    library = get_library_with_role(db, user, library_id, Role.owner)
    _require_server_path_admin(user, "Upload a zip of your Zotero folder instead.")
    zotero_dir = Path(req.zotero_dir).expanduser()
    if not (zotero_dir / "zotero.sqlite").is_file():
        raise HTTPException(
            422,
            f"No zotero.sqlite in {zotero_dir} — point at the Zotero data "
            "folder on the server (mount it into the container if needed).",
        )
    sync_row = db.scalar(select(LibrarySync).where(LibrarySync.library_id == library.id))
    if sync_row is None:
        sync_row = LibrarySync(library_id=library.id, created_by=user.id)
        db.add(sync_row)
    sync_row.zotero_dir = str(zotero_dir.resolve())
    sync_row.interval_minutes = req.interval_minutes
    db.commit()
    db.refresh(sync_row)
    return sync_row


@router.delete("/{library_id}/sync", status_code=204)
def delete_sync(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.owner)
    sync_row = db.scalar(select(LibrarySync).where(LibrarySync.library_id == library.id))
    if sync_row is not None:
        db.delete(sync_row)
        db.commit()


@router.post("/{library_id}/sync/run", response_model=JobOut, status_code=202)
def run_sync_now(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.editor)
    sync_row = db.scalar(select(LibrarySync).where(LibrarySync.library_id == library.id))
    if sync_row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No sync configured")
    sync_id, library_id = sync_row.id, library.id

    def work(job_db: Session) -> dict:
        job_sync = job_db.get(LibrarySync, sync_id)
        job_library = job_db.get(Library, library_id)
        return sync_module.run_sync(job_db, job_sync, job_library)

    return request.app.state.jobs.start("zotero-sync", library.id, work)


@router.get("/{library_id}/watch", response_model=WatchOut | None)
def get_watch(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return db.scalar(select(LibraryWatch).where(LibraryWatch.library_id == library.id))


@router.put("/{library_id}/watch", response_model=WatchOut)
def put_watch(
    library_id: int,
    req: WatchIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Follow this library's folder: the server rescans it on an interval
    so PDFs dropped in appear without pressing Scan. Idempotent, like a
    manual scan — nothing duplicates."""
    library = get_library_with_role(db, user, library_id, Role.owner)
    watch = db.scalar(select(LibraryWatch).where(LibraryWatch.library_id == library.id))
    if watch is None:
        watch = LibraryWatch(library_id=library.id, created_by=user.id)
        db.add(watch)
    watch.enabled = req.enabled
    watch.interval_minutes = req.interval_minutes
    db.commit()
    db.refresh(watch)
    return watch


@router.delete("/{library_id}/watch", status_code=204)
def delete_watch(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.owner)
    watch = db.scalar(select(LibraryWatch).where(LibraryWatch.library_id == library.id))
    if watch is not None:
        db.delete(watch)
        db.commit()


@router.post("/{library_id}/watch/run", response_model=JobOut, status_code=202)
def run_watch_now(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Scan now, outside the watch's own interval; also updates the
    watch's last-run info like a scheduled run would."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    watch = db.scalar(select(LibraryWatch).where(LibraryWatch.library_id == library.id))
    if watch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No watch configured")
    watch_id, library_id = watch.id, library.id

    def work(job_db: Session) -> dict:
        job_watch = job_db.get(LibraryWatch, watch_id)
        job_library = job_db.get(Library, library_id)
        return watch_module.run_watch(job_db, job_watch, job_library, settings)

    return request.app.state.jobs.start("watch-scan", library.id, work)


@router.post("/{library_id}/ocr", response_model=JobOut, status_code=202)
def ocr_library(
    library_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """OCR every paper in the library that has a PDF but no searchable
    text yet, as a background job; poll GET /api/jobs/{id}."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    available, reason = ocr.readiness(db)
    if not available:
        raise HTTPException(422, reason)
    library_id = library.id
    data_dir = settings.data_dir

    def work(job_db: Session) -> dict:
        return ocr.run_library_ocr(job_db, library_id, data_dir)

    return request.app.state.jobs.start("ocr-library", library_id, work)


@router.get("/{library_id}/duplicates", response_model=list[list[PaperOut]])
def list_duplicates(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Groups of probable duplicates (shared DOI, arXiv id, or title) —
    the classic case is a preprint and its published version."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return find_duplicates(db, library.id)


@router.post("/{library_id}/duplicates/merge", response_model=PaperOut)
def merge_duplicates(
    library_id: int,
    req: MergeRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Merge entries into one: notes, highlights, reading states, tags,
    collections, projects, and attachments all move to the kept paper; a
    distinct PDF on a merged entry is kept as an attachment."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    if req.keep_id in req.merge_ids:
        raise HTTPException(422, "The kept paper cannot also be merged away.")
    keep = db.get(Paper, req.keep_id)
    merge = [db.get(Paper, pid) for pid in set(req.merge_ids)]
    papers = [keep, *merge]
    if any(p is None or p.library_id != library.id for p in papers):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not in this library")
    others = ", ".join(journal.paper_title(p) for p in merge)
    journal.record(db, user, library.id, "merge",
                   f"Merged {others} into {journal.paper_title(keep)}", {}, [],
                   undoable=False)
    return merge_papers(db, keep, merge, settings.data_dir)


collections_router = APIRouter(prefix="/api/collections", tags=["libraries"])


def _get_collection(
    db: Session, user: User, collection_id: int, minimum: Role
) -> Collection:
    collection = db.get(Collection, collection_id)
    if collection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not found")
    get_library_with_role(db, user, collection.library_id, minimum)
    return collection


@collections_router.patch("/{collection_id}", response_model=CollectionOut)
def rename_collection(
    collection_id: int,
    req: CollectionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    collection = _get_collection(db, user, collection_id, Role.editor)
    collection.name = req.name.strip()
    db.commit()
    return CollectionOut(
        id=collection.id, name=collection.name, parent_id=collection.parent_id
    )


@collections_router.delete("/{collection_id}", status_code=204)
def delete_collection(
    collection_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a collection; its papers stay in the library, and child
    collections move up to the deleted one's parent."""
    collection = _get_collection(db, user, collection_id, Role.editor)
    # Public links die with their target: SQLite reuses row ids, so a share
    # left behind would start serving whichever collection inherits the id.
    for share in db.scalars(
        select(Share).where(
            Share.scope == ShareScope.collection, Share.target_id == collection.id
        )
    ):
        db.delete(share)
    for child in db.scalars(
        select(Collection).where(Collection.parent_id == collection.id)
    ):
        child.parent_id = collection.parent_id
    for link in db.scalars(
        select(CollectionPaper).where(CollectionPaper.collection_id == collection.id)
    ):
        db.delete(link)
    db.delete(collection)
    db.commit()


@collections_router.put("/{collection_id}/papers/{paper_id}", status_code=204)
def add_paper_to_collection(
    collection_id: int,
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    collection = _get_collection(db, user, collection_id, Role.editor)
    paper = db.get(Paper, paper_id)
    if paper is None or paper.library_id != collection.library_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not in this library")
    exists = db.scalar(
        select(CollectionPaper).where(
            CollectionPaper.collection_id == collection.id,
            CollectionPaper.paper_id == paper.id,
        )
    )
    if exists is None:
        before = journal.snapshot(db, [paper], [f"collection:{collection.id}"])
        db.add(CollectionPaper(collection_id=collection.id, paper_id=paper.id))
        journal.record(db, user, paper.library_id, "collection",
                       f"Added {journal.paper_title(paper)} to “{collection.name}”",
                       before, [paper])
        db.commit()


@collections_router.delete("/{collection_id}/papers/{paper_id}", status_code=204)
def remove_paper_from_collection(
    collection_id: int,
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    collection = _get_collection(db, user, collection_id, Role.editor)
    link = db.scalar(
        select(CollectionPaper).where(
            CollectionPaper.collection_id == collection.id,
            CollectionPaper.paper_id == paper_id,
        )
    )
    if link is not None:
        paper = db.get(Paper, paper_id)
        before = journal.snapshot(db, [paper], [f"collection:{collection.id}"])
        db.delete(link)
        journal.record(db, user, paper.library_id, "collection",
                       f"Removed {journal.paper_title(paper)} from “{collection.name}”",
                       before, [paper])
        db.commit()


@collections_router.get("/{collection_id}/export.bib", response_class=PlainTextResponse)
def export_collection_bibtex(
    collection_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """BibTeX for one collection. Citekeys match the library-wide export —
    narrowing the scope never shifts a key, so \\cite stays resolvable."""
    collection = _get_collection(db, user, collection_id, Role.viewer)
    paper_ids = db.scalars(
        select(CollectionPaper.paper_id).where(
            CollectionPaper.collection_id == collection.id
        )
    ).all()
    return PlainTextResponse(
        scoped_bibtex(db, paper_ids), media_type="application/x-bibtex"
    )


@router.get("/{library_id}/export.bib", response_class=PlainTextResponse)
def export_bibtex(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return _export(db, user, library_id, library_to_bibtex, "application/x-bibtex")


@router.get("/{library_id}/export.csl.json", response_class=PlainTextResponse)
def export_csl_json(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """CSL-JSON — for pandoc/citeproc and anything that formats citations."""
    return _export(db, user, library_id, library_to_csl_json, "application/json")


@router.get("/{library_id}/export.ris", response_class=PlainTextResponse)
def export_ris(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """RIS — the import format EndNote and most reference managers accept."""
    return _export(
        db, user, library_id, library_to_ris, "application/x-research-info-systems"
    )
