"""Add papers by identifier: DOI, arXiv id, or a URL containing either.

Metadata comes from Crossref/arXiv, falling back to any publisher APIs the
admin has keyed (Elsevier, Springer, IEEE). The PDF comes from legal
open-access sources only — arXiv directly, otherwise Unpaywall's best OA
location. Paywalled papers resolve their metadata but report that no OA PDF
exists; the caller may keep them as fileless entries and attach the PDF
later (the browser connector covers capture where the user has
entitlements).
"""

import re

import httpx
from sqlalchemy.orm import Session

from . import itemtypes, publishers
from .config import Settings
from .discovery import ARXIV_API, parse_arxiv_atom
from .ingest import create_fileless, find_by_identifier, ingest_pdf
from .metadata import crossref_work
from .models import Library, Paper
from .server_settings import conf_value
from .settings_registry import default_value

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>?#]+)", re.IGNORECASE)
ARXIV_ID_RE = re.compile(r"\b(\d{4}\.\d{4,5})(?:v\d+)?\b")
MAX_PDF_BYTES = default_value("max_download_mb") * 1024 * 1024


class ResolveError(Exception):
    def __init__(self, message: str, status_code: int = 404) -> None:
        super().__init__(message)
        self.status_code = status_code


def parse_identifier(query: str) -> tuple[str | None, str | None]:
    """Extract (doi, arxiv_id) from raw input — a bare id, a prefixed id, or
    a doi.org/arxiv.org URL."""
    query = query.strip()
    doi_match = DOI_RE.search(query)
    doi = doi_match.group(1).rstrip(".,;") if doi_match else None
    arxiv_id = None
    if "arxiv" in query.lower() or not doi:
        arxiv_match = ARXIV_ID_RE.search(query)
        arxiv_id = arxiv_match.group(1) if arxiv_match else None
    if doi and doi.lower().startswith("10.48550/arxiv."):
        arxiv_id = arxiv_id or doi.split("arxiv.", 1)[-1]
        doi = None
    return doi, arxiv_id


def _arxiv_metadata(arxiv_id: str, timeout: float) -> dict | None:
    try:
        resp = httpx.get(ARXIV_API, params={"id_list": arxiv_id, "max_results": 1}, timeout=timeout)
        resp.raise_for_status()
        entries = parse_arxiv_atom(resp.text)
        return entries[0] if entries else None
    except Exception:
        return None


def _crossref_metadata(doi: str, timeout: float, enabled: bool = True) -> dict | None:
    work = crossref_work(doi, timeout, enabled=enabled)
    if work is None:
        return None
    issued = (work.get("issued") or {}).get("date-parts") or [[]]
    abstract = work.get("abstract") or ""
    return {
        "title": (work.get("title") or [""])[0],
        "authors": [
            " ".join(p for p in (a.get("given"), a.get("family")) if p)
            for a in work.get("author") or []
        ],
        "year": issued[0][0] if issued[0] else None,
        "venue": (work.get("container-title") or [None])[0],
        "doi": doi,
        "arxiv_id": None,
        "abstract": re.sub(r"<[^>]+>", "", abstract).strip() or None,
        "item_type": itemtypes.CROSSREF_TYPES.get(work.get("type") or "", "other"),
        "details": {
            "volume": work.get("volume"),
            "issue": work.get("issue"),
            "pages": work.get("page"),
            "publisher": work.get("publisher"),
            "isbn": (work.get("ISBN") or [None])[0],
            "edition": work.get("edition-number"),
        },
    }


def _apply_type(db: Session, paper, meta: dict, arxiv_id: str | None) -> None:
    item_type = meta.get("item_type") or ("preprint" if arxiv_id else None)
    if item_type or meta.get("details"):
        details = itemtypes.clean_fields(item_type or "article", meta.get("details") or {})
        itemtypes.set_details(db, paper, item_type, details)


def _unpaywall_pdf_url(doi: str, email: str, timeout: float) -> str | None:
    try:
        resp = httpx.get(
            f"https://api.unpaywall.org/v2/{doi}",
            params={"email": email or "researchshelf@example.org"},
            timeout=timeout,
        )
        resp.raise_for_status()
        location = resp.json().get("best_oa_location") or {}
        return location.get("url_for_pdf") or location.get("url")
    except Exception:
        return None


def _download_pdf(
    url: str, timeout: float = 60, max_bytes: int = MAX_PDF_BYTES
) -> bytes | None:
    try:
        with httpx.stream("GET", url, timeout=timeout, follow_redirects=True) as resp:
            resp.raise_for_status()
            chunks, total = [], 0
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
        content = b"".join(chunks)
        return content if content.startswith(b"%PDF") else None
    except Exception:
        return None


