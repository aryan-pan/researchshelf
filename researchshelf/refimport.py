"""Import reference files — BibTeX, RIS, CSL-JSON — as library entries.

The on-ramp from Mendeley, EndNote, Paperpile, JabRef, Zotero exports and
hand-kept ``.bib`` files. Every format is parsed into the same entry dict;
entries become metadata-only papers (attach PDFs later), skipping anything
the library already holds by DOI, arXiv id or normalized title. Notes in
the file (BibTeX ``annote``, RIS ``N1``) become the importer's own note.
"""

import json
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import itemtypes
from .dedupe import normalized_title
from .ingest import create_fileless, set_paper_tags
from .models import Library, Note, Paper

MAX_ENTRIES = 20000

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>?#]+)", re.IGNORECASE)
_ARXIV_BARE = re.compile(r"^\s*(?:arxiv:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?\s*$", re.I)
_ARXIV_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)(\d{4}\.\d{4,5})", re.I)
_YEAR_RE = re.compile(r"\b(1[5-9]\d\d|20\d\d|21\d\d)\b")


@dataclass
class RefEntry:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    tags: list[str] = field(default_factory=list)
    note: str = ""
    entry_type: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    source_format: str = ""

    def typed(self) -> tuple[str, dict[str, str]]:
        """The entry's item type and type-specific fields, from whichever
        format it came in."""
        kind = self.entry_type.lower()
        if self.source_format == "bibtex":
            return itemtypes.from_bibtex(kind, self.fields)
        if self.source_format == "ris":
            item_type = itemtypes.RIS_TYPES.get(kind, "other" if kind else "article")
            f = self.fields
            pages = "–".join(p for p in (f.get("SP", ""), f.get("EP", "")) if p)
            return item_type, itemtypes.clean_fields(item_type, {
                "publisher": f.get("PB"), "place": f.get("CY"), "edition": f.get("ET"),
                "isbn": f.get("SN") if item_type in ("book", "chapter") else None,
                "volume": f.get("VL") if item_type != "report" else None,
                "number": f.get("VL") if item_type == "report" else None,
                "issue": f.get("IS"), "pages": pages, "url": f.get("UR"),
                "editors": f.get("A2") or f.get("ED"), "thesis_type": f.get("M3"),
            })
        if self.source_format == "csl-json":
            item_type = itemtypes.CSL_TYPES.get(kind, "other" if kind else "article")
            f = self.fields
            return item_type, itemtypes.clean_fields(item_type, {
                "publisher": f.get("publisher"), "place": f.get("publisher-place"),
                "edition": f.get("edition"), "isbn": f.get("ISBN"), "volume": f.get("volume"),
                "issue": f.get("issue"), "pages": f.get("page"), "url": f.get("URL"),
                "version": f.get("version"), "thesis_type": f.get("genre"),
                "number": f.get("number"),
            })
        return itemtypes.DEFAULT_TYPE, {}

    def meta(self) -> dict:
        return {
            "title": self.title, "authors": self.authors, "year": self.year,
            "venue": self.venue, "doi": self.doi, "arxiv_id": self.arxiv_id,
            "abstract": self.abstract,
        }


def _year(value: str | None) -> int | None:
    match = _YEAR_RE.search(value or "")
    return int(match.group(1)) if match else None


def _doi(value: str | None) -> str | None:
    match = _DOI_RE.search(value or "")
    return match.group(1).rstrip(".,;").lower() if match else None


def _arxiv(*values: str | None) -> str | None:
    """An arXiv id from fields that hold one bare (eprint) or mention one
    explicitly (an arxiv.org URL, "arXiv:2401.12345")."""
    for value in values:
        if not value:
            continue
        match = _ARXIV_BARE.match(value) or _ARXIV_RE.search(value)
        if match:
            return match.group(1)
    return None


def _split_keywords(value: str) -> list[str]:
    parts = re.split(r"[;,]" if (";" in value or "," in value) else r"\s{2,}", value)
    return [p.strip() for p in parts if p.strip()]


# ---------------------------------------------------------------- BibTeX

