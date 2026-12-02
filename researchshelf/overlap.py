"""Overlap check for a manuscript: passages it shares word for word with
the full text of papers in the caller's libraries (the full-text index),
before a journal's similarity check finds them. Runs in a job.

Candidates come from phrase queries on the index with probes spread
through the manuscript; each candidate is then compared on 8-word
shingles, and shared runs are merged into passages."""

import re

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .models import Paper

SHINGLE = 8
PROBE = 6
MAX_PROBES = 60
MAX_CANDIDATES = 40
MAX_PASSAGES = 5
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "is", "are",
    "was", "were", "be", "by", "as", "at", "that", "this", "it", "from", "we", "our",
}


def plain_text(source: str, latex: bool) -> str:
    """The prose of a manuscript: LaTeX or Markdown markup, math, citations,
    comments and the bibliography removed."""
    if latex:
        body = source.split(r"\begin{document}", 1)[-1].split(r"\end{document}", 1)[0]
        body = re.sub(r"(?<!\\)%.*", " ", body)
        body = re.sub(r"\\bibliography\{[^}]*\}|\\begin\{thebibliography\}.*", " ", body,
                      flags=re.S)
        body = re.sub(r"\$\$.*?\$\$|\$[^$]*\$|\\\[.*?\\\]", " ", body, flags=re.S)
        body = re.sub(r"\\begin\{(equation|align|figure|table)\*?\}.*?\\end\{\1\*?\}", " ",
                      body, flags=re.S)
        body = re.sub(r"\\(cite[a-z]*|ref|eqref|label|includegraphics|url)\*?"
                      r"(\[[^\]]*\])*\{[^}]*\}", " ", body)
        body = re.sub(r"\\[A-Za-z]+\*?(\[[^\]]*\])?", " ", body)
        return re.sub(r"[{}]", " ", body)
    body = re.sub(r"```.*?```", " ", source, flags=re.S)
    body = re.sub(r"\$\$.*?\$\$|\$[^$]*\$", " ", body, flags=re.S)
    body = re.sub(r"\[@[^\]]*\]|@[\w:-]+", " ", body)
    return re.sub(r"[#*_>`\[\]()]", " ", body)


def words(content: str) -> list[str]:
    return _WORD.findall(content.lower())


def _shingles(tokens: list[str]) -> dict[tuple, int]:
    out: dict[tuple, int] = {}
    for i in range(len(tokens) - SHINGLE + 1):
        out.setdefault(tuple(tokens[i:i + SHINGLE]), i)
    return out


def _probes(tokens: list[str]) -> list[str]:
    if len(tokens) < PROBE:
        return []
    step = max(1, (len(tokens) - PROBE) // MAX_PROBES)
    probes = []
    for i in range(0, len(tokens) - PROBE + 1, step):
        gram = tokens[i:i + PROBE]
        if sum(w not in _STOP for w in gram) >= 3:
            probes.append(" ".join(gram))
        if len(probes) >= MAX_PROBES:
            break
    return probes


def candidates(db: Session, tokens: list[str], library_ids: list[int] | None,
               exclude: set[int]) -> list[int]:
    hits: dict[int, int] = {}
    for probe in _probes(tokens):
        rows = db.execute(text("SELECT paper_id FROM paper_fts WHERE paper_fts MATCH :q LIMIT 50"),
                          {"q": f'"{probe}"'}).all()
        for (paper_id,) in rows:
            hits[int(paper_id)] = hits.get(int(paper_id), 0) + 1
    ids = [pid for pid in hits if pid not in exclude]
    if library_ids is not None and ids:
        allowed = set(db.scalars(select(Paper.id).where(
            Paper.id.in_(ids), Paper.library_id.in_(library_ids))).all())
        ids = [pid for pid in ids if pid in allowed]
    return sorted(ids, key=lambda pid: -hits[pid])[:MAX_CANDIDATES]


def _runs(positions: list[int]) -> list[tuple[int, int]]:
    """Shingle start positions → merged word spans [start, end)."""
    spans: list[tuple[int, int]] = []
    for pos in sorted(positions):
        start, end = pos, pos + SHINGLE
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    return spans


def check(db: Session, source: str, latex: bool, library_ids: list[int] | None,
          exclude: set[int] | None = None) -> dict:
    tokens = words(plain_text(source, latex))
    report = {"words": len(tokens), "matched_words": 0, "percent": 0.0, "sources": []}
    if len(tokens) < SHINGLE:
        return report
    mine = _shingles(tokens)
    covered: set[int] = set()
    for paper_id in candidates(db, tokens, library_ids, exclude or set()):
        row = db.execute(text("SELECT content FROM paper_fts WHERE paper_id = :p"),
                         {"p": paper_id}).first()
        if row is None:
            continue
        theirs_tokens = words(row[0] or "")
        theirs = _shingles(theirs_tokens)
        shared = [pos for gram, pos in mine.items() if gram in theirs]
        if not shared:
            continue
        spans = _runs(shared)
        span_words = {i for a, b in spans for i in range(a, b)}
        covered |= span_words
        passages = []
        for a, b in sorted(spans, key=lambda s: s[0] - s[1])[:MAX_PASSAGES]:
            at = theirs[tuple(tokens[a:a + SHINGLE])]
            passages.append({
                "text": " ".join(tokens[a:b]),
                "words": b - a,
                "context": " ".join(theirs_tokens[max(0, at - 12):at + (b - a) + 12]),
            })
        paper = db.get(Paper, paper_id)
        report["sources"].append({
            "paper": {"id": paper_id, "title": paper.title if paper else "",
                      "year": paper.year if paper else None},
            "matched_words": len(span_words),
            "percent": round(100 * len(span_words) / len(tokens), 1),
            "passages": passages,
        })
    report["sources"].sort(key=lambda s: -s["matched_words"])
    report["matched_words"] = len(covered)
    report["percent"] = round(100 * len(covered) / len(tokens), 1)
    return report
