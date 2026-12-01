"""A paper's own bibliography, for resolving in-text citations in the reader.

The PDF's text is read once (a background job), its reference section is
split into entries, and the entries are cached per paper. Clicking a marker
in the reader maps it to entries here:

- **Numbered styles** (``[14]``, ``[3, 7–9]``): the Nth entry of a
  bibliography whose ``[1] [2] [3] …`` or ``1. 2. 3. …`` labels were found
  in sequence. This is the reliable path.
- **Author–year styles** (``(Vaswani et al., 2017)``): first-author surname
  plus year, resolved only when exactly one entry fits. Entry boundaries in
  unnumbered bibliographies are a heuristic over extracted lines, so an
  ambiguous or unmatched marker resolves to nothing rather than a guess.

Which *work* an entry names is decided by `citations.match_keys` — DOI and
arXiv id parsed from the entry, or the title of a stored reference or a
library paper found verbatim in the entry text — never by a separate
matcher. Library resolution happens at query time, scoped to the libraries
the caller can read, so it follows the shelf as it grows.
"""

import json
import logging
import re
import unicodedata
from pathlib import Path

from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from .citations import MIN_TITLE_KEY_LEN, match_keys
from .dedupe import normalized_title
from .models import Paper, PaperBibliography, PaperOcr, PaperReference
from .server_settings import get_int
from .settings_registry import default_value

logger = logging.getLogger(__name__)

MAX_ENTRY_CHARS = default_value("bibliography_max_entry_chars")
MAX_ENTRIES = default_value("bibliography_max_entries")
MAX_RANGE = default_value("bibliography_max_range")

_HEADING = re.compile(
    r"^\s*(?:\d{1,2}\.?\s+|[IVX]{1,4}\.\s+)?"
    r"(references(?:\s+and\s+notes)?|bibliography|works\s+cited|literature\s+cited|"
    r"cited\s+literature)\s*:?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_END_HEADING = re.compile(
    r"^\s*(?:[A-Z]\.?\s+|\d{1,2}\.?\s+)?(appendix|appendices|supplementary\s+material"
    r"|acknowledg(?:e)?ments?)\b[^\n]{0,60}$",
    re.IGNORECASE | re.MULTILINE,
)
_YEAR = re.compile(r"\b((?:19|20)\d{2})([a-z])?\b")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
_ARXIV = re.compile(
    r"(?:arxiv(?:\.org/(?:abs|pdf)/|\s*:\s*|\s+preprint\s+arxiv\s*:\s*))"
    r"(\d{4}\.\d{4,5})(?:v\d+)?",
    re.IGNORECASE,
)
_UNSTORABLE = re.compile(r"[\ud800-\udfff\x00]")
_DASHES = r"\-‐‑‒–—−"
_NUMERIC_MARKER = re.compile(r"^\[?\s*(\d{1,4}(?:\s*[,;" + _DASHES + r"]\s*\d{1,4})*)\s*\]?$")
_NAME = r"[A-Z][\w'’\-]+"
_STOPWORDS = {"see", "e.g", "eg", "cf", "i.e", "ie", "also", "and", "for", "in", "but"}


# ---------- text ----------


def pdf_text(paper: Paper) -> str:
    """All of the PDF's extractable text. Unlike the search index this is not
    length-capped: the bibliography sits at the very end."""
    if paper.file_path:
        pdf = Path(paper.library.folder_path) / paper.file_path
        if pdf.is_file():
            try:
                reader = PdfReader(pdf)
                chunks = []
                for page in reader.pages:
                    try:
                        chunks.append(page.extract_text() or "")
                    except Exception:
                        continue
                text = _UNSTORABLE.sub("", "\n".join(chunks))
                if text.strip():
                    return text
            except Exception as exc:
                logger.info("bibliography: unreadable PDF %s: %s", pdf, exc)
    return ""


def _ocr_text(db: Session, paper: Paper, data_dir: Path) -> str:
    record = db.scalar(select(PaperOcr).where(PaperOcr.paper_id == paper.id))
    if record is None:
        return ""
    path = data_dir / record.file_path
    return path.read_text(encoding="utf-8") if path.is_file() else ""


# ---------- bibliography parsing ----------


def _join_lines(text: str) -> str:
    text = re.sub(r"(\w)-\n(\w)", r"\1-\2", text)
    return " ".join(text.split())


