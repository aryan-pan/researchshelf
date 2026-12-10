"""Item types beyond journal articles: books, chapters, theses, reports,
datasets, software, web pages, talks.

Every entry is still a ``Paper`` row; its type and the fields only some
types have live in ``paper_details`` (one row per paper, created the first
time a paper gets a type or an extra field). A paper without a row is a
journal article, so libraries from before item types export exactly as
they did. Citekeys never depend on the type.

This module is the one table of what each type is called and which fields
it has, and how each maps to BibTeX, CSL-JSON and RIS — and from the types
those formats, Zotero and Crossref use.
"""

import json
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Paper, PaperDetail

DEFAULT_TYPE = "article"


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    placeholder: str = ""


FIELDS: dict[str, FieldSpec] = {f.key: f for f in (
    FieldSpec("url", "URL", "https://…"),
    FieldSpec("volume", "Volume"),
    FieldSpec("issue", "Issue"),
    FieldSpec("pages", "Pages", "e.g. 101–117"),
    FieldSpec("publisher", "Publisher"),
    FieldSpec("place", "Place", "City of publication"),
    FieldSpec("edition", "Edition"),
    FieldSpec("isbn", "ISBN"),
    FieldSpec("editors", "Editors", "Separate names with ;"),
    FieldSpec("thesis_type", "Degree", "PhD, Master's…"),
    FieldSpec("number", "Number", "Report or series number"),
    FieldSpec("version", "Version"),
    FieldSpec("accessed", "Accessed", "YYYY-MM-DD"),
)}


@dataclass(frozen=True)
class ItemType:
    id: str
    label: str
    venue_label: str
    fields: tuple[str, ...]
    bibtex: str
    csl: str
    ris: str
    note: str = ""  # BibTeX `note` for @misc kinds that have no entry type


TYPES: dict[str, ItemType] = {t.id: t for t in (
    ItemType("article", "Journal article", "Journal",
             ("volume", "issue", "pages", "url"), "article", "article-journal", "JOUR"),
    ItemType("conference", "Conference paper", "Conference / proceedings",
             ("pages", "publisher", "place", "url"), "inproceedings", "paper-conference",
             "CPAPER"),
    ItemType("preprint", "Preprint", "Repository",
             ("version", "url"), "misc", "article", "JOUR", "Preprint"),
    ItemType("book", "Book", "Series",
             ("publisher", "place", "edition", "isbn", "url"),
             "book", "book", "BOOK"),
    ItemType("chapter", "Book chapter", "Book title",
             ("editors", "publisher", "place", "pages", "edition", "isbn", "url"),
             "incollection", "chapter", "CHAP"),
    ItemType("thesis", "Thesis", "University",
             ("thesis_type", "place", "url"), "phdthesis", "thesis", "THES"),
    ItemType("report", "Report", "Institution",
             ("number", "publisher", "place", "url"), "techreport", "report", "RPRT"),
    ItemType("dataset", "Dataset", "Repository",
             ("version", "publisher", "url", "accessed"), "misc", "dataset", "DATA", "Dataset"),
    ItemType("software", "Software", "Repository or platform",
             ("version", "publisher", "url", "accessed"), "misc", "software", "COMP",
             "Software"),
    ItemType("webpage", "Web page", "Website",
             ("url", "accessed"), "misc", "webpage", "ELEC"),
    ItemType("talk", "Talk or presentation", "Event",
             ("place", "url"), "misc", "speech", "SLIDE", "Presentation"),
    ItemType("other", "Other", "Published in",
             ("publisher", "place", "url"), "misc", "document", "GEN"),
)}


def clean_fields(item_type: str, values: dict) -> dict[str, str]:
    """Known fields only, as trimmed strings; empty values dropped."""
    out = {}
    for key, value in (values or {}).items():
        if key in FIELDS and value is not None:
            text = str(value).strip()
            if text:
                out[key] = text[:1000]
    return out


_ISBN_SEPARATORS = re.compile(r"[\s\-\u2010\u2011]")


