"""Local metadata extraction and optional Crossref enrichment."""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from pypdf import PdfReader

from .config import Settings

logger = logging.getLogger(__name__)

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>]+)", re.IGNORECASE)
ARXIV_RE = re.compile(r"\barXiv:\s*(\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)


@dataclass
class ExtractedMetadata:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    source: str = "scan"


def extract_local(pdf_path: Path) -> ExtractedMetadata:
    """Best-effort extraction from the PDF itself: document info + DOI/arXiv
    identifiers regex-matched from the first pages."""
    meta = ExtractedMetadata()
    try:
        reader = PdfReader(pdf_path)
    except Exception as exc:
        logger.warning("unreadable PDF %s: %s", pdf_path, exc)
        return meta

    info = reader.metadata
    if info:
        if info.title and info.title.strip():
            meta.title = info.title.strip()
        if info.author and info.author.strip():
            meta.authors = [a.strip() for a in re.split(r"[;,]| and ", info.author) if a.strip()]

    text = ""
    for page in reader.pages[:2]:
        try:
            text += page.extract_text() or ""
        except Exception:
            continue
    if match := DOI_RE.search(text):
        meta.doi = match.group(1).rstrip(".,;")
    if match := ARXIV_RE.search(text):
        meta.arxiv_id = match.group(1)
    return meta


def crossref_work(doi: str, timeout: float, *, enabled: bool) -> dict | None:
    """Fetch a Crossref work record; None on any failure.

    `enabled` is the admin's Crossref switch and is required, not defaulted:
    the switch is a privacy/air-gap promise, and every caller must honour it.
    """
    if not enabled:
        return None
    try:
        resp = httpx.get(
            f"https://api.crossref.org/works/{doi}",
            timeout=timeout,
            headers={"User-Agent": "researchshelf (https://github.com/aryan-pan/researchshelf)"},
        )
        resp.raise_for_status()
        message = resp.json().get("message")
        return message if isinstance(message, dict) else None
    except Exception as exc:
        logger.info("crossref lookup failed for %s: %s", doi, exc)
        return None


def enrich_from_crossref(meta: ExtractedMetadata, settings: Settings) -> ExtractedMetadata:
    """Fill in title/authors/year/venue from Crossref when we found a DOI.
    Failures are non-fatal — the scan keeps whatever we extracted locally."""
    if not settings.crossref_enabled or not meta.doi:
        return meta
    work = crossref_work(
        meta.doi, settings.crossref_timeout, enabled=settings.crossref_enabled
    )
    if work is None:
        return meta

    titles = work.get("title") or []
    if titles:
        meta.title = titles[0]
    authors = work.get("author") or []
    if authors:
        meta.authors = [
            " ".join(p for p in (a.get("given"), a.get("family")) if p) for a in authors
        ]
    issued = (work.get("issued") or {}).get("date-parts") or [[]]
    if issued[0]:
        meta.year = issued[0][0]
    containers = work.get("container-title") or []
    if containers:
        meta.venue = containers[0]
    if work.get("abstract"):
        meta.abstract = re.sub(r"<[^>]+>", "", work["abstract"]).strip()
    meta.source = "crossref"
    return meta
