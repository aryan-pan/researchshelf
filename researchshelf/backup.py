"""Getting data out: a member's personal export, and server backups.

**Personal export** ("Download all my data") is a zip of everything a
member put into the server, in open formats: per library the BibTeX and
CSL-JSON, their notes and highlights as Markdown and JSON, optionally the
PDFs; per project its brief; per manuscript its source and project files.

**Server backups** are a consistent SQLite snapshot (the online backup
API, safe while the server runs) plus manuscript project files, and
optionally the managed library folders, zipped into the backup folder.
The scheduler takes one every ``backup_interval_hours`` and keeps the
newest ``backup_keep``.
"""

import json
import logging
import re
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import notebook
from .bibtex import library_to_bibtex
from .exports import library_to_csl_json, notes_markdown
from .latex import MANUSCRIPTS_DIR, files_dir
from .models import (
    Annotation,
    AnnotationComment,
    Library,
    LibraryMember,
    Manuscript,
    ManuscriptFormat,
    NotebookEntry,
    Paper,
    Project,
    ProjectMember,
    User,
    UserPref,
)
from .server_settings import get_bool, get_int, get_str, reader

logger = logging.getLogger(__name__)

EXPORTS_DIR = "exports"
EXPORT_TTL = timedelta(days=7)
BACKUP_PREFIX = "researchshelf-backup-"
_BACKUP_NAME = re.compile(r"^researchshelf-backup-\d{8}-\d{6}\.zip$")