def normalize_isbn(value: str) -> str:
    """A typed ISBN-10 or ISBN-13 as compact digits, a final ISBN-10 ``x``
    upper-cased. Raises ValueError with a message a person can act on."""
    text = _ISBN_SEPARATORS.sub("", value).upper()
    if re.fullmatch(r"\d{9}[\dX]", text):
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(text))
        if total % 11:
            raise ValueError("That ISBN-10's check digit doesn't match. Check for a typo.")
        return text
    if re.fullmatch(r"\d{13}", text):
        if not text.startswith(("978", "979")):
            raise ValueError("An ISBN-13 starts with 978 or 979.")
        total = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(text[:12]))
        if (10 - total % 10) % 10 != int(text[12]):
            raise ValueError("That ISBN-13's check digit doesn't match. Check for a typo.")
        return text
    raise ValueError(
        "An ISBN has 10 digits (the last may be X) or 13 digits; spaces and hyphens are fine."
    )


def check_typed_fields(fields: dict | None, current: dict | None = None) -> dict | None:
    """Validate and normalize fields a person typed (a manual create or edit).
    Only a changed value is checked, so an imported value that doesn't meet
    the rules (two ISBNs from Zotero, say) still saves through unrelated
    edits; an empty value clears as before. Raises ValueError naming the
    problem; nothing should be saved then."""
    if not fields or fields.get("isbn") is None:
        return fields
    text = str(fields["isbn"]).strip()
    if not text or text == str((current or {}).get("isbn", "")).strip():
        return fields
    return {**fields, "isbn": normalize_isbn(text)}


def field_error(field: str, message: str) -> list[dict]:
    """A 422 detail in FastAPI's shape, so the web client shows it on the field."""
    return [{"loc": ["body", "details", field], "msg": message, "type": "value_error"}]


# ---------------------------------------------------------------- storage


def details_for(db: Session, paper_ids) -> dict[int, PaperDetail]:
    ids = list(paper_ids)
    if not ids:
        return {}
    return {
        d.paper_id: d
        for d in db.scalars(select(PaperDetail).where(PaperDetail.paper_id.in_(ids)))
    }


def type_and_fields(detail: PaperDetail | None) -> tuple[str, dict[str, str]]:
    if detail is None:
        return DEFAULT_TYPE, {}
    try:
        fields = json.loads(detail.fields_json or "{}")
    except ValueError:
        fields = {}
    item_type = detail.item_type if detail.item_type in TYPES else DEFAULT_TYPE
    return item_type, fields if isinstance(fields, dict) else {}


def set_details(
    db: Session,
    paper: Paper,
    item_type: str | None = None,
    fields: dict | None = None,
    replace: bool = False,
) -> None:
    """Set a paper's type and/or merge fields (``replace`` swaps the whole
    field set; an empty value removes a field). Creates the row only when
    there is something to store."""
    detail = db.scalar(select(PaperDetail).where(PaperDetail.paper_id == paper.id))
    current_type, current = type_and_fields(detail)
    new_type = item_type if item_type in TYPES else current_type
    merged = {} if replace else dict(current)
    for key, value in (fields or {}).items():
        if key not in FIELDS:
            continue
        text = "" if value is None else str(value).strip()
        if text:
            merged[key] = text[:1000]
        else:
            merged.pop(key, None)
    if detail is None:
        if new_type == DEFAULT_TYPE and not merged:
            return
        detail = PaperDetail(paper_id=paper.id)
        db.add(detail)
    detail.item_type = new_type
    detail.fields_json = json.dumps(merged, ensure_ascii=False)


def decorate(out, detail: PaperDetail | None) -> None:
    """Fill ``item_type`` and ``details`` on a PaperOut-like model."""
    out.item_type, out.details = type_and_fields(detail)


def details_by_paper(papers: list[Paper]) -> dict[int, PaperDetail]:
    """Bulk-load details for papers attached to a session (export paths
    receive papers without a session handle)."""
    from sqlalchemy.orm import object_session

    if not papers:
        return {}
    db = object_session(papers[0])
    return details_for(db, [p.id for p in papers]) if db is not None else {}


# ---------------------------------------------------------------- mapping in

