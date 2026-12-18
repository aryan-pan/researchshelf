"""Deleting papers from a library.

A paper is referenced from many tables, and SQLite reuses row ids, so a row
left pointing at a deleted paper re-attaches to whatever paper is created
next. Everything that describes the paper goes with it; links that only
point at it (inbox suggestions) are cleared.

Files: in a managed library (a folder the server created under the data
directory) the PDF and its attachments are deleted. In a folder the user
chose, their files are left exactly where they are, and the hashes are
recorded so scans and syncs don't re-import them.
"""

import shutil
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import alerts, anchors, fts, readerview, semantic, study
from .claims import delete_annotation_evidence, delete_paper_evidence
from .models import (
    AlertItem,
    Annotation,
    AnnotationComment,
    Collection,
    CollectionPaper,
    Library,
    LibrarySync,
    LibraryWatch,
    ListeningPosition,
    MatrixCell,
    MetaStudy,
    Note,
    NotebookPaper,
    Notification,
    Operation,
    Paper,
    PaperAudio,
    PaperBibliography,
    PaperCitationMetric,
    PaperDetail,
    PaperFile,
    PaperOcr,
    PaperPublishedUpdate,
    PaperReference,
    PaperRetraction,
    PaperTag,
    ProjectPaper,
    ProjectSuggestion,
    ReadingState,
    RemovedFile,
    ReviewDuplicateCandidate,
    RobAssessment,
    RobConsensus,
    SavedSearch,
    ScreeningDecision,
    ScreeningResolution,
    Share,
    ShareScope,
    Tag,
)
from .routers.annotations import remove_area

_DESCRIBES_PAPER = (
    ListeningPosition,
    Note,
    ReadingState,
    PaperTag,
    CollectionPaper,
    ProjectPaper,
    PaperReference,
    PaperRetraction,
    PaperPublishedUpdate,
    PaperCitationMetric,
    PaperBibliography,
    PaperDetail,
    NotebookPaper,
    ScreeningDecision,
    ScreeningResolution,
    MatrixCell,
    MetaStudy,
    RobAssessment,
    RobConsensus,
)


def is_managed(library: Library, data_dir: Path) -> bool:
    try:
        return Path(library.folder_path).resolve().is_relative_to(
            (data_dir / "libraries").resolve()
        )
    except OSError:
        return False


def removed_hashes(db: Session, library_id: int) -> set[str]:
    return set(
        db.scalars(select(RemovedFile.file_sha256).where(RemovedFile.library_id == library_id))
    )


def forget_removal(db: Session, library_id: int, file_sha256: str) -> None:
    """Someone added this file on purpose, so scans may see it again."""
    for row in db.scalars(
        select(RemovedFile).where(
            RemovedFile.library_id == library_id, RemovedFile.file_sha256 == file_sha256
        )
    ):
        db.delete(row)


def _remember_removal(db: Session, library_id: int, file_sha256: str) -> None:
    if file_sha256.startswith("fileless:"):
        return
    exists = db.scalar(
        select(RemovedFile.id).where(
            RemovedFile.library_id == library_id, RemovedFile.file_sha256 == file_sha256
        )
    )
    if exists is None:
        db.add(RemovedFile(library_id=library_id, file_sha256=file_sha256))