_LATEX_ACCENTS = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b",
    "c": "\u0327", "k": "\u0328",
}
_LATEX_SYMBOLS = {
    "ss": "ß", "o": "ø", "O": "Ø", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ",
    "aa": "å", "AA": "Å", "l": "ł", "L": "Ł", "i": "ı", "&": "&", "%": "%",
    "_": "_", "#": "#", "$": "$",
}


def latex_to_text(value: str) -> str:
    """Enough LaTeX for titles and names: accents, a few symbols, dashes,
    and dropping braces and simple formatting commands."""
    import unicodedata

    def accent(match: re.Match) -> str:
        mark, letter = match.group(1), match.group(2)
        combining = _LATEX_ACCENTS.get(mark)
        if not combining:
            return letter
        return unicodedata.normalize("NFC", letter + combining)

    text = re.sub(r"\\([\"'`^~=.uvHck])\s*\{?\\?([A-Za-z])\}?", accent, value)
    text = re.sub(
        r"\\(ss|ae|AE|oe|OE|aa|AA|[oOlLi]|[&%_#$])(?![A-Za-z])\s?",
        lambda m: _LATEX_SYMBOLS[m.group(1)], text,
    )
    text = re.sub(r"\\(?:textit|textbf|emph|textsc|mathrm|text|url|mbox)\s*\{", "{", text)
    text = text.replace("---", "—").replace("--", "–").replace("~", " ")
    text = text.replace("\\", "").replace("{", "").replace("}", "")
    return " ".join(text.split())


def _bib_names(value: str) -> list[str]:
    names = []
    for raw in re.split(r"\s+and\s+", value.strip(), flags=re.IGNORECASE):
        raw = latex_to_text(raw)
        if not raw or raw.lower() == "others":
            continue
        if "," in raw:
            parts = [p.strip() for p in raw.split(",")]
            last, first = parts[0], parts[-1] if len(parts) > 1 else ""
            raw = f"{first} {last}".strip()
        names.append(raw)
    return names


def _read_bib_value(text: str, i: int, strings: dict[str, str]) -> tuple[str, int]:
    """One field value starting at ``i``: braced, quoted, a number, a
    @string macro, or ``#``-joined pieces of those."""
    pieces: list[str] = []
    n = len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        ch = text[i]
        if ch == "{":
            depth, start = 1, i + 1
            i += 1
            while i < n and depth:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                i += 1
            pieces.append(text[start:i - 1])
        elif ch == '"':
            depth, start = 0, i + 1
            i += 1
            while i < n and not (text[i] == '"' and depth == 0):
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                i += 1
            pieces.append(text[start:i])
            i += 1
        else:
            start = i
            while i < n and (text[i].isalnum() or text[i] in "_-:.+/"):
                i += 1
            word = text[start:i]
            pieces.append(strings.get(word.lower(), word))
            if start == i:
                i += 1
        while i < n and text[i].isspace():
            i += 1
        if i < n and text[i] == "#":
            i += 1
            continue
        break
    return "".join(pieces), i


def parse_bibtex(text: str) -> list[RefEntry]:
    strings: dict[str, str] = {
        m: m.capitalize() for m in
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    }
    entries: list[RefEntry] = []
    for match in re.finditer(r"@\s*([A-Za-z]+)\s*([{(])", text):
        kind = match.group(1).lower()
        i = match.end()
        if kind in ("comment", "preamble"):
            continue
        if kind == "string":
            name_end = text.find("=", i)
            if name_end < 0:
                continue
            name = text[i:name_end].strip().lower()
            value, _ = _read_bib_value(text, name_end + 1, strings)
            strings[name] = value
            continue
        close = "}" if match.group(2) == "{" else ")"
        comma = text.find(",", i)
        if comma < 0:
            continue
        fields: dict[str, str] = {}
        i = comma + 1
        n = len(text)
        while i < n:
            while i < n and (text[i].isspace() or text[i] == ","):
                i += 1
            if i >= n or text[i] == close or text[i] == "@":
                break
            eq = text.find("=", i)
            if eq < 0:
                break
            name = text[i:eq].strip().lower()
            if not re.fullmatch(r"[a-z0-9_\-:.+]+", name):
                break
            value, i = _read_bib_value(text, eq + 1, strings)
            fields[name] = value.strip()
        entries.append(_bib_entry(kind, fields))
        if len(entries) >= MAX_ENTRIES:
            break
    return entries