def reference_section(text: str) -> str:
    """Text from the last references heading to the next appendix-like
    heading (or the end). Empty when no heading is found."""
    headings = list(_HEADING.finditer(text))
    if not headings:
        return ""
    start = headings[-1].end()
    end_match = _END_HEADING.search(text, start)
    return text[start : end_match.start() if end_match else len(text)]


def _split_numbered(section: str, max_entries: int = MAX_ENTRIES) -> list[tuple[int, str]]:
    """Entries labelled [1] [2] … (or 1. 2. … at line starts), found in
    sequence so a stray number inside an entry can't start a new one."""
    for pattern in (r"\[{n}\]", r"(?:^|\n)\s*{n}\.\s"):
        positions = []
        cursor, n = 0, 1
        while n <= max_entries:
            match = re.compile(pattern.format(n=n)).search(section, cursor)
            if match is None:
                break
            positions.append((n, match.start(), match.end()))
            cursor, n = match.end(), n + 1
        if len(positions) >= 3:
            entries = []
            for i, (number, _start, body_start) in enumerate(positions):
                body_end = positions[i + 1][1] if i + 1 < len(positions) else len(section)
                entries.append((number, section[body_start:body_end]))
            return entries
    return []


_ENTRY_START = re.compile(
    r"^(?:"
    + _NAME
    + r",\s+(?:[A-Z]\.|[A-Z][a-z]+)"  # Vaswani, A.  /  Vaswani, Ashish
    + r"|(?:[A-Z]\.\s*)+"
    + _NAME  # A. Vaswani
    + r"|[A-Z][a-z]+\s+(?:[A-Z]\.\s+)?"
    + _NAME
    + r"\s*(?:,|and\b|\.)"  # Ashish Vaswani,
    + r"|(?:van|von|de|der|den|di|da|le|la)\s+"  # van der Maaten, L.
    + r")"
)


def _split_author_year(section: str, max_entries: int = MAX_ENTRIES) -> list[str]:
    """Unnumbered entries: a line starts a new entry when it looks like an
    author list and the entry so far already holds a year and ends a
    sentence. Hanging indents are lost in extracted text, so this is a
    heuristic — callers only trust unique surname+year matches."""
    entries: list[list[str]] = []
    for raw in section.splitlines():
        line = raw.strip()
        if not line:
            continue
        current = entries[-1] if entries else None
        joined = " ".join(current) if current else ""
        starts = bool(_ENTRY_START.match(line))
        if current is None or (
            starts and _YEAR.search(joined) and re.search(r"[.)\d]\s*$", joined)
        ):
            entries.append([line])
        else:
            current.append(line)
    return ["\n".join(lines) for lines in entries][:max_entries]


def _fold(word: str) -> str:
    decomposed = unicodedata.normalize("NFKD", word)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def _first_author(text: str) -> str:
    head = text[:120]
    for pattern in (
        r"^((?:(?:van|von|de|der|den|di|da|le|la)\s+)*" + _NAME + r"),",
        r"^(?:[A-Z]\.\s*)+((?:(?:van|von|de|der|den|di|da|le|la)\s+)*" + _NAME + r")",
        r"^[A-Z][a-z]+\s+(?:[A-Z]\.\s+)?((?:(?:van|von|de|der|den|di|da|le|la)\s+)*"
        + _NAME
        + r")\s*(?:,|and\b|\.)",
    ):
        match = re.match(pattern, head)
        if match:
            return _fold(match.group(1).split()[-1])
    return ""


def _entry(number: int | None, raw: str, max_chars: int = MAX_ENTRY_CHARS) -> dict:
    text = _join_lines(raw)[:max_chars].strip()
    year = _YEAR.search(text)
    doi = _DOI.search(text)
    arxiv = _ARXIV.search(text)
    return {
        "number": number,
        "text": text,
        "first_author": _first_author(text),
        "year": int(year.group(1)) if year else None,
        "year_suffix": (year.group(2) or "") if year else "",
        "doi": doi.group(1).rstrip(".,;)]") if doi else None,
        "arxiv_id": arxiv.group(1) if arxiv else None,
    }


