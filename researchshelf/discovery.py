"""Built-in paper discovery for project inboxes. arXiv is the first source;
anything else can post suggestions through the API instead."""

import logging
import xml.etree.ElementTree as ET

import httpx

logger = logging.getLogger(__name__)

ARXIV_API = "https://export.arxiv.org/api/query"
OPENALEX_API = "https://api.openalex.org/works"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


def fetch_openalex(
    keywords: list[str], email: str = "", max_results: int = 15, timeout: float = 15
) -> list[dict]:
    """Search OpenAlex for recent works matching the keywords. Failures
    return an empty list rather than raising."""
    if not keywords:
        return []
    params = {
        "search": " OR ".join(keywords),
        "sort": "publication_date:desc",
        "per-page": max_results,
    }
    if email:
        params["mailto"] = email
    try:
        resp = httpx.get(OPENALEX_API, params=params, timeout=timeout)
        resp.raise_for_status()
        return parse_openalex(resp.json())
    except Exception as exc:
        logger.warning("openalex search failed: %s", exc)
        return []


def parse_openalex(payload: dict) -> list[dict]:
    suggestions = []
    for work in payload.get("results", []):
        doi = (work.get("doi") or "").removeprefix("https://doi.org/") or None
        location = work.get("primary_location") or {}
        source = location.get("source") or {}
        landing = location.get("landing_page_url") or work.get("id")
        arxiv_id = None
        if landing and "arxiv.org/abs/" in landing:
            arxiv_id = landing.rsplit("/abs/", 1)[-1].split("v")[0]
        suggestions.append(
            {
                "title": work.get("title") or "",
                "authors": [
                    a.get("author", {}).get("display_name")
                    for a in work.get("authorships", [])[:6]
                    if a.get("author", {}).get("display_name")
                ],
                "year": work.get("publication_year"),
                "venue": source.get("display_name"),
                "doi": doi,
                "arxiv_id": arxiv_id,
                "abstract": _reconstruct_abstract(work.get("abstract_inverted_index")),
                "url": landing,
                "source": "openalex",
                "reason": "",
            }
        )
    return suggestions


def _reconstruct_abstract(inverted: dict | None, max_chars: int = 1200) -> str | None:
    if not inverted:
        return None
    positions: list[tuple[int, str]] = []
    for word, indexes in inverted.items():
        positions.extend((i, word) for i in indexes)
    text = " ".join(word for _, word in sorted(positions))
    return text[:max_chars] or None


def fetch_arxiv(keywords: list[str], max_results: int = 15, timeout: float = 15) -> list[dict]:
    """Search arXiv for recent papers matching any of the keywords. Returns
    suggestion dicts; failures return an empty list rather than raising."""
    if not keywords:
        return []
    query = " OR ".join(f'all:"{kw}"' for kw in keywords)
    try:
        resp = httpx.get(
            ARXIV_API,
            params={
                "search_query": query,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
                "max_results": max_results,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return parse_arxiv_atom(resp.text)
    except Exception as exc:
        logger.warning("arXiv search failed: %s", exc)
        return []


def parse_arxiv_atom(atom_xml: str) -> list[dict]:
    root = ET.fromstring(atom_xml)
    suggestions = []
    for entry in root.findall(f"{ATOM}entry"):
        entry_id = entry.findtext(f"{ATOM}id") or ""
        arxiv_id = entry_id.rsplit("/abs/", 1)[-1].split("v")[0] if "/abs/" in entry_id else None
        published = entry.findtext(f"{ATOM}published") or ""
        journal_ref = entry.findtext(f"{ARXIV_NS}journal_ref")
        doi = entry.findtext(f"{ARXIV_NS}doi")
        suggestions.append(
            {
                "title": " ".join((entry.findtext(f"{ATOM}title") or "").split()),
                "authors": [
                    name.text
                    for author in entry.findall(f"{ATOM}author")
                    if (name := author.find(f"{ATOM}name")) is not None and name.text
                ],
                "year": int(published[:4]) if published[:4].isdigit() else None,
                "venue": journal_ref or "arXiv",
                "doi": doi,
                "arxiv_id": arxiv_id,
                "abstract": " ".join((entry.findtext(f"{ATOM}summary") or "").split()) or None,
                "url": entry_id or None,
                "source": "arxiv",
                "reason": "",
            }
        )
    return suggestions
