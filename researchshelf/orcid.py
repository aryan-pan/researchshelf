"""ORCID: a member's own publications from their public ORCID record
(pub.orcid.org, no sign-in), filed into a library as metadata-only papers
tagged ``my-publications``, and a publication list (CV) built from them in
any citation style. Fail-soft: an unreachable ORCID imports nothing."""

import logging
import re

import httpx

from .refimport import RefEntry

logger = logging.getLogger(__name__)

API = "https://pub.orcid.org/v3.0"
TAG = "my-publications"
MAX_WORKS = 500
_ID = re.compile(r"(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])")

# ORCID work types → the item types refimport understands.
_TYPES = {
    "journal-article": "article", "conference-paper": "inproceedings", "book": "book",
    "book-chapter": "incollection", "dissertation-thesis": "phdthesis",
    "dissertation": "phdthesis", "preprint": "misc", "report": "techreport",
    "data-set": "misc", "software": "misc",
}


def normalize(raw: str) -> str | None:
    """A valid ORCID iD as 0000-0000-0000-000X (from a bare id or an
    orcid.org link), or None when the checksum (ISO 7064 11,2) fails."""
    match = _ID.search(raw or "")
    if not match:
        return None
    digits = "".join(match.groups()).upper()
    total = 0
    for ch in digits[:-1]:
        total = (total + int(ch)) * 2
    check = (12 - total % 11) % 11
    if digits[-1] != ("X" if check == 10 else str(check)):
        return None
    return "-".join(digits[i:i + 4] for i in range(0, 16, 4))


def _get_json(path: str, timeout: float) -> dict | None:
    try:
        resp = httpx.get(f"{API}/{path}", headers={"Accept": "application/json"},
                         timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.info("ORCID %s failed: %s", path, exc)
        return None


def _value(node: dict | None, *keys: str) -> str:
    for key in keys:
        node = (node or {}).get(key)
    return (node or "") if isinstance(node, str) else ""


def parse_works(payload: dict | None) -> list[RefEntry]:
    """The record's works, one per group (ORCID groups duplicates of a work
    from different sources; the first summary is the preferred one)."""
    entries = []
    for group in (payload or {}).get("group") or []:
        summaries = group.get("work-summary") or []
        if not summaries:
            continue
        work = summaries[0]
        ids = {}
        for ext in ((work.get("external-ids") or {}).get("external-id") or []):
            if ext.get("external-id-relationship") in (None, "self"):
                ids.setdefault(ext.get("external-id-type"), ext.get("external-id-value") or "")
        year = _value(work, "publication-date", "year", "value")
        arxiv = ids.get("arxiv", "").removeprefix("arXiv:").strip() or None
        entries.append(RefEntry(
            title=_value(work, "title", "title", "value").strip(),
            year=int(year) if year.isdigit() else None,
            venue=_value(work, "journal-title", "value") or None,
            doi=(ids.get("doi") or "").strip().lower() or None,
            arxiv_id=arxiv,
            tags=[TAG],
            entry_type=_TYPES.get(work.get("type") or "", "misc"),
            source_format="bibtex",
        ))
    return [e for e in entries if e.title or e.doi][:MAX_WORKS]


def person_name(payload: dict | None) -> str:
    name = (payload or {}).get("name") or {}
    credit = _value(name, "credit-name", "value")
    if credit:
        return credit
    return " ".join(x for x in (_value(name, "given-names", "value"),
                                _value(name, "family-name", "value")) if x)


def fetch(orcid: str, timeout: float = 20) -> tuple[str, list[RefEntry]] | None:
    """(the person's name, their works), or None when ORCID can't be read."""
    works = _get_json(f"{orcid}/works", timeout)
    if works is None:
        return None
    return person_name(_get_json(f"{orcid}/person", timeout)), parse_works(works)