def parse_bibliography(
    text: str, max_entries: int = MAX_ENTRIES, max_entry_chars: int = MAX_ENTRY_CHARS
) -> dict:
    """{"style": "numbered" | "author_year" | "none", "entries": [...]}"""
    section = reference_section(text)
    if not section.strip():
        return {"style": "none", "entries": []}
    numbered = _split_numbered(section, max_entries)
    if numbered:
        return {
            "style": "numbered",
            "entries": [_entry(number, body, max_entry_chars) for number, body in numbered],
        }
    entries = [
        _entry(None, raw, max_entry_chars) for raw in _split_author_year(section, max_entries)
    ]
    keyed = [e for e in entries if e["first_author"] and e["year"]]
    if len(keyed) >= 3:
        return {"style": "author_year", "entries": entries}
    return {"style": "none", "entries": []}


# ---------- cache ----------


def build(db: Session, paper: Paper, data_dir: Path) -> dict:
    """Parse and cache the paper's bibliography. Runs in a job."""
    text = pdf_text(paper) or _ocr_text(db, paper, data_dir)
    parsed = (
        parse_bibliography(
            text,
            get_int(db, "bibliography_max_entries"),
            get_int(db, "bibliography_max_entry_chars"),
        )
        if text
        else {"style": "none", "entries": []}
    )
    row = db.scalar(select(PaperBibliography).where(PaperBibliography.paper_id == paper.id))
    if row is None:
        row = PaperBibliography(paper_id=paper.id)
        db.add(row)
    row.file_sha256 = paper.file_sha256
    row.style = parsed["style"]
    row.entries_json = json.dumps(parsed["entries"])
    db.commit()
    return {"paper_id": paper.id, "style": parsed["style"], "entries": len(parsed["entries"])}


def cached(db: Session, paper: Paper) -> PaperBibliography | None:
    """The cached parse, or None when missing or made from a different PDF."""
    row = db.scalar(select(PaperBibliography).where(PaperBibliography.paper_id == paper.id))
    if row is None or row.file_sha256 != paper.file_sha256:
        return None
    return row


def remove(db: Session, paper_id: int) -> None:
    """Drop a paper's cached bibliography — with the paper, or when its
    text changes (OCR added or removed)."""
    for row in db.scalars(
        select(PaperBibliography).where(PaperBibliography.paper_id == paper_id)
    ):
        db.delete(row)


# ---------- markers ----------


def parse_numeric_marker(marker: str, max_range: int = MAX_RANGE) -> list[int]:
    """[14] → [14]; [3, 7–9] → [3, 7, 8, 9]. Empty if not a numeric marker."""
    match = _NUMERIC_MARKER.match(marker.strip())
    if not match:
        return []
    numbers: list[int] = []
    for part in re.split(r"[,;]", match.group(1)):
        bounds = [int(b) for b in re.split("[" + _DASHES + "]", part) if b.strip()]
        if len(bounds) == 1:
            values = bounds
        elif len(bounds) == 2 and bounds[0] <= bounds[1] <= bounds[0] + max_range:
            values = list(range(bounds[0], bounds[1] + 1))
        else:
            return []
        numbers.extend(v for v in values if v not in numbers)
    return numbers


def parse_author_year_marker(marker: str, context: str = "") -> list[tuple[str, int, str]]:
    """(Vaswani et al., 2017; Lee, 2020a) → [("vaswani", 2017, ""), ("lee", 2020, "a")].
    A narrative citation — Vaswani et al. (2017) — takes its surname from
    the text just before the parenthesis (`context`)."""
    inner = marker.strip().strip("()[]")
    cites: list[tuple[str, int, str]] = []
    for part in re.split(r";", inner):
        years = list(_YEAR.finditer(part))
        if not years:
            continue
        names = [
            n for n in re.findall(_NAME, part[: years[0].start()])
            if n.lower().rstrip(".") not in _STOPWORDS
        ]
        surname = names[0] if names else ""
        if not surname and not cites:
            tail = re.search(
                r"(" + _NAME + r")(?:\s+et\s+al\.?|\s+(?:and|&)\s+" + _NAME + r")?[\s,'’s]*$",
                context.strip(),
            )
            surname = tail.group(1) if tail else ""
        if not surname:
            continue
        for year in years:
            cites.append((_fold(surname), int(year.group(1)), year.group(2) or ""))
    return cites