def _slug(text: str, fallback: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()[:60]
    return slug or fallback


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")


# ---------------------------------------------------------------- personal export


def export_path(data_dir: Path, user_id: int) -> Path:
    return data_dir / EXPORTS_DIR / f"user-{user_id}.zip"


def _user_libraries(db: Session, user: User) -> list[Library]:
    return list(db.scalars(
        select(Library)
        .join(LibraryMember, LibraryMember.library_id == Library.id)
        .where(LibraryMember.user_id == user.id)
        .order_by(Library.id)
    ))


def _user_projects(db: Session, user: User) -> list[Project]:
    member_of = select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
    return list(db.scalars(
        select(Project)
        .where(or_(Project.created_by == user.id, Project.id.in_(member_of)))
        .order_by(Project.id)
    ))


def _highlights_json(db: Session, user: User, library: Library) -> list[dict]:
    """The user's own highlights in the library, each with its whole thread
    (a reply only makes sense next to what it answers)."""
    out = []
    for annotation, paper in db.execute(
        select(Annotation, Paper)
        .join(Paper, Annotation.paper_id == Paper.id)
        .where(Paper.library_id == library.id, Annotation.user_id == user.id)
        .order_by(Paper.id, Annotation.page, Annotation.id)
    ):
        out.append({
            "paper": {"title": paper.title, "doi": paper.doi, "arxiv_id": paper.arxiv_id},
            "page": annotation.page,
            "quote": annotation.quote,
            "color": annotation.color,
            "rects": annotation.rects,
            "created_at": annotation.created_at.isoformat(),
            "comments": [
                {"author": c.user.name, "content": c.content,
                 "created_at": c.created_at.isoformat()}
                for c in db.scalars(
                    select(AnnotationComment)
                    .where(AnnotationComment.annotation_id == annotation.id)
                    .order_by(AnnotationComment.created_at, AnnotationComment.id)
                )
            ],
        })
    return out


EXPORT_README = """# Your ResearchShelf data

Exported {when} for {name} <{email}>.

- `account.json` — your profile and preferences.
- `libraries/<name>/references.bib` and `references.csl.json` — every entry
  in each library you belong to, with the citekeys ResearchShelf uses
  (import into Zotero, JabRef, EndNote, or use with pandoc).
- `libraries/<name>/notes.md` — your notes and highlights as one document.
- `libraries/<name>/highlights.json` — your highlights with their threads.
- `libraries/<name>/pdfs/` — the PDFs, if you asked for them.
- `projects/<name>/brief.md` — each project's brief, papers and claims.
- `manuscripts/<name>/` — each manuscript you own: its source and files.
- `notebook.md` — every notebook entry you wrote, newest first.
- `vault/` — if you asked for it: the same notes as a vault for Obsidian or
  Logseq, one linked note per paper (see `vault/README.md`).
"""


def export_user_data(db: Session, user: User, data_dir: Path, include_pdfs: bool,
                     vault_base_url: str | None = None) -> dict:
    """Write the member's export zip (replacing any earlier one) and report
    what went in."""
    dest = export_path(data_dir, user.id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".zip.part")
    counts = {"libraries": 0, "papers": 0, "pdfs": 0, "projects": 0, "manuscripts": 0}
    prefs = db.get(UserPref, user.id)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.md", EXPORT_README.format(
            when=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            name=user.name, email=user.email,
        ))
        zf.writestr("account.json", json.dumps({
            "name": user.name, "email": user.email,
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "prefs": json.loads(prefs.prefs_json) if prefs else {},
        }, indent=2))
        used: set[str] = set()
        for library in _user_libraries(db, user):
            folder = _slug(library.name, f"library-{library.id}")
            if folder in used:
                folder = f"{folder}-{library.id}"
            used.add(folder)
            base = f"libraries/{folder}"
            papers = list(db.scalars(
                select(Paper).where(Paper.library_id == library.id).order_by(Paper.id)
            ))
            zf.writestr(f"{base}/references.bib", library_to_bibtex(papers))
            zf.writestr(f"{base}/references.csl.json", library_to_csl_json(papers))
            zf.writestr(f"{base}/notes.md", notes_markdown(db, user, library))
            zf.writestr(
                f"{base}/highlights.json",
                json.dumps(_highlights_json(db, user, library), indent=2),
            )
            counts["libraries"] += 1
            counts["papers"] += len(papers)
            if include_pdfs:
                root = Path(library.folder_path)
                names: set[str] = set()
                for paper in papers:
                    if not paper.file_path:
                        continue
                    source = root / paper.file_path
                    if not source.is_file():
                        continue
                    name = source.name
                    if name in names:
                        name = f"{paper.id}-{name}"
                    names.add(name)
                    zf.write(source, f"{base}/pdfs/{name}")
                    counts["pdfs"] += 1
        from .routers.projects import brief_markdown

        for project in _user_projects(db, user):
            folder = f"projects/{_slug(project.name, 'project')}-{project.id}"
            zf.writestr(f"{folder}/brief.md", brief_markdown(db, user, project))
            counts["projects"] += 1
        for manuscript in db.scalars(
            select(Manuscript).where(Manuscript.owner_id == user.id).order_by(Manuscript.id)
        ):
            mode = db.scalar(
                select(ManuscriptFormat.mode).where(
                    ManuscriptFormat.manuscript_id == manuscript.id
                )
            )
            ext = "md" if mode == "rich" else "tex"
            folder = f"manuscripts/{_slug(manuscript.name, 'manuscript')}-{manuscript.id}"
            zf.writestr(f"{folder}/main.{ext}", manuscript.content)
            extra = files_dir(data_dir, manuscript.id)
            if extra.is_dir():
                for path in sorted(extra.rglob("*")):
                    if path.is_file():
                        zf.write(path, f"{folder}/files/{path.relative_to(extra).as_posix()}")
            counts["manuscripts"] += 1
        entries = db.scalars(
            select(NotebookEntry)
            .where(NotebookEntry.user_id == user.id)
            .order_by(NotebookEntry.entry_date.desc(), NotebookEntry.id.desc())
        ).all()
        if entries:
            zf.writestr("notebook.md", notebook.entries_markdown(db, user, list(entries)))
        counts["notebook_entries"] = len(entries)
        if vault_base_url is not None:
            from .vault import write_vault

            counts["vault_notes"] = write_vault(zf, db, user, vault_base_url)
    tmp.replace(dest)
    return {**counts, "bytes": dest.stat().st_size}


