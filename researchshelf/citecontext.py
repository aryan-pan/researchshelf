"""How a paper is cited: the sentences in other papers of its library that
cite it, found through each citing paper's parsed bibliography (marker →
entry → this paper), optionally labelled by the caller's model as
supporting, contrasting or merely mentioning it."""

import json
import logging
import re
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import bibliography, llm
from .models import Paper, PaperReference

logger = logging.getLogger(__name__)

STANCES = ("supports", "contrasts", "mentions")
MAX_PER_PAPER = 6
MAX_SENTENCE = 500
MAX_CLASSIFY = 60
MAX_CANDIDATES = 500
_SENTENCE_END = re.compile(
    r"(?<=[.!?])(?<!\bal\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bcf\.)(?<!\bFig\.)(?<!\bEq\.)"
    r"(?<!\bvs\.)\s+(?=[A-Z“\"])"
)
_NUMERIC = re.compile(r"\[\s*\d{1,4}(?:\s*[,;\-‐‑‒–—−]\s*\d{1,4})*\s*\]")
_AUTHOR_YEAR = re.compile(r"\([^()]{0,240}?\b(?:1[89]|20)\d{2}[a-z]?\b[^()]{0,120}\)")

SYSTEM = (
    "You label how sentences in research papers cite a given work. For each "
    "numbered sentence answer supports (agrees with, confirms or builds on it), "
    "contrasts (disagrees with, contradicts or reports results against it) or "
    "mentions (neutral background or a pointer). Answer with a JSON array of the "
    "labels only, one per sentence, in order."
)


def body_text(text: str) -> str:
    """The text before the last references heading."""
    headings = list(bibliography._HEADING.finditer(text))
    return text[: headings[-1].start()] if headings else text


def sentences(text: str) -> list[str]:
    joined = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    joined = " ".join(joined.split())
    return [s.strip() for s in _SENTENCE_END.split(joined) if s.strip()]


def citing_sentences(text: str, style: str, entries: list[dict], target: set[int],
                     limit: int = MAX_PER_PAPER) -> list[str]:
    """Sentences of ``text`` with an in-text marker that maps to one of the
    ``target`` entries (indices into ``entries``)."""
    pattern = _NUMERIC if style == "numbered" else _AUTHOR_YEAR
    wanted = [entries[i] for i in target]
    found: list[str] = []
    for sentence in sentences(body_text(text)):
        for marker in pattern.finditer(sentence):
            cited = bibliography.entries_for_marker(
                style, entries, marker.group(0), sentence[: marker.start()]
            )
            if any(e in wanted for e in cited):
                found.append(sentence[:MAX_SENTENCE])
                break
        if len(found) >= limit:
            break
    return found


def _candidates(db: Session, paper: Paper) -> list[Paper]:
    """Papers with a file in the same library, other than ``paper``: those
    whose stored references match it first, then the most recently added."""
    conditions = []
    if paper.doi:
        conditions.append(func.lower(PaperReference.doi) == paper.doi.lower())
    if paper.arxiv_id:
        conditions.append(PaperReference.arxiv_id == paper.arxiv_id)
    known: set[int] = set()
    if conditions:
        known = set(db.scalars(select(PaperReference.paper_id).where(or_(*conditions))).all())
    shelf = db.scalars(
        select(Paper).where(Paper.library_id == paper.library_id, Paper.id != paper.id,
                            Paper.file_path != "").order_by(Paper.id.desc())
    ).all()
    shelf.sort(key=lambda p: p.id not in known)
    return shelf[:MAX_CANDIDATES]


def contexts(db: Session, paper: Paper, data_dir: Path) -> list[dict]:
    """[{paper, sentences}] for every library paper whose text cites ``paper``.
    Parses a candidate's bibliography when it is missing. Runs in a job."""
    out = []
    for citing in _candidates(db, paper):
        row = bibliography.cached(db, citing)
        if row is None:
            bibliography.build(db, citing, data_dir)
            row = bibliography.cached(db, citing)
        if row is None or row.style == "none":
            continue
        entries = json.loads(row.entries_json or "[]")
        resolved = bibliography.resolve_entries(db, citing, entries, [paper.library_id])
        target = {i for i, r in enumerate(resolved) if r["paper_id"] == paper.id}
        if not target:
            continue
        text = bibliography.pdf_text(citing) or bibliography._ocr_text(db, citing, data_dir)
        found = citing_sentences(text, row.style, entries, target)
        if found:
            out.append({
                "paper": {"id": citing.id, "title": citing.title, "year": citing.year},
                "sentences": [{"text": s, "stance": None} for s in found],
            })
    return out


def classify(conf: dict, title: str, items: list[dict]) -> bool:
    """Label every sentence in ``items`` in place. False when the model's
    answer can't be used (the sentences keep no label)."""
    flat = [s for item in items for s in item["sentences"]][:MAX_CLASSIFY]
    if not flat:
        return False
    numbered = "\n".join(f"{i}. {s['text']}" for i, s in enumerate(flat, start=1))
    prompt = f"The cited work: “{title}”.\n\nSentences:\n{numbered}"
    try:
        answer = llm.complete(conf, SYSTEM, prompt)
    except llm.LLMError as exc:
        logger.info("citecontext: classification failed: %s", exc)
        return False
    labels = parse_labels(answer, len(flat))
    if labels is None:
        return False
    for sentence, label in zip(flat, labels, strict=True):
        sentence["stance"] = label
    return True


def parse_labels(answer: str, count: int) -> list[str] | None:
    match = re.search(r"\[.*\]", answer, re.DOTALL)
    try:
        labels = json.loads(match.group(0)) if match else None
    except ValueError:
        labels = None
    if labels is None:
        labels = re.findall(r"\b(supports|contrasts|mentions)\b", answer.lower())
    labels = [str(label).strip().lower() for label in labels]
    if len(labels) != count or any(label not in STANCES for label in labels):
        return None
    return labels