def entries_for_marker(
    style: str,
    entries: list[dict],
    marker: str,
    context: str = "",
    max_range: int = MAX_RANGE,
) -> list[dict]:
    """The bibliography entries a clicked marker cites. Unmappable markers
    (out of range, ambiguous author–year) map to nothing."""
    if style == "numbered":
        by_number = {e["number"]: e for e in entries}
        return [by_number[n] for n in parse_numeric_marker(marker, max_range) if n in by_number]
    if style == "author_year":
        found = []
        for surname, year, suffix in parse_author_year_marker(marker, context):
            candidates = [
                e for e in entries
                if e["year"] == year
                and (not suffix or e["year_suffix"] == suffix)
                and (
                    e["first_author"] == surname
                    or surname in [_fold(w) for w in re.findall(r"[\w'’\-]+", e["text"][:40])]
                )
            ]
            if len(candidates) > 1:
                candidates = [e for e in candidates if e["first_author"] == surname]
            if len(candidates) == 1 and candidates[0] not in found:
                found.append(candidates[0])
        return found
    return []


# ---------- resolution ----------


def _title_in(entry_norm: str, title: str | None) -> bool:
    norm = normalized_title(title or "")
    return len(norm) >= MIN_TITLE_KEY_LEN and norm in entry_norm


def _year_fits(entry: dict, year: int | None) -> bool:
    return not entry["year"] or not year or abs(entry["year"] - year) <= 1


def resolve_entries(
    db: Session,
    paper: Paper,
    entries: list[dict],
    library_ids: list[int] | None,
) -> list[dict]:
    """Identify the work each entry names and whether the caller already
    holds it. `library_ids` are the libraries the caller can read (None =
    all, for admins); nothing outside them is ever reported."""
    refs = db.scalars(select(PaperReference).where(PaperReference.paper_id == paper.id)).all()
    query = select(Paper).where(Paper.id != paper.id)
    if library_ids is not None:
        query = query.where(Paper.library_id.in_(library_ids))
    shelf = db.scalars(query).all()
    # Prefer a copy in the library the reader is in.
    shelf = sorted(shelf, key=lambda p: (p.library_id != paper.library_id, p.id))
    index: dict[str, Paper] = {}
    for candidate in shelf:
        for key in match_keys(candidate.doi, candidate.arxiv_id, candidate.title):
            index.setdefault(key, candidate)

    results = []
    for entry in entries:
        entry_norm = normalized_title(entry["text"])
        doi, arxiv_id, title, year = entry["doi"], entry["arxiv_id"], None, entry["year"]
        authors: list[str] = []

        id_keys = set(match_keys(doi, arxiv_id, None))
        stored = next(
            (r for r in refs if id_keys & set(match_keys(r.doi, r.arxiv_id, None))), None
        )
        if stored is None:
            titled = [r for r in refs if _title_in(entry_norm, r.title) and _year_fits(entry, r.year)]
            titled.sort(key=lambda r: len(normalized_title(r.title)), reverse=True)
            stored = titled[0] if titled else None
        if stored is not None:
            doi, arxiv_id = doi or stored.doi, arxiv_id or stored.arxiv_id
            title, year = stored.title or None, stored.year or year

        held = None
        for key in match_keys(doi, arxiv_id, title):
            if key in index:
                held = index[key]
                break
        if held is None:
            titled = [
                p for p in shelf if _title_in(entry_norm, p.title) and _year_fits(entry, p.year)
            ]
            titled.sort(key=lambda p: len(normalized_title(p.title)), reverse=True)
            if titled:
                held = next(
                    (index[k] for k in match_keys(None, None, titled[0].title) if k in index),
                    None,
                )

        if held is not None:
            status = "library"
            doi, arxiv_id = doi or held.doi, arxiv_id or held.arxiv_id
            title, year, authors = held.title, held.year or year, held.authors
        elif doi or arxiv_id:
            status = "external"
        else:
            status = "unresolved"
        results.append(
            {
                "number": entry["number"],
                "text": entry["text"],
                "status": status,
                "title": title,
                "authors": authors,
                "year": year,
                "doi": doi,
                "arxiv_id": arxiv_id,
                "paper_id": held.id if held is not None else None,
                "library_id": held.library_id if held is not None else None,
                "library_name": held.library.name if held is not None else None,
                "has_file": bool(held.file_path) if held is not None else False,
            }
        )
    return results