def delete_paper(db: Session, paper: Paper, data_dir: Path) -> None:
    """Delete a paper and everything that hangs off it. The caller commits."""
    # journal imports ingest, which imports this module.
    from . import journal

    library = paper.library
    root = Path(library.folder_path).resolve()
    managed = is_managed(library, data_dir)

    for annotation in db.scalars(select(Annotation).where(Annotation.paper_id == paper.id)):
        for comment in db.scalars(
            select(AnnotationComment).where(AnnotationComment.annotation_id == annotation.id)
        ):
            db.delete(comment)
        delete_annotation_evidence(db, annotation.id)
        remove_area(db, annotation.id, data_dir)
        db.delete(annotation)
    delete_paper_evidence(db, paper.id)

    for model in _DESCRIBES_PAPER:
        for row in db.scalars(select(model).where(model.paper_id == paper.id)):
            db.delete(row)
    for suggestion in db.scalars(
        select(ProjectSuggestion).where(ProjectSuggestion.paper_id == paper.id)
    ):
        suggestion.paper_id = None
    for item in db.scalars(select(AlertItem).where(AlertItem.added_paper_id == paper.id)):
        item.added_paper_id = None
    for candidate in db.scalars(
        select(ReviewDuplicateCandidate).where(ReviewDuplicateCandidate.match_paper_id == paper.id)
    ):
        candidate.match_paper_id = None

    # Server-generated files live under the data directory.
    for model in (PaperAudio, PaperOcr):
        row = db.scalar(select(model).where(model.paper_id == paper.id))
        if row is not None:
            derived = data_dir / row.file_path
            derived.unlink(missing_ok=True)
            if model is PaperAudio:
                derived.with_suffix(".txt").unlink(missing_ok=True)
            db.delete(row)

    user_files = [(paper.file_path, paper.file_sha256)] if paper.file_path else []
    for attachment in db.scalars(select(PaperFile).where(PaperFile.paper_id == paper.id)):
        user_files.append((attachment.file_path, attachment.file_sha256))
        db.delete(attachment)
    for rel_path, file_sha256 in user_files:
        if managed:
            target = (root / rel_path).resolve()
            if target.is_relative_to(root):
                target.unlink(missing_ok=True)
        _remember_removal(db, library.id, file_sha256)
    if managed:
        attachments_dir = root / "attachments" / f"paper-{paper.id}"
        if attachments_dir.is_dir() and not any(attachments_dir.iterdir()):
            attachments_dir.rmdir()

    # Notification links name the paper by id; a reused id would point them
    # at someone else's paper.
    prefix = f"/papers/{paper.id}"
    for note in db.scalars(
        select(Notification).where(
            or_(
                Notification.link == prefix,
                Notification.link.startswith(f"{prefix}/"),
                Notification.link.startswith(f"{prefix}?"),
            )
        )
    ):
        db.delete(note)

    fts.remove(db, paper.id)
    semantic.remove_paper(db, paper.id)
    alerts.remove_paper(db, paper.id)
    study.remove_paper(db, paper.id)
    readerview.remove_paper(data_dir, paper.id)
    anchors.remove_paper(db, paper.id)
    journal.forget_paper(db, library.id, paper.id)
    db.flush()
    db.delete(paper)


_LIBRARY_ROWS = (
    LibrarySync,
    LibraryWatch,
    SavedSearch,
    RemovedFile,
    ReviewDuplicateCandidate,
    Operation,
    Tag,
)


def delete_library(db: Session, library: Library, data_dir: Path) -> None:
    """Delete a library with its papers and everything kept about it. A
    managed folder goes too; a folder the user chose is left as it is. The
    caller commits."""
    managed = is_managed(library, data_dir)
    for paper in list(db.scalars(select(Paper).where(Paper.library_id == library.id))):
        delete_paper(db, paper, data_dir)
    db.flush()
    collection_ids = list(
        db.scalars(select(Collection.id).where(Collection.library_id == library.id))
    )
    shared = [(ShareScope.library, [library.id]), (ShareScope.collection, collection_ids)]
    for scope, ids in shared:
        if not ids:
            continue
        for share in db.scalars(
            select(Share).where(Share.scope == scope, Share.target_id.in_(ids))
        ):
            db.delete(share)
    collections = list(db.scalars(select(Collection).where(Collection.library_id == library.id)))
    for collection in collections:
        collection.parent_id = None
    db.flush()
    for collection in collections:
        db.delete(collection)
    for model in _LIBRARY_ROWS:
        for row in db.scalars(select(model).where(model.library_id == library.id)):
            db.delete(row)
    prefix = f"/libraries/{library.id}"
    for note in db.scalars(
        select(Notification).where(
            or_(
                Notification.link == prefix,
                Notification.link.startswith(f"{prefix}/"),
                Notification.link.startswith(f"{prefix}?"),
            )
        )
    ):
        db.delete(note)
    folder = Path(library.folder_path)
    db.flush()
    db.delete(library)
    if managed:
        shutil.rmtree(folder, ignore_errors=True)
