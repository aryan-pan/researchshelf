"""Paper summaries: the writing-assistant model summarizes a paper from its
own passages (``semantic.ensure_chunks``), so it works with any configured
chat model; nothing is sent anywhere when the assistant is off.
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import llm, semantic
from .models import Paper, PaperSummary

SUMMARY_CHARS = 14000

SUMMARY_SYSTEM = (
    "You summarize research papers for researchers deciding whether and how to read "
    "them. Use only the passages given; each starts with its page as [p. N]. Write "
    "Markdown with these sections, each short: **TL;DR** (two sentences), "
    "**Contributions**, **Methods**, **Results** (keep numbers exact), and "
    "**Limitations**. Add the page in parentheses after claims, like (p. 4). If a "
    "section isn't covered by the passages, write “Not covered in the text.”"
)


def paper_text(db: Session, paper: Paper, data_dir: Path, limit: int) -> str:
    """The paper's passages in order, page-tagged, up to ``limit`` chars."""
    chunks = semantic.ensure_chunks(db, paper, data_dir)
    db.commit()
    out, total = [], 0
    seen_pages = set()
    for chunk in chunks:
        tag = f"[p. {chunk.page}] " if chunk.page and chunk.page not in seen_pages else ""
        if chunk.page:
            seen_pages.add(chunk.page)
        piece = tag + chunk.text
        if total + len(piece) > limit:
            break
        out.append(piece)
        total += len(piece)
    return "\n\n".join(out)


def summarize(conf: dict, title: str, text: str) -> str:
    prompt = f"Paper: {title}\n\nPassages:\n\n{text}\n\nSummarize this paper."
    return llm.complete(conf, SUMMARY_SYSTEM, prompt).strip()


def remove_paper(db: Session, paper_id: int) -> None:
    """A paper's summary goes with it (deleted, or merged into another)."""
    for summary in db.scalars(select(PaperSummary).where(PaperSummary.paper_id == paper_id)):
        db.delete(summary)