def _bib_entry(kind: str, f: dict[str, str]) -> RefEntry:
    item_type = itemtypes.BIBTEX_TYPES.get(kind, "other")
    venue_fields = {
        "article": ("journal", "journaltitle"),
        "conference": ("booktitle", "journal"),
        "chapter": ("booktitle",),
        "thesis": ("school", "institution"),
        "report": ("institution", "publisher"),
        "book": ("series",),
    }.get(item_type, ("journal", "journaltitle", "booktitle", "howpublished", "publisher"))
    venue = next((f[name] for name in venue_fields if f.get(name)), None)
    if not venue and f.get("archiveprefix", "").lower() == "arxiv":
        venue = "arXiv"
    keywords = latex_to_text(f.get("keywords", ""))
    tags = _split_keywords(keywords) if keywords else []
    if f.get("mendeley-tags"):
        tags += _split_keywords(f["mendeley-tags"])
    return RefEntry(
        title=latex_to_text(f.get("title", "")),
        authors=_bib_names(f.get("author", "") or f.get("editor", "")),
        year=_year(f.get("year") or f.get("date")),
        venue=latex_to_text(venue) if venue else None,
        doi=_doi(f.get("doi")) or _doi(f.get("url")),
        arxiv_id=_arxiv(
            f.get("eprint") if f.get("archiveprefix", "arxiv").lower() == "arxiv" else None,
            f.get("arxivid"), f.get("url"), f.get("journal"),
        ),
        abstract=latex_to_text(f["abstract"]) if f.get("abstract") else None,
        tags=tags,
        note=latex_to_text(f.get("annote") or f.get("annotation") or ""),
        entry_type=kind,
        fields=f,
        source_format="bibtex",
    )


# ---------------------------------------------------------------- RIS

_RIS_LINE = re.compile(r"^([A-Z][A-Z0-9])  -\s?(.*)$")


def parse_ris(text: str) -> list[RefEntry]:
    entries: list[RefEntry] = []
    current: dict[str, list[str]] | None = None
    last_tag = ""
    for line in text.splitlines():
        match = _RIS_LINE.match(line.rstrip())
        if not match:
            if current is not None and last_tag and line.strip():
                current[last_tag][-1] += " " + line.strip()
            continue
        tag, value = match.group(1), match.group(2).strip()
        if tag == "TY":
            current = {"TY": [value]}
            last_tag = "TY"
        elif tag == "ER":
            if current is not None:
                entries.append(_ris_entry(current))
                if len(entries) >= MAX_ENTRIES:
                    break
            current = None
        elif current is not None:
            current.setdefault(tag, []).append(value)
            last_tag = tag
    return entries


def _ris_entry(r: dict[str, list[str]]) -> RefEntry:
    def one(*tags: str) -> str:
        for tag in tags:
            if r.get(tag) and r[tag][0]:
                return r[tag][0]
        return ""

    authors = []
    for tag in ("AU", "A1", "A2"):
        for name in r.get(tag, []):
            if "," in name:
                last, first = (p.strip() for p in name.split(",", 1))
                name = f"{first} {last}".strip()
            if name:
                authors.append(name)
        if authors:
            break
    urls = " ".join(r.get("UR", []) + r.get("L1", []))
    return RefEntry(
        title=one("TI", "T1", "CT"),
        authors=authors,
        year=_year(one("PY", "Y1", "DA")),
        venue=one("T2", "JO", "JF", "JA", "BT", "PB") or None,
        doi=_doi(one("DO")) or _doi(urls),
        arxiv_id=_arxiv(urls, one("M1"), one("T2", "JO")),
        abstract=one("AB", "N2") or None,
        tags=[k for k in r.get("KW", []) if k],
        note="\n\n".join(n for n in r.get("N1", []) if n),
        entry_type=one("TY").lower(),
        fields={k: "; ".join(v) for k, v in r.items()},
        source_format="ris",
    )


# ---------------------------------------------------------------- CSL-JSON


