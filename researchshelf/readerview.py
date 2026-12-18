"""Reader helpers beyond the PDF canvas: the paper's text as reflowable
paragraphs per page (for the text view), cached under the data directory
by the file's hash, and transcribing an area snapshot (an equation into
LaTeX, a table into CSV) with a model that reads images."""

import json
import re
from pathlib import Path

from . import llm, semantic
from .models import Paper

TARGETS = ("latex", "csv")
CSV_SYSTEM = (
    "You transcribe a table from an image of a research paper into CSV. Answer "
    "with the CSV only, no prose and no code fences: a header row first, comma "
    "separated, fields quoted when they hold commas or quotes. Keep numbers, "
    "units and symbols exactly as printed; flatten multi-level headers as "
    "\"Group / Column\". If the image holds no table, answer exactly: NO_TABLE"
)
LATEX_SYSTEM = (
    "You transcribe mathematics from an image of a research paper into LaTeX. "
    "Answer with the LaTeX only, no prose and no code fences: one equation per "
    "line, without surrounding $ or \\[ \\]. Use amsmath environments (aligned, "
    "cases, pmatrix) where the layout needs them. If the image holds no "
    "mathematics, answer exactly: NO_MATH"
)
_HYPHEN = re.compile(r"(\w)-\n(\w)")


def _cache_path(data_dir: Path, paper: Paper) -> Path:
    sha = (paper.file_sha256 or "none").replace(":", "-")[:80]
    return data_dir / "text" / f"paper-{paper.id}-{sha}.json"


def paragraphs(text: str) -> list[str]:
    """Rejoin a page's extracted lines into paragraphs: hyphenated breaks
    healed, a paragraph ending where a short line closes a sentence."""
    text = _HYPHEN.sub(r"\1\2", text.replace("\r", ""))
    lines = [ln.strip() for ln in text.split("\n")]
    widths = sorted(len(ln) for ln in lines if ln)
    typical = widths[int(len(widths) * 0.8)] if widths else 0
    out: list[str] = []
    current: list[str] = []
    for line in lines:
        if not line:
            if current:
                out.append(" ".join(current))
                current = []
            continue
        current.append(line)
        if line[-1] in ".:?!" and typical and len(line) < 0.7 * typical:
            out.append(" ".join(current))
            current = []
    if current:
        out.append(" ".join(current))
    return [p for p in out if p.strip()]


def page_texts(paper: Paper, data_dir: Path) -> list[dict]:
    cache = _cache_path(data_dir, paper)
    if cache.exists():
        try:
            return json.loads(cache.read_text())
        except (OSError, ValueError):
            pass
    pages = [
        {"page": number, "paragraphs": paragraphs(text)}
        for number, text in semantic._page_texts(paper, data_dir, max_chars=0)
    ]
    cache.parent.mkdir(parents=True, exist_ok=True)
    for old in cache.parent.glob(f"paper-{paper.id}-*.json"):
        old.unlink(missing_ok=True)
    cache.write_text(json.dumps(pages))
    return pages


def remove_paper(data_dir: Path, paper_id: int) -> None:
    for old in (data_dir / "text").glob(f"paper-{paper_id}-*.json"):
        old.unlink(missing_ok=True)


def transcribe_area(conf: dict, png: bytes, target: str) -> str:
    if target == "csv":
        system, ask, none = CSV_SYSTEM, "Transcribe the table in this image.", "NO_TABLE"
        missing = "The model found no table in that area."
    else:
        system, ask, none = LATEX_SYSTEM, "Transcribe the mathematics in this image.", "NO_MATH"
        missing = "The model found no mathematics in that area."
    text = llm.complete(conf, system, ask, image=png).strip()
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text).strip()
    if not text or text == none:
        raise llm.LLMError(missing)
    return text
