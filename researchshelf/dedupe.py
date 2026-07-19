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

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .models import (
    Annotation,
    CollectionPaper,
    Note,
    Paper,
    PaperAudio,
    PaperFile,
    PaperReference,
    PaperTag,
    ProjectPaper,
    ProjectSuggestion,
    ReadingState,
    ReadingStatus,
)

_STATUS_ORDER = {ReadingStatus.unread: 0, ReadingStatus.reading: 1, ReadingStatus.read: 2}


def _normalized_title(title: str) -> str:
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
        title = _normalized_title(paper.title)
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


def merge_papers(
    db: Session, keep: Paper, merge: list[Paper], data_dir: Path
) -> Paper:
    for paper in merge:
        _merge_one(db, keep, paper, data_dir)
    db.commit()
    db.refresh(keep)
    return keep


def _merge_one(db: Session, keep: Paper, merged: Paper, data_dir: Path) -> None:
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
    keep_tags = set(db.scalars(select(PaperTag.tag_id).where(PaperTag.paper_id == keep.id)))
    for link in db.scalars(select(PaperTag).where(PaperTag.paper_id == merged.id)):
        if link.tag_id in keep_tags:
            db.delete(link)
        else:
            link.paper_id = keep.id
    keep_cols = set(
        db.scalars(
            select(CollectionPaper.collection_id).where(CollectionPaper.paper_id == keep.id)
        )
    )
    for link in db.scalars(
        select(CollectionPaper).where(CollectionPaper.paper_id == merged.id)
    ):
        if link.collection_id in keep_cols:
            db.delete(link)
        else:
            link.paper_id = keep.id
    keep_projects = set(
        db.scalars(select(ProjectPaper.project_id).where(ProjectPaper.paper_id == keep.id))
    )
    for link in db.scalars(select(ProjectPaper).where(ProjectPaper.paper_id == merged.id)):
        if link.project_id in keep_projects:
            db.delete(link)
        else:
            link.paper_id = keep.id
    keep_files = set(
        db.scalars(select(PaperFile.file_sha256).where(PaperFile.paper_id == keep.id))
    )
    for attachment in db.scalars(select(PaperFile).where(PaperFile.paper_id == merged.id)):
        if attachment.file_sha256 in keep_files:
            db.delete(attachment)
        else:
            attachment.paper_id = keep.id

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

    db.execute(text("DELETE FROM paper_fts WHERE paper_id = :p"), {"p": merged.id})
    db.flush()
    db.delete(merged)
