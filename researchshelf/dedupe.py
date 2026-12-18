"""Duplicate detection and merging — the preprint-vs-published case.

Papers group as duplicates when they share a DOI, an arXiv id, or a
normalized title. Merging keeps one entry and re-points everything else at
it: notes, highlights, reading states, tags, collections, projects,
attachments, references. A distinct PDF on a merged entry survives as an
attachment on the keeper (the file itself never moves), so no version of
the paper is lost.
"""

import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import (
    alerts,
    anchors,
    fts,
    notebook,
    readerview,
    review,
    semantic,
    study,
    synthesis,
)
from .claims import repoint_paper_evidence
from .models import (
    Annotation,
    CollectionPaper,
    Note,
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
    ReadingStatus,
)

_STATUS_ORDER = {ReadingStatus.unread: 0, ReadingStatus.reading: 1, ReadingStatus.read: 2}


def normalized_title(title: str) -> str:
    """The one title normalizer for work identity — duplicate grouping here
    and reference matching in `citations` both key off it."""
    return re.sub(r"[^a-z0-9]", "", title.lower())


def find_duplicates(db: Session, library_id: int) -> list[list[Paper]]:
    """Groups of probable duplicates within a library, oldest entry first."""
    papers = db.scalars(
        select(Paper).where(Paper.library_id == library_id).order_by(Paper.id)
    ).all()
    parent: dict[int, int] = {p.id: p.id for p in papers}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        parent[find(b)] = find(a)

    seen: dict[str, int] = {}
    for paper in papers:
        keys = []
        if paper.doi:
            keys.append(f"doi:{paper.doi.lower()}")
        if paper.arxiv_id:
            keys.append(f"arxiv:{paper.arxiv_id}")
        title = normalized_title(paper.title)
        if len(title) >= 20:
            keys.append(f"title:{title}")
        for key in keys:
            if key in seen:
                union(seen[key], paper.id)
            else:
                seen[key] = paper.id

    groups: dict[int, list[Paper]] = {}
    for paper in papers:
        groups.setdefault(find(paper.id), []).append(paper)
    return [group for group in groups.values() if len(group) > 1]


def _move_or_drop(db: Session, model, key_attr: str, keep_id: int, merged_id: int) -> None:
    """Re-point a set-like link table at the keeper, dropping rows whose key
    the keeper already holds. `key_attr` is what makes a link unique next to
    its paper — a tag, a collection, a project, a file hash."""
    keep_keys = set(
        db.scalars(select(getattr(model, key_attr)).where(model.paper_id == keep_id))
    )
    for link in db.scalars(select(model).where(model.paper_id == merged_id)):
        if getattr(link, key_attr) in keep_keys:
            db.delete(link)
        else:
            link.paper_id = keep_id


def merge_papers(
    db: Session, keep: Paper, merge: list[Paper], data_dir: Path
) -> Paper:
    for paper in merge:
        _merge_one(db, keep, paper, data_dir)
    db.commit()
    db.refresh(keep)
    return keep


