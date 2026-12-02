"""CSL-JSON and RIS export — the interchange formats the wider
citation-tool world (Zotero, pandoc, citeproc, EndNote) speaks."""

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import itemtypes
from .bibtex import _citekey
from .models import Annotation, AnnotationArea, AnnotationComment, Library, Note, Paper, User


def _split_name(name: str) -> dict:
    parts = name.split()
    if len(parts) >= 2:
        return {"family": parts[-1], "given": " ".join(parts[:-1])}
    return {"family": name} if name else {}


def paper_to_csl(paper: Paper, used_keys: set[str], detail=None) -> dict:
    item_type, extra = itemtypes.type_and_fields(detail)
    typed = itemtypes.csl_fields(item_type, extra, paper.venue)
    item = {
        "id": _citekey(paper, used_keys),
        "type": typed.pop("type"),
        "title": paper.title,
    }
    authors = [_split_name(a) for a in paper.authors if a]
    if authors:
        item["author"] = authors
    if paper.year:
        item["issued"] = {"date-parts": [[paper.year]]}
    item.update(typed)
    if paper.doi:
        item["DOI"] = paper.doi
    if paper.arxiv_id:
        item.setdefault("URL", f"https://arxiv.org/abs/{paper.arxiv_id}")
    if paper.abstract:
        item["abstract"] = paper.abstract
    return item


def library_to_csl_json(papers: list[Paper]) -> str:
    used_keys: set[str] = set()
    details = itemtypes.details_by_paper(papers)
    return json.dumps(
        [paper_to_csl(p, used_keys, details.get(p.id)) for p in papers],
        indent=2, ensure_ascii=False,
    )


def paper_to_ris(paper: Paper, detail=None) -> str:
    item_type, extra = itemtypes.type_and_fields(detail)
    ris_type, typed = itemtypes.ris_lines(item_type, extra, paper.venue)
    lines = [f"TY  - {ris_type}", f"TI  - {paper.title}"]
    lines += [f"AU  - {a}" for a in paper.authors if a]
    if paper.year:
        lines.append(f"PY  - {paper.year}")
    lines += typed
    if paper.doi:
        lines.append(f"DO  - {paper.doi}")
    if paper.arxiv_id and not extra.get("url"):
        lines.append(f"UR  - https://arxiv.org/abs/{paper.arxiv_id}")
    if paper.abstract:
        lines.append(f"AB  - {paper.abstract}")
    lines.append("ER  - ")
    return "\n".join(lines)


def library_to_ris(papers: list[Paper]) -> str:
    details = itemtypes.details_by_paper(papers)
    return "\n\n".join(paper_to_ris(p, details.get(p.id)) for p in papers) + "\n"


def notes_markdown(db: Session, user: User, library: Library) -> str:
    """The user's notes and highlights (with their comment threads) across
    one library, as a single literature-review Markdown document."""
    notes = dict(
        db.execute(
            select(Note.paper_id, Note.content_md).where(
                Note.user_id == user.id, Note.content_md != ""
            )
        ).all()
    )
    highlights: dict[int, list[Annotation]] = {}
    for annotation in db.scalars(
        select(Annotation)
        .join(Paper, Annotation.paper_id == Paper.id)
        .where(Paper.library_id == library.id, Annotation.user_id == user.id)
        .order_by(Annotation.page, Annotation.id)
    ):
        highlights.setdefault(annotation.paper_id, []).append(annotation)

    marked = [a.id for marks in highlights.values() for a in marks]
    areas = set(db.scalars(
        select(AnnotationArea.annotation_id).where(AnnotationArea.annotation_id.in_(marked))
    )) if marked else set()

    papers = db.scalars(
        select(Paper)
        .where(Paper.library_id == library.id)
        .order_by(Paper.year.desc().nulls_last(), Paper.title)
    ).all()
    sections = [f"# Notes — {library.name}\n"]
    for paper in papers:
        note_md = notes.get(paper.id, "").strip()
        marks = highlights.get(paper.id, [])
        if not note_md and not marks:
            continue
        authors = ", ".join(paper.authors)
        heading = f"## {paper.title}" + (f" ({paper.year})" if paper.year else "")
        meta = " — ".join(part for part in (authors, paper.venue, paper.doi) if part)
        sections.append(f"{heading}\n\n{meta}\n")
        if note_md:
            sections.append(f"{note_md}\n")
        for mark in marks:
            if mark.quote.strip():
                sections.append(f"> {mark.quote.strip()} (p.{mark.page})\n")
            elif mark.id in areas:
                sections.append(f"> *Area highlight* (p.{mark.page})\n")
            for comment in db.scalars(
                select(AnnotationComment)
                .where(AnnotationComment.annotation_id == mark.id)
                .order_by(AnnotationComment.created_at)
            ):
                sections.append(f"- **{comment.user.name}:** {comment.content}\n")
    return "\n".join(sections)