def parse_csl_json(text: str) -> list[RefEntry]:
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("items") or [data]
    entries = []
    for item in data[:MAX_ENTRIES]:
        if not isinstance(item, dict):
            continue
        authors = []
        for person in item.get("author") or item.get("editor") or []:
            if not isinstance(person, dict):
                continue
            name = person.get("literal") or " ".join(
                p for p in (person.get("given"), person.get("family")) if p
            )
            if name:
                authors.append(name)
        issued = item.get("issued") or {}
        year = None
        if isinstance(issued, dict):
            parts = issued.get("date-parts") or [[None]]
            year = parts[0][0] if parts and parts[0] else None
            year = int(year) if str(year or "").isdigit() else _year(str(issued.get("raw", "")))
        keywords = item.get("keyword") or ""
        entries.append(RefEntry(
            title=str(item.get("title") or ""),
            authors=authors,
            year=year,
            venue=item.get("container-title") or item.get("publisher") or None,
            doi=_doi(item.get("DOI")),
            arxiv_id=_arxiv(item.get("URL"), item.get("number"), item.get("archive_location")),
            abstract=item.get("abstract") or None,
            tags=_split_keywords(keywords) if isinstance(keywords, str) and keywords else [],
            note=str(item.get("note") or ""),
            entry_type=str(item.get("type") or ""),
            fields={k: str(v) for k, v in item.items() if isinstance(v, (str, int))},
            source_format="csl-json",
        ))
    return entries


# ---------------------------------------------------------------- import


def detect_format(filename: str, text: str) -> str | None:
    name = filename.lower()
    if name.endswith((".bib", ".bibtex")):
        return "bibtex"
    if name.endswith((".ris", ".txt")) and re.search(r"^TY  -", text, re.M):
        return "ris"
    if name.endswith(".json"):
        return "csl-json"
    stripped = text.lstrip()
    if stripped.startswith(("[", "{")):
        return "csl-json"
    if re.search(r"^TY  -", text, re.M):
        return "ris"
    if re.search(r"@\s*[A-Za-z]+\s*[{(]", text):
        return "bibtex"
    return None


PARSERS = {"bibtex": parse_bibtex, "ris": parse_ris, "csl-json": parse_csl_json}


def parse_file(filename: str, raw: bytes) -> tuple[str, list[RefEntry]]:
    """Raises ValueError with a readable message when the file can't be read."""
    text = raw.decode("utf-8-sig", errors="replace")
    fmt = detect_format(filename, text)
    if fmt is None:
        raise ValueError("Not a BibTeX, RIS or CSL-JSON file")
    try:
        return fmt, PARSERS[fmt](text)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"Couldn't read this {fmt} file: {exc}") from exc


def file_entry(
    db: Session, library: Library, entry: RefEntry, user_id: int, source: str
) -> Paper | None:
    """File one entry as a metadata-only paper with its tags, type, fields
    and note. None when its DOI or arXiv id is already in the library."""
    paper = create_fileless(db, library, entry.meta(), source)
    if paper is None:
        return None
    if entry.tags:
        set_paper_tags(db, paper, entry.tags[:30])
    item_type, details = entry.typed()
    itemtypes.set_details(db, paper, item_type, details)
    if entry.note.strip():
        db.add(Note(user_id=user_id, paper_id=paper.id, content_md=entry.note.strip()))
    return paper


def import_entries(
    db: Session, library: Library, entries: list[RefEntry], user_id: int, source: str
) -> dict:
    """File entries into ``library`` as metadata-only papers. Returns
    counts: added, duplicates (already in the library or repeated in the
    file), skipped (no title or identifier)."""
    known_titles = {
        normalized_title(t) for t in db.scalars(select(Paper.title).where(
            Paper.library_id == library.id
        ))
    }
    known_titles.discard("")
    added = duplicates = skipped = 0
    added_ids: list[int] = []
    for entry in entries:
        if not entry.title and not entry.doi and not entry.arxiv_id:
            skipped += 1
            continue
        key = normalized_title(entry.title)
        if key and key in known_titles:
            duplicates += 1
            continue
        paper = file_entry(db, library, entry, user_id, source)
        if paper is None:
            duplicates += 1
            continue
        if key:
            known_titles.add(key)
        added += 1
        added_ids.append(paper.id)
        if added % 200 == 0:
            db.commit()
    db.commit()
    return {"added": added, "duplicates": duplicates, "skipped": skipped, "paper_ids": added_ids}
