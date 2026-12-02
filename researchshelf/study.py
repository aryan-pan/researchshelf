"""Study tools: model-written paper summaries, flashcards (written by hand,
cloze cards from a member's own highlights, or generated from a paper),
and spaced-repetition scheduling (SM-2).

Summaries and generated cards are written by the writing-assistant model
from the paper's own passages (``semantic.ensure_chunks``), so they work
with any configured chat model; nothing is sent anywhere when the
assistant is off.
"""

import json
import re
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import llm, semantic
from .models import Annotation, Flashcard, Paper, PaperSummary, utcnow

SUMMARY_CHARS = 14000
CARD_CHARS = 10000
GRADES = {"again": 0, "hard": 3, "good": 4, "easy": 5}
STOP = semantic.STOPWORDS | frozenset(
    ["however", "therefore", "because", "through", "without", "within", "whereas", "although"]
)

SUMMARY_SYSTEM = (
    "You summarize research papers for researchers deciding whether and how to read "
    "them. Use only the passages given; each starts with its page as [p. N]. Write "
    "Markdown with these sections, each short: **TL;DR** (two sentences), "
    "**Contributions**, **Methods**, **Results** (keep numbers exact), and "
    "**Limitations**. Add the page in parentheses after claims, like (p. 4). If a "
    "section isn't covered by the passages, write “Not covered in the text.”"
)

CARDS_SYSTEM = (
    "You write study flashcards from a research paper. Use only the passages "
    "given. Each card tests one idea worth remembering: a definition, a method "
    "choice and its reason, a key result with its number, or a limitation. Questions "
    "must make sense on their own (name the method or dataset, not “this paper”). "
    'Answer with JSON only: a list of objects like {"q": "...", "a": "..."}.'
)


def today() -> str:
    return date.today().isoformat()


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


def parse_cards(reply: str) -> list[tuple[str, str]]:
    """Cards from the model's reply: a JSON list, or Q:/A: lines."""
    cards: list[tuple[str, str]] = []
    start, end = reply.find("["), reply.rfind("]")
    if start != -1 and end > start:
        try:
            data = json.loads(reply[start:end + 1])
            for item in data if isinstance(data, list) else []:
                if isinstance(item, dict):
                    q = str(item.get("q") or item.get("question") or "").strip()
                    a = str(item.get("a") or item.get("answer") or "").strip()
                    if q and a:
                        cards.append((q, a))
        except ValueError:
            cards = []
    if not cards:
        for q, a in re.findall(r"Q:\s*(.+?)\s*A:\s*(.+?)(?=\n\s*Q:|\Z)", reply, re.S):
            if q.strip() and a.strip():
                cards.append((q.strip(), a.strip()))
    return [(q[:1000], a[:2000]) for q, a in cards]


def generate_cards(conf: dict, title: str, text: str, highlights: list[str], count: int):
    marked = ""
    if highlights:
        marked = "\n\nPassages the reader highlighted (prefer these):\n" + "\n".join(
            f"- {h}" for h in highlights[:20]
        )
    prompt = (
        f"Paper: {title}\n\nPassages:\n\n{text}{marked}\n\n"
        f"Write {count} flashcards as a JSON list."
    )
    return parse_cards(llm.complete(conf, CARDS_SYSTEM, prompt))[:count]


def cloze(quote: str) -> tuple[str, str] | None:
    """A fill-in-the-blank card from a highlighted sentence: the most
    distinctive word (numbers first, then the longest uncommon word) is
    blanked."""
    text = " ".join(quote.split())
    if len(text) < 30:
        return None
    numbers = re.findall(r"\b\d+(?:[.,]\d+)?%?", text)
    if numbers:
        target = max(numbers, key=len)
    else:
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z-]{5,}", text) if w.lower() not in STOP]
        if not words:
            return None
        target = max(words, key=len)
    front = re.sub(rf"(?<![\w-]){re.escape(target)}(?![\w-])", "_____", text, count=1)
    if front == text:
        return None
    return front, target


def cards_from_highlights(db: Session, user_id: int, paper: Paper) -> int:
    have = set(db.scalars(
        select(Flashcard.annotation_id).where(
            Flashcard.user_id == user_id, Flashcard.paper_id == paper.id,
            Flashcard.annotation_id.is_not(None),
        )
    ))
    created = 0
    for annotation in db.scalars(
        select(Annotation)
        .where(Annotation.paper_id == paper.id, Annotation.user_id == user_id)
        .order_by(Annotation.page, Annotation.id)
    ):
        if annotation.id in have:
            continue
        card = cloze(annotation.quote)
        if card is None:
            continue
        front, answer = card
        db.add(Flashcard(
            user_id=user_id, paper_id=paper.id, annotation_id=annotation.id,
            front=front, back=f"{answer}\n\n“{' '.join(annotation.quote.split())}” (p. {annotation.page})",
            source="highlight", due=today(),
        ))
        created += 1
    return created


def review(card: Flashcard, grade: str) -> None:
    """SM-2: ``again`` relearns today; passing grades grow the interval by
    the card's ease, which hard answers lower and easy ones raise."""
    q = GRADES[grade]
    if q < 3:
        card.reps = 0
        card.lapses += 1
        card.interval = 0
    else:
        card.reps += 1
        if card.reps == 1:
            card.interval = 1 if q < 5 else 3
        elif card.reps == 2:
            card.interval = 3 if q == 3 else 6
        else:
            factor = 1.2 if q == 3 else card.ease * (1.3 if q == 5 else 1.0)
            card.interval = max(card.interval + 1, round(card.interval * factor))
    card.ease = max(1.3, card.ease + 0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
    card.due = (date.today() + timedelta(days=card.interval)).isoformat()
    card.reviewed_at = utcnow()


def card_out(card: Flashcard, titles: dict[int, str]) -> dict:
    return {
        "id": card.id, "paper_id": card.paper_id,
        "paper_title": titles.get(card.paper_id, "") if card.paper_id else "",
        "annotation_id": card.annotation_id, "front": card.front, "back": card.back,
        "source": card.source, "due": card.due, "interval": card.interval,
        "reps": card.reps, "lapses": card.lapses, "created_at": card.created_at,
    }


def remove_paper(db: Session, paper_id: int, into: int | None) -> None:
    """Duplicate merge: cards follow the surviving paper; the merged
    paper's summary goes."""
    for card in db.scalars(select(Flashcard).where(Flashcard.paper_id == paper_id)):
        card.paper_id = into
    for summary in db.scalars(select(PaperSummary).where(PaperSummary.paper_id == paper_id)):
        db.delete(summary)
