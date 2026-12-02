"""Built-in paper discovery for project inboxes: arXiv and OpenAlex keyword
search, plus arbitrary RSS/Atom feeds (journal alerts, lab blogs). Anything
else can post suggestions through the API instead."""

import logging
import re
import xml.etree.ElementTree as ET

import httpx

logger = logging.getLogger(__name__)

ARXIV_API = "https://export.arxiv.org/api/query"
OPENALEX_API = "https://api.openalex.org/works"
PUBMED_SEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_SUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>?#]+)", re.IGNORECASE)
_ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def fetch_feed(url: str, timeout: float = 15) -> tuple[str, list[dict]]:
    """Fetch and parse an RSS/Atom feed. Failures return ('', [])."""
    try:
        resp = httpx.get(url, timeout=timeout, follow_redirects=True)
        resp.raise_for_status()
        return parse_feed(resp.text)
    except Exception as exc:
        logger.warning("feed fetch failed for %s: %s", url, exc)
        return "", []


def parse_feed(xml_text: str) -> tuple[str, list[dict]]:
    """(feed title, suggestion dicts) from RSS 2.0 or Atom."""
    root = ET.fromstring(xml_text)
    if root.tag == f"{ATOM}feed":
        feed_title = (root.findtext(f"{ATOM}title") or "").strip()
        items = [
            (
                entry.findtext(f"{ATOM}title") or "",
                next(
                    (link.get("href") for link in entry.findall(f"{ATOM}link")
                     if link.get("rel") in (None, "alternate")),
                    None,
                ),
                entry.findtext(f"{ATOM}published") or entry.findtext(f"{ATOM}updated") or "",
                entry.findtext(f"{ATOM}summary") or entry.findtext(f"{ATOM}content") or "",
                [a.findtext(f"{ATOM}name") or "" for a in entry.findall(f"{ATOM}author")],
            )
            for entry in root.findall(f"{ATOM}entry")
        ]
    else:  # RSS 2.0
        channel = root.find("channel")
        if channel is None:
            return "", []
        feed_title = (channel.findtext("title") or "").strip()
        dc = "{http://purl.org/dc/elements/1.1/}"
        items = [
            (
                item.findtext("title") or "",
                item.findtext("link") or item.findtext("guid"),
                item.findtext("pubDate") or item.findtext(f"{dc}date") or "",
                item.findtext("description") or "",
                [c.text or "" for c in item.findall(f"{dc}creator")],
            )
            for item in channel.findall("item")
        ]

    suggestions = []
    for title, link, date, summary, authors in items:
        title = " ".join(title.split())
        if not title:
            continue
        haystack = f"{link or ''} {summary}"
        doi_match = _DOI_RE.search(haystack)
        arxiv_match = _ARXIV_URL_RE.search(haystack)
        year_match = _YEAR_RE.search(date)
        abstract = " ".join(_TAG_RE.sub(" ", summary).split())[:1200] or None
        suggestions.append(
            {
                "title": title,
                "authors": [a for a in authors if a][:6],
                "year": int(year_match.group()) if year_match else None,
                "venue": feed_title or None,
                "doi": doi_match.group(1).rstrip(".,;") if doi_match else None,
                "arxiv_id": arxiv_match.group(1) if arxiv_match else None,
                "abstract": abstract,
                "url": link,
                "source": "feed",
                "reason": f"From feed: {feed_title}" if feed_title else "",
            }
        )
    return feed_title, suggestions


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
    for work in payload.get("results") or []:
        if not isinstance(work, dict):
            continue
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
                "authors": _openalex_authors(work.get("authorships")),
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


def _openalex_authors(authorships: list | None, limit: int = 6) -> list[str]:
    names = []
    for authorship in (authorships or [])[:limit]:
        author = (authorship or {}).get("author") or {}
        if name := author.get("display_name"):
            names.append(name)
    return names


def _reconstruct_abstract(inverted: dict | None, max_chars: int = 1200) -> str | None:
    if not inverted:
        return None
    positions: list[tuple[int, str]] = []
    for word, indexes in inverted.items():
        positions.extend((i, word) for i in indexes or [])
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


def fetch_pubmed(
    keywords: list[str], email: str = "", max_results: int = 15, timeout: float = 15
) -> list[dict]:
    """Search PubMed (NCBI E-utilities) for recent articles matching any of
    the keywords. Two requests: the search for ids, then their summaries.
    Failures return an empty list rather than raising."""
    if not keywords:
        return []
    common = {"db": "pubmed", "retmode": "json", "tool": "researchshelf"}
    if email:
        common["email"] = email
    try:
        found = httpx.get(
            PUBMED_SEARCH,
            params={
                **common,
                "term": " OR ".join(f'"{kw}"' for kw in keywords),
                "sort": "pub_date",
                "retmax": max_results,
            },
            timeout=timeout,
        )
        found.raise_for_status()
        ids = (found.json().get("esearchresult") or {}).get("idlist") or []
        if not ids:
            return []
        summary = httpx.get(
            PUBMED_SUMMARY, params={**common, "id": ",".join(ids)}, timeout=timeout
        )
        summary.raise_for_status()
        return parse_pubmed_summary(summary.json())
    except Exception as exc:
        logger.warning("PubMed search failed: %s", exc)
        return []


def parse_pubmed_summary(payload: dict) -> list[dict]:
    result = payload.get("result") or {}
    suggestions = []
    for uid in result.get("uids") or []:
        item = result.get(uid)
        if not isinstance(item, dict) or not item.get("title"):
            continue
        ids = {
            a.get("idtype"): a.get("value")
            for a in item.get("articleids") or []
            if isinstance(a, dict)
        }
        year = re.match(r"\d{4}", item.get("pubdate") or item.get("sortpubdate") or "")
        suggestions.append(
            {
                "title": " ".join(str(item["title"]).split()).rstrip("."),
                "authors": [
                    a["name"] for a in item.get("authors") or []
                    if isinstance(a, dict) and a.get("name")
                ][:6],
                "year": int(year.group()) if year else None,
                "venue": item.get("fulljournalname") or item.get("source") or "PubMed",
                "doi": ids.get("doi"),
                "arxiv_id": None,
                "abstract": None,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{uid}/",
                "source": "pubmed",
                "reason": "",
            }
        )
    return suggestions