def prune_exports(data_dir: Path) -> None:
    folder = data_dir / EXPORTS_DIR
    if not folder.is_dir():
        return
    cutoff = (datetime.now(timezone.utc) - EXPORT_TTL).timestamp()
    for path in folder.glob("user-*.zip*"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            continue


# ---------------------------------------------------------------- server backups


def backup_dir(db: Session, data_dir: Path) -> Path:
    configured = get_str(db, "backup_dir").strip()
    return Path(configured).expanduser() if configured else data_dir / "backups"


def list_backups(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        (p for p in folder.iterdir() if _BACKUP_NAME.match(p.name) and p.is_file()),
        key=lambda p: p.name,
        reverse=True,
    )


def backup_file(folder: Path, name: str) -> Path | None:
    if not _BACKUP_NAME.match(name):
        return None
    path = folder / name
    return path if path.is_file() else None


def _snapshot_database(db_file: Path, dest: Path) -> None:
    source = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def create_backup(db: Session, data_dir: Path, include_files: bool | None = None) -> dict:
    """Write one backup zip and prune old ones. Returns its name and size."""
    if include_files is None:
        include_files = get_bool(db, "backup_include_files")
    folder = backup_dir(db, data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{BACKUP_PREFIX}{_stamp()}.zip"
    dest = folder / name
    tmp = folder / f".{name}.part"
    files = 0
    with tempfile.TemporaryDirectory() as scratch:
        snapshot = Path(scratch) / "researchshelf.db"
        _snapshot_database(data_dir / "researchshelf.db", snapshot)
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.write(snapshot, "researchshelf.db")
            zf.writestr("RESTORE.md", RESTORE_NOTES)
            roots = [MANUSCRIPTS_DIR] + (["libraries"] if include_files else [])
            for root_name in roots:
                root = data_dir / root_name
                if not root.is_dir():
                    continue
                for path in sorted(root.rglob("*")):
                    if path.is_file():
                        zf.write(path, path.relative_to(data_dir).as_posix())
                        files += 1
    tmp.replace(dest)
    keep = get_int(db, "backup_keep")
    for old in list_backups(folder)[keep:]:
        old.unlink(missing_ok=True)
    return {"name": name, "bytes": dest.stat().st_size, "files": files,
            "include_files": include_files}


RESTORE_NOTES = """# Restoring this backup

1. Stop ResearchShelf.
2. Move the current data directory aside (keep it until the restore works).
3. Unzip this file into an empty data directory: `researchshelf.db` goes at
   its root, `manuscripts/` (and `libraries/`, if included) beside it.
4. Libraries kept in folders outside the data directory are not in this
   backup; their PDFs stay where they are and are found again by path.
5. Start ResearchShelf with RESEARCHSHELF_DATA_DIR pointing at the restored
   directory. Narrations and OCR text are regenerated on demand.
"""


def run_due_backup(sessionmaker, data_dir: Path) -> bool:
    db = sessionmaker()
    try:
        hours = get_int(db, "backup_interval_hours")
        if hours <= 0:
            return False
        latest = list_backups(backup_dir(db, data_dir))
        if latest:
            stamp = latest[0].name.removeprefix(BACKUP_PREFIX).removesuffix(".zip")
            taken = datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - taken < timedelta(hours=hours):
                return False
        create_backup(db, data_dir)
        return True
    except Exception:
        logger.exception("scheduled backup failed")
        return False
    finally:
        db.close()


def start_scheduler(sessionmaker, data_dir: Path) -> threading.Thread:
    """Checks hourly; the first check waits a minute after startup."""
    interval = reader(sessionmaker, "backup_interval_hours")

    def loop() -> None:
        event.wait(60)
        while True:
            try:
                if interval() > 0:
                    run_due_backup(sessionmaker, data_dir)
                prune_exports(data_dir)
            except Exception:
                logger.exception("backup scheduler tick failed")
            event.wait(3600)

    event = threading.Event()
    thread = threading.Thread(target=loop, daemon=True, name="backups")
    thread.start()
    return thread

