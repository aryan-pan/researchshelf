"""Optional publisher metadata providers, keyed by admin-supplied API keys.

These are metadata/abstract services (the resolver's fallback when Crossref
comes up short) — publisher APIs do not serve subscription PDFs, so PDF
capture stays with the browser connector or direct upload. Each provider
fails soft: no key, network error, or unknown DOI simply yields None.
"""

import logging

import httpx

logger = logging.getLogger(__name__)

ELSEVIER_API = "https://api.elsevier.com/content/abstract/doi/"
SPRINGER_API = "https://api.springernature.com/meta/v2/json"
IEEE_API = "https://ieeexploreapi.ieee.org/api/v1/search/articles"


def fetch_metadata(doi: str, keys: dict[str, str], timeout: float = 15) -> dict | None:
    """Try each configured publisher for the DOI; first hit wins."""
    providers = [
        (keys.get("elsevier_api_key"), _elsevier),
        (keys.get("springer_api_key"), _springer),
        (keys.get("ieee_api_key"), _ieee),
    ]
    for key, provider in providers:
        if not key:
            continue
        try:
            meta = provider(doi, key, timeout)
        except Exception as exc:
            logger.info("%s lookup failed for %s: %s", provider.__name__, doi, exc)
            continue
        if meta and meta.get("title"):
            return meta
    return None


def _year(date: str | None) -> int | None:
    return int(date[:4]) if date and date[:4].isdigit() else None


def _elsevier(doi: str, key: str, timeout: float) -> dict | None:
    resp = httpx.get(
        ELSEVIER_API + doi,
        headers={"X-ELS-APIKey": key, "Accept": "application/json"},
        timeout=timeout,
    )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    core = resp.json()["abstracts-retrieval-response"]["coredata"]
    creators = core.get("dc:creator") or []
    if isinstance(creators, dict):
        creators = [creators]
    return {
        "title": core.get("dc:title") or "",
        "authors": [c.get("$", "") for c in creators if c.get("$")],
        "year": _year(core.get("prism:coverDate")),
        "venue": core.get("prism:publicationName"),
        "doi": doi,
        "arxiv_id": None,
        "abstract": (core.get("dc:description") or "").strip() or None,
    }


def _springer(doi: str, key: str, timeout: float) -> dict | None:
    resp = httpx.get(
        SPRINGER_API, params={"q": f"doi:{doi}", "api_key": key}, timeout=timeout
    )
    resp.raise_for_status()
    records = resp.json().get("records") or []
    if not records:
        return None
    rec = records[0]
    return {
        "title": rec.get("title") or "",
        "authors": [c.get("creator", "") for c in rec.get("creators") or [] if c.get("creator")],
        "year": _year(rec.get("publicationDate")),
        "venue": rec.get("publicationName"),
        "doi": doi,
        "arxiv_id": None,
        "abstract": (rec.get("abstract") or "").strip() or None,
    }


def _ieee(doi: str, key: str, timeout: float) -> dict | None:
    resp = httpx.get(IEEE_API, params={"doi": doi, "apikey": key}, timeout=timeout)
    resp.raise_for_status()
    articles = resp.json().get("articles") or []
    if not articles:
        return None
    art = articles[0]
    authors = (art.get("authors") or {}).get("authors") or []
    return {
        "title": art.get("title") or "",
        "authors": [a.get("full_name", "") for a in authors if a.get("full_name")],
        "year": _year(str(art.get("publication_year") or "")),
        "venue": art.get("publication_title"),
        "doi": doi,
        "arxiv_id": None,
        "abstract": (art.get("abstract") or "").strip() or None,
    }