def open_access_pdf(
    doi: str | None, arxiv_id: str | None, settings: Settings, server_conf: dict[str, str]
) -> tuple[str | None, bytes | None]:
    """Find and download a legal open-access PDF (arXiv, else Unpaywall).
    Returns the URL tried and the bytes, either of which may be None; nothing
    is fetched when open-access downloads are off."""
    if not conf_value(server_conf, "open_access_download_enabled"):
        return None, None
    pdf_url = None
    if arxiv_id:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
    elif doi:
        contact_email = server_conf.get("contact_email", "")
        pdf_url = _unpaywall_pdf_url(doi, contact_email, settings.crossref_timeout)
    if not pdf_url:
        return None, None
    content = _download_pdf(
        pdf_url,
        timeout=conf_value(server_conf, "download_timeout"),
        max_bytes=conf_value(server_conf, "max_download_mb") * 1024 * 1024,
    )
    return pdf_url, content


def resolve_and_add(
    db: Session,
    library: Library,
    query: str,
    settings: Settings,
    server_conf: dict[str, str],
    allow_fileless: bool = False,
) -> Paper:
    doi, arxiv_id = parse_identifier(query)
    if not doi and not arxiv_id:
        raise ResolveError("Enter a DOI, an arXiv id, or a link containing one.", 422)
    if find_by_identifier(db, library.id, doi, arxiv_id):
        raise ResolveError("This paper is already in the library.", 409)

    meta = None
    if arxiv_id and conf_value(server_conf, "arxiv_metadata_enabled"):
        meta = _arxiv_metadata(arxiv_id, settings.crossref_timeout)
    if meta is None and doi:
        meta = _crossref_metadata(
            doi, settings.crossref_timeout, enabled=settings.crossref_enabled
        )
    from_publisher = False
    if meta is None and doi:
        meta = publishers.fetch_metadata(doi, server_conf, settings.crossref_timeout)
        from_publisher = meta is not None
    if meta is None:
        raise ResolveError("No metadata found for that identifier.")
    if doi and not from_publisher and not meta.get("abstract"):
        publisher_meta = publishers.fetch_metadata(
            doi, server_conf, settings.crossref_timeout
        )
        if publisher_meta and publisher_meta.get("abstract"):
            meta["abstract"] = publisher_meta["abstract"]

    downloads = conf_value(server_conf, "open_access_download_enabled")
    pdf_url, content = open_access_pdf(
        doi, arxiv_id or meta.get("arxiv_id"), settings, server_conf
    )
    if content is None:
        if not allow_fileless:
            if not downloads:
                raise ResolveError(
                    "Downloading open-access PDFs is turned off on this server. "
                    "Add the paper without a PDF and attach one, or upload it directly."
                )
            if pdf_url:
                raise ResolveError(f"Could not download a valid PDF from {pdf_url}.", 502)
            raise ResolveError(
                "No open-access PDF found for this paper. If you have access "
                "through your institution, capture it with the browser "
                "connector or upload the PDF directly — or add it without a "
                "PDF and attach one later."
            )
        meta.update({"doi": doi or meta.get("doi"), "arxiv_id": arxiv_id or meta.get("arxiv_id")})
        paper = create_fileless(db, library, meta, source="resolver")
        if paper is None:
            raise ResolveError("This paper is already in the library.", 409)
        _apply_type(db, paper, meta, paper.arxiv_id)
        db.commit()
        db.refresh(paper)
        return paper

    title_slug = re.sub(r"[^\w\- ]", "", meta.get("title") or "paper")[:80].strip() or "paper"
    paper = ingest_pdf(db, library, content, f"{title_slug}.pdf", settings)
    if paper is None:
        raise ResolveError("This paper is already in the library.", 409)

    paper.title = meta.get("title") or paper.title
    paper.authors = meta.get("authors") or paper.authors
    paper.year = meta.get("year") or paper.year
    paper.venue = meta.get("venue") or paper.venue
    paper.doi = doi or paper.doi
    paper.arxiv_id = arxiv_id or meta.get("arxiv_id") or paper.arxiv_id
    paper.abstract = meta.get("abstract") or paper.abstract
    paper.metadata_source = "resolver"
    _apply_type(db, paper, meta, paper.arxiv_id)
    db.commit()
    db.refresh(paper)
    return paper