def _merge_one(db: Session, keep: Paper, merged: Paper, data_dir: Path) -> None:
    # journal imports ingest, whose imports lead back to this module.
    from . import journal

    # Fill metadata gaps on the keeper.
    for field in ("year", "venue", "doi", "arxiv_id", "abstract"):
        if not getattr(keep, field) and getattr(merged, field):
            setattr(keep, field, getattr(merged, field))
    if not keep.authors and merged.authors:
        keep.authors = merged.authors

    # A distinct PDF becomes an attachment on the keeper — the file stays
    # where it is in the library folder.
    if merged.file_path and merged.file_sha256 != keep.file_sha256:
        exists = db.scalar(
            select(PaperFile).where(
                PaperFile.paper_id == keep.id,
                PaperFile.file_sha256 == merged.file_sha256,
            )
        )
        if exists is None:
            db.add(
                PaperFile(
                    paper_id=keep.id,
                    filename=Path(merged.file_path).name,
                    file_path=merged.file_path,
                    file_sha256=merged.file_sha256,
                    file_size=merged.file_size,
                )
            )

    # Per-user uniques: notes concatenate, reading states keep the furthest.
    keep_notes = {n.user_id: n for n in db.scalars(select(Note).where(Note.paper_id == keep.id))}
    for note in db.scalars(select(Note).where(Note.paper_id == merged.id)):
        mine = keep_notes.get(note.user_id)
        if mine is None:
            note.paper_id = keep.id
        else:
            if note.content_md.strip():
                mine.content_md = f"{mine.content_md}\n\n{note.content_md}".strip()
            db.delete(note)
    keep_states = {
        s.user_id: s
        for s in db.scalars(select(ReadingState).where(ReadingState.paper_id == keep.id))
    }
    for state in db.scalars(select(ReadingState).where(ReadingState.paper_id == merged.id)):
        mine = keep_states.get(state.user_id)
        if mine is None:
            state.paper_id = keep.id
        else:
            if _STATUS_ORDER[state.status] > _STATUS_ORDER[mine.status]:
                mine.status = state.status
            mine.page = max(mine.page, state.page)
            db.delete(state)

    for annotation in db.scalars(select(Annotation).where(Annotation.paper_id == merged.id)):
        annotation.paper_id = keep.id
    for suggestion in db.scalars(
        select(ProjectSuggestion).where(ProjectSuggestion.paper_id == merged.id)
    ):
        suggestion.paper_id = keep.id

    # Set-like links: move unless the keeper already has them.
    _move_or_drop(db, PaperTag, "tag_id", keep.id, merged.id)
    _move_or_drop(db, CollectionPaper, "collection_id", keep.id, merged.id)
    _move_or_drop(db, ProjectPaper, "project_id", keep.id, merged.id)
    _move_or_drop(db, PaperFile, "file_sha256", keep.id, merged.id)
    repoint_paper_evidence(db, keep.id, merged.id)
    notebook.repoint_paper(db, keep.id, merged.id)
    review.repoint_paper(db, keep.id, merged.id)

    # References: keep the keeper's list if it has one.
    keep_has_refs = (
        db.scalar(select(PaperReference.id).where(PaperReference.paper_id == keep.id))
        is not None
    )
    for ref in db.scalars(select(PaperReference).where(PaperReference.paper_id == merged.id)):
        if keep_has_refs:
            db.delete(ref)
        else:
            ref.paper_id = keep.id

    audio = db.scalar(select(PaperAudio).where(PaperAudio.paper_id == merged.id))
    if audio is not None:
        audio_file = data_dir / audio.file_path
        audio_file.unlink(missing_ok=True)
        audio_file.with_suffix(".txt").unlink(missing_ok=True)
        db.delete(audio)

    # Per-paper facts about the merged entry are not transferable — they
    # describe a row that is about to disappear. Left behind they outlive it,
    # and SQLite reuses row ids, so the next paper created anywhere on the
    # server can inherit a "retracted" badge or a cited-by count.
    ocr = db.scalar(select(PaperOcr).where(PaperOcr.paper_id == merged.id))
    if ocr is not None:
        (data_dir / ocr.file_path).unlink(missing_ok=True)
        db.delete(ocr)
    merged_detail = db.scalar(select(PaperDetail).where(PaperDetail.paper_id == merged.id))
    if merged_detail is not None:
        if db.scalar(select(PaperDetail.id).where(PaperDetail.paper_id == keep.id)) is None:
            merged_detail.paper_id = keep.id
        else:
            db.delete(merged_detail)
    for model in (
        PaperRetraction, PaperPublishedUpdate, PaperCitationMetric, PaperBibliography
    ):
        for row in db.scalars(select(model).where(model.paper_id == merged.id)):
            db.delete(row)

    semantic.remove_paper(db, merged.id)
    anchors.remove_paper(db, merged.id)
    journal.forget_paper(db, merged.library_id, merged.id)
    alerts.remove_paper(db, merged.id, into=keep.id)
    study.remove_paper(db, merged.id)
    synthesis.remove_paper(db, merged.id, into=keep.id)
    readerview.remove_paper(data_dir, merged.id)
    fts.remove(db, merged.id)
    db.flush()
    db.delete(merged)
