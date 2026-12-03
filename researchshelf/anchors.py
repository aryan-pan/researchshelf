"""Quote anchors: finding a quote in a paper's text and keeping it.

Text extracted from a PDF differs from the same words in a model's answer
or in the browser's text layer: hyphenation at line ends, ligatures, curly
quotes, spacing. Matching therefore compares only letters and digits,
lowercased, and maps a match back to the original text. An exact match on
that key comes first; otherwise the closest window must match the quote
with a similarity of at least ``THRESHOLD`` (characters in common, in
order, against the lengths of both), and every number in the quote must
appear in the matched text: a near quote may drop a word, never change a
figure.
"""

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from .models import Anchor, Paper

THRESHOLD = 0.85
MIN_KEY = 12
MAX_QUOTE = 600
_PROBE = 24
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _key(text: str) -> tuple[str, list[int]]:
    """The text's letters and digits, lowercased, with each one's index in
    the original."""
    chars: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(text):
        folded = unicodedata.normalize("NFKC", ch).lower()
        for c in folded:
            if c.isalnum():
                chars.append(c)
                where.append(i)
    return "".join(chars), where


def _coverage(window: str, quote: str) -> tuple[float, int, int]:
    blocks = [b for b in SequenceMatcher(None, window, quote, autojunk=False)
              .get_matching_blocks() if b.size]
    if not blocks:
        return 0.0, 0, 0
    matched = sum(b.size for b in blocks)
    a, b = blocks[0].a, blocks[-1].a + blocks[-1].size
    # Words the quote leaves out count against it as much as words it adds.
    return min(0.99, 2 * matched / (len(quote) + (b - a))), a, b


def find(text: str, quote: str) -> tuple[int, int, float] | None:
    """Where ``quote`` occurs in ``text``: (start, end, score) as offsets
    into ``text``, score 1.0 for an exact match; None when nothing covers
    enough of the quote."""
    hay, where = _key(text)
    needle, _ = _key(quote)
    if len(needle) < MIN_KEY or not hay:
        return None
    at = hay.find(needle)
    if at >= 0:
        return where[at], where[at + len(needle) - 1] + 1, 1.0
    starts = set()
    longest = SequenceMatcher(None, hay, needle, autojunk=False).find_longest_match(
        0, len(hay), 0, len(needle)
    )
    if longest.size:
        starts.add(longest.a - longest.b)
    head = hay.find(needle[:_PROBE])
    if head >= 0:
        starts.add(head)
    tail = hay.find(needle[-_PROBE:])
    if tail >= 0:
        starts.add(tail + _PROBE - len(needle))
    slack = max(8, len(needle) // 5)
    best = None
    for start in starts:
        lo = max(0, start - slack)
        window = hay[lo:start + len(needle) + slack]
        score, a, b = _coverage(window, needle)
        if score < THRESHOLD or (best is not None and score <= best[2]):
            continue
        begin, end = where[lo + a], where[lo + b - 1] + 1
        if _numbers_kept(quote, text[begin:end]):
            best = (begin, end, score)
    return best


def _numbers_kept(quote: str, matched: str) -> bool:
    return not (Counter(_NUMBER.findall(quote)) - Counter(_NUMBER.findall(matched)))


def page_texts(paper: Paper, data_dir: Path) -> list[tuple[int, str]]:
    from . import readerview  # readerview builds on semantic, which uses find()

    return [
        (p["page"], " ".join(p["paragraphs"]))
        for p in readerview.page_texts(paper, data_dir)
        if p.get("page")
    ]


def locate(paper: Paper, quote: str, data_dir: Path, page: int | None = None) -> dict | None:
    """Find ``quote`` in the paper's pages, the hinted page and its
    neighbours first: {page, quote (the words as printed), score}."""
    pages = page_texts(paper, data_dir)
    if page:
        pages.sort(key=lambda item: (abs(item[0] - page), item[0]))
    best = None
    for number, text in pages:
        hit = find(text, quote)
        if hit and (best is None or hit[2] > best["score"]):
            best = {"page": number, "quote": text[hit[0]:hit[1]], "score": round(hit[2], 3)}
            if hit[2] == 1.0:
                break
    return best


def create(
    db: Session, paper_id: int, page: int | None, quote: str, source: str,
    user_id: int | None,
) -> Anchor:
    anchor = Anchor(paper_id=paper_id, page=page, quote=quote.strip()[:MAX_QUOTE],
                    source=source, user_id=user_id)
    db.add(anchor)
    db.flush()
    return anchor


def remove_paper(db: Session, paper_id: int) -> None:
    db.execute(delete(Anchor).where(Anchor.paper_id == paper_id))