BIBTEX_TYPES = {
    "article": "article", "inproceedings": "conference", "conference": "conference",
    "proceedings": "book", "book": "book", "inbook": "chapter", "incollection": "chapter",
    "booklet": "book", "phdthesis": "thesis", "mastersthesis": "thesis", "thesis": "thesis",
    "techreport": "report", "report": "report", "dataset": "dataset", "data": "dataset",
    "software": "software", "online": "webpage", "electronic": "webpage", "www": "webpage",
    "misc": "other", "unpublished": "other", "manual": "report", "patent": "other",
}
RIS_TYPES = {
    "jour": "article", "jfull": "article", "mgzn": "article", "news": "article",
    "conf": "conference", "cpaper": "conference", "book": "book", "ebook": "book",
    "edbook": "book", "chap": "chapter", "echap": "chapter", "thes": "thesis",
    "rprt": "report", "data": "dataset", "comp": "software", "elec": "webpage",
    "web": "webpage", "slide": "talk", "pres": "talk", "gen": "other",
}
CSL_TYPES = {
    "article-journal": "article", "article-magazine": "article",
    "article-newspaper": "article", "paper-conference": "conference",
    "article": "preprint", "book": "book", "chapter": "chapter", "thesis": "thesis",
    "report": "report", "dataset": "dataset", "software": "software",
    "webpage": "webpage", "post-weblog": "webpage", "speech": "talk",
    "document": "other", "manuscript": "other",
}
ZOTERO_TYPES = {
    "journalArticle": "article", "magazineArticle": "article",
    "newspaperArticle": "article", "conferencePaper": "conference",
    "preprint": "preprint", "book": "book", "bookSection": "chapter",
    "thesis": "thesis", "report": "report", "dataset": "dataset",
    "computerProgram": "software", "webpage": "webpage", "blogPost": "webpage",
    "presentation": "talk", "document": "other", "manuscript": "other",
}
CROSSREF_TYPES = {
    "journal-article": "article", "proceedings-article": "conference",
    "posted-content": "preprint", "book": "book", "monograph": "book",
    "edited-book": "book", "reference-book": "book", "book-chapter": "chapter",
    "book-section": "chapter", "book-part": "chapter", "dissertation": "thesis",
    "report": "report", "dataset": "dataset", "standard": "report",
}

# Field names in other formats → our field keys.
BIBTEX_FIELDS = {
    "url": "url", "volume": "volume", "number": "issue", "pages": "pages",
    "publisher": "publisher", "address": "place", "location": "place",
    "edition": "edition", "isbn": "isbn", "editor": "editors",
    "type": "thesis_type", "version": "version", "urldate": "accessed",
}
ZOTERO_FIELDS = {
    "url": "url", "volume": "volume", "issue": "issue", "pages": "pages",
    "publisher": "publisher", "place": "place", "edition": "edition", "ISBN": "isbn",
    "thesisType": "thesis_type", "reportNumber": "number",
    "versionNumber": "version", "accessDate": "accessed", "university": "publisher",
    "institution": "publisher", "numPages": None,
}


def from_bibtex(entry_type: str, raw: dict[str, str]) -> tuple[str, dict[str, str]]:
    from .refimport import _bib_names, latex_to_text

    item_type = BIBTEX_TYPES.get(entry_type.lower(), "other")
    if item_type == "other" and raw.get("eprint"):
        item_type = "preprint"
    fields: dict[str, str] = {}
    for name, key in BIBTEX_FIELDS.items():
        value = raw.get(name)
        if not value:
            continue
        if name == "editor":
            fields[key] = "; ".join(_bib_names(value))
        elif name == "number" and item_type == "report":
            fields["number"] = latex_to_text(value)
        else:
            fields.setdefault(key, latex_to_text(value))
    if entry_type.lower() == "mastersthesis" and "thesis_type" not in fields:
        fields["thesis_type"] = "Master's thesis"
    if entry_type.lower() == "phdthesis" and "thesis_type" not in fields:
        fields["thesis_type"] = "PhD thesis"
    return item_type, fields


def from_zotero(type_name: str, raw: dict[str, str]) -> tuple[str, dict[str, str]]:
    item_type = ZOTERO_TYPES.get(type_name, "other" if type_name else DEFAULT_TYPE)
    fields = {}
    for name, key in ZOTERO_FIELDS.items():
        if key and raw.get(name):
            fields.setdefault(key, raw[name].strip())
    if raw.get("accessDate"):
        fields["accessed"] = raw["accessDate"][:10]
    return item_type, fields


# ---------------------------------------------------------------- mapping out


