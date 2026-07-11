"""Built-in paper discovery for project inboxes. arXiv is the first source;
anything else can post suggestions through the API instead."""

import logging
import xml.etree.ElementTree as ET

import httpx

logger = logging.getLogger(__name__)

ARXIV_API = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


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
