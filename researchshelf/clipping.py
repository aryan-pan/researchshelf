"""Web clipping: a page sent by the browser button becomes a "Web page" item
with its readable text kept as a Markdown snapshot attachment (searchable),
and any selected passage as the clipper's note. Nothing is fetched by the
server: the browser sends what it shows."""

import json
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import fts, itemtypes
from .ingest import (
    ATTACHMENTS_DIR,
    create_fileless,
    set_paper_tags,
    sha256_bytes,
    unique_destination,
)
from .models import Library, Note, Paper, PaperDetail, PaperFile

MAX_TEXT = 400_000


def find_clip(db: Session, library_id: int, url: str) -> Paper | None:
    """A web page already saved in the library from the same address."""
    rows = db.execute(
        select(Paper, PaperDetail)
        .join(PaperDetail, PaperDetail.paper_id == Paper.id)
        .where(Paper.library_id == library_id, PaperDetail.item_type == "webpage")
    ).all()
    for paper, detail in rows:
        try:
            if json.loads(detail.fields_json or "{}").get("url") == url:
                return paper
        except ValueError:
            continue
    return None


def snapshot_markdown(title: str, url: str, text: str, today: str) -> str:
    return f"# {title}\n\nSource: <{url}>  \nSaved: {today}\n\n---\n\n{text.strip()}\n"


def save_clip(db: Session, library: Library, user_id: int, clip: dict) -> Paper:
    """File the clip; the caller commits."""
    today = date.today().isoformat()
    paper = create_fileless(db, library, {
        "title": clip["title"] or clip["url"],
        "authors": clip.get("authors") or [],
        "year": clip.get("year"),
        "venue": clip.get("site") or None,
        "abstract": clip.get("description") or None,
    }, source="clip")
    itemtypes.set_details(db, paper, "webpage", {"url": clip["url"], "accessed": today})
    if clip.get("tags"):
        set_paper_tags(db, paper, clip["tags"])

    text = (clip.get("text") or "")[:MAX_TEXT]
    if text.strip():
        root = Path(library.folder_path).resolve()
        dest_dir = root / ATTACHMENTS_DIR / f"paper-{paper.id}"
        dest_dir.mkdir(parents=True, exist_ok=True)
        content = snapshot_markdown(paper.title, clip["url"], text, today).encode()
        dest = unique_destination(dest_dir, f"snapshot-{today}.md")
        dest.write_bytes(content)
        db.add(PaperFile(
            paper_id=paper.id, filename=dest.name,
            file_path=dest.relative_to(root).as_posix(),
            file_sha256=sha256_bytes(content), file_size=len(content),
        ))
        fts.index_paper(db, paper.id, fts.scrub(f"{paper.title}\n{text}"))

    selection = (clip.get("selection") or "").strip()
    if selection:
        quoted = "\n".join(f"> {line}" for line in selection.splitlines())
        db.add(Note(user_id=user_id, paper_id=paper.id, content_md=f"{quoted}\n"))
    return paper