def bibtex_entry(item_type: str, fields: dict[str, str], venue: str | None) -> tuple[str, dict]:
    """The BibTeX entry type and the type-specific fields (venue placed in
    the field that type uses)."""
    spec = TYPES.get(item_type, TYPES[DEFAULT_TYPE])
    entry = spec.bibtex
    out: dict[str, str] = {}
    venue = venue or ""
    if item_type == "article":
        out["journal"] = venue
        out["volume"] = fields.get("volume", "")
        out["number"] = fields.get("issue", "")
    elif item_type in ("conference", "chapter"):
        out["booktitle"] = venue
    elif item_type == "thesis":
        out["school"] = venue
        degree = fields.get("thesis_type", "").lower()
        if degree and "phd" not in degree and "doctor" not in degree:
            entry = "mastersthesis"
    elif item_type == "report":
        out["institution"] = venue
        out["number"] = fields.get("number", "")
    elif item_type == "book":
        out["series"] = venue
    else:
        out["howpublished"] = venue
    if fields.get("editors"):
        out["editor"] = " and ".join(n.strip() for n in fields["editors"].split(";") if n.strip())
    for key, bib in (("publisher", "publisher"), ("place", "address"), ("edition", "edition"),
                     ("isbn", "isbn"), ("pages", "pages"), ("version", "version"),
                     ("url", "url"), ("accessed", "urldate")):
        if fields.get(key):
            out[bib] = fields[key]
    if spec.note:
        out["note"] = spec.note
    return entry, {k: v for k, v in out.items() if v}


def csl_fields(item_type: str, fields: dict[str, str], venue: str | None) -> dict:
    spec = TYPES.get(item_type, TYPES[DEFAULT_TYPE])
    out: dict = {"type": spec.csl}
    if venue:
        if item_type in ("thesis", "report"):
            out["publisher"] = venue
        elif item_type == "talk":
            out["event-title"] = venue
        elif item_type == "book":
            out["collection-title"] = venue
        else:
            out["container-title"] = venue
    simple = {"volume": "volume", "issue": "issue", "pages": "page", "edition": "edition",
              "isbn": "ISBN", "version": "version", "url": "URL", "place": "publisher-place",
              "thesis_type": "genre", "number": "number"}
    for key, csl in simple.items():
        if fields.get(key):
            out.setdefault(csl, fields[key])
    if fields.get("publisher"):
        out.setdefault("publisher", fields["publisher"])
    if fields.get("editors"):
        out["editor"] = [_csl_name(n) for n in fields["editors"].split(";") if n.strip()]
    if fields.get("accessed"):
        parts = [int(p) for p in fields["accessed"].split("-")[:3] if p.isdigit()]
        if parts:
            out["accessed"] = {"date-parts": [parts]}
    return out


def _csl_name(name: str) -> dict:
    parts = name.strip().split()
    if len(parts) >= 2:
        return {"family": parts[-1], "given": " ".join(parts[:-1])}
    return {"family": name.strip()}


def ris_lines(item_type: str, fields: dict[str, str], venue: str | None) -> tuple[str, list[str]]:
    spec = TYPES.get(item_type, TYPES[DEFAULT_TYPE])
    lines = []
    if venue:
        tag = {"article": "JO", "book": "T3", "thesis": "PB", "report": "PB"}.get(item_type, "T2")
        lines.append(f"{tag}  - {venue}")
    for key, tag in (("volume", "VL"), ("issue", "IS"), ("publisher", "PB"), ("place", "CY"),
                     ("edition", "ET"), ("isbn", "SN"), ("number", "VL"), ("version", "ET"),
                     ("url", "UR"), ("accessed", "Y2"), ("thesis_type", "M3")):
        if fields.get(key):
            lines.append(f"{tag}  - {fields[key]}")
    if fields.get("pages"):
        start, _, end = fields["pages"].replace("–", "-").partition("-")
        lines.append(f"SP  - {start.strip()}")
        if end.strip():
            lines.append(f"EP  - {end.strip()}")
    for name in (fields.get("editors") or "").split(";"):
        if name.strip():
            lines.append(f"A2  - {name.strip()}")
    return spec.ris, lines


def schema() -> list[dict]:
    """What the UI needs to render a type picker and its fields."""
    return [
        {
            "id": t.id, "label": t.label, "venue_label": t.venue_label,
            "fields": [
                {"key": k, "label": FIELDS[k].label, "placeholder": FIELDS[k].placeholder}
                for k in t.fields
            ],
        }
        for t in TYPES.values()
    ]
