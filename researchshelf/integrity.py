"""Research integrity signals: retraction watch, preprint→published
detection, and external cited-by counts.

Retraction status comes from Crossref's `update-to` relationships (which
also carry the Retraction Watch dataset, distributed through Crossref).
Preprint→published detection searches Crossref by title for a
peer-reviewed match. Cited-by counts come from OpenAlex. All three fail
soft — a network error or an inconclusive match returns None/[] rather
than raising, and callers batch-commit so a single lookup failure never
loses the rest of a sweep.
"""

import logging
import re

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import openalex
from .metadata import crossref_work
from .models import (
    Paper,
    PaperCitationMetric,
    PaperPublishedUpdate,
    PaperRetraction,
    RetractionStatus,
    SuggestionStatus,
    utcnow,
)
from .notify import library_member_ids, notify
from .settings_registry import default_value

logger = logging.getLogger(__name__)

CROSSREF_SEARCH_API = "https://api.crossref.org/works"

# A Crossref title match below this Jaccard word-overlap is not trusted as
# the same paper — false positives would misattribute a DOI onto a paper.
# Admins tune it with the integrity_title_threshold setting.
TITLE_MATCH_THRESHOLD = default_value("integrity_title_threshold")
PEER_REVIEWED_TYPES = {"journal-article", "proceedings-article", "book-chapter"}

_WORD_RE = re.compile(r"[a-z0-9]+")


def check_retraction(doi: str, timeout: float = 15) -> dict | None:
    """Check a DOI against Crossref's retraction/update-to relationships.
    Returns {"retracted": bool, "source_url": str | None}, or None if the
    lookup failed (distinct from "not retracted")."""
    # Governed by research_integrity_enabled, not crossref_enabled: a retraction
    # warning is a safety signal, and turning off metadata enrichment for speed
    # must not silently stop telling people a paper was retracted.
    work = crossref_work(doi, timeout, enabled=True)
    if work is None:
        return None
    updates = work.get("update-to") or []
    notice = next(
        (
            u
            for u in updates
            if isinstance(u, dict) and (u.get("type") or "").lower() == "retraction"
        ),
        None,
    )
    if notice is None:
        return {"retracted": False, "source_url": None}
    notice_doi = notice.get("DOI")
    return {
        "retracted": True,
        "source_url": f"https://doi.org/{notice_doi}" if notice_doi else None,
    }


def crossref_title_search(title: str, timeout: float = 15) -> dict | None:
    """Search Crossref by bibliographic title; the top hit's raw work
    record, or None on failure or no results."""
    try:
        resp = httpx.get(
            CROSSREF_SEARCH_API,
            params={"query.bibliographic": title, "rows": 1},
            timeout=timeout,
            headers={"User-Agent": "researchshelf (https://github.com/aryan-pan/researchshelf)"},
        )
        resp.raise_for_status()
        items = (resp.json().get("message") or {}).get("items") or []
        return items[0] if items else None
    except Exception as exc:
        logger.info("crossref title search failed for %r: %s", title, exc)
        return None


def _words(title: str) -> set[str]:
    return set(_WORD_RE.findall(title.lower()))


def find_published_version(
    title: str, timeout: float = 15, threshold: float = TITLE_MATCH_THRESHOLD
) -> dict | None:
    """Best-effort: a Crossref work whose title strongly overlaps this
    paper's and whose type indicates peer review (not a posted preprint).
    None if the search failed or no confident match exists — conservative
    on purpose, never a fabricated DOI."""
    if not title.strip():
        return None
    candidate = crossref_title_search(title, timeout)
    if candidate is None:
        return None
    if (candidate.get("type") or "") not in PEER_REVIEWED_TYPES:
        return None
    titles = candidate.get("title") or []
    doi = candidate.get("DOI")
    if not titles or not doi:
        return None
    ours, theirs = _words(title), _words(titles[0] or "")
    if not ours or not theirs:
        return None
    overlap = len(ours & theirs) / len(ours | theirs)
    if overlap < threshold:
        return None
    containers = candidate.get("container-title") or []
    issued = (candidate.get("issued") or {}).get("date-parts") or [[]]
    return {
        "doi": doi,
        "venue": containers[0] if containers else None,
        "year": issued[0][0] if issued[0] else None,
    }


def openalex_work(
    doi: str | None, arxiv_id: str | None, email: str = "", timeout: float = 15,
    missing=None,
) -> dict | None:
    """Fetch a single OpenAlex work by DOI (direct id lookup) or by arXiv id
    (landing-page filter — OpenAlex doesn't index arXiv ids directly).
    ``missing`` when OpenAlex has no such work, None on failure."""
    if not doi and not arxiv_id:
        return None
    if doi:
        return openalex.get(f"/works/doi:{doi}", {}, timeout, missing=missing)
    payload = openalex.get("/works", {
        "filter": f"locations.landing_page_url:arxiv.org/abs/{arxiv_id}", "per-page": 1,
    }, timeout)
    if payload is None:
        return None
    results = payload.get("results") or []
    return results[0] if results else missing


def _from_local_copy(db: Session, doi: str) -> dict | None:
    """A retraction found in the local Retraction Watch copy, without asking
    Crossref (None when the copy is off or lists no retraction)."""
    from . import retractionwatch

    if not retractionwatch.enabled(db):
        return None
    notices = retractionwatch.notices_for(db, [doi]).get(doi.lower(), [])
    if retractionwatch.verdict(notices) != "retracted":
        return None
    latest = next(n for n in reversed(notices) if n["nature"] == "Retraction")
    return {"retracted": True, "source_url": latest["url"], "source": "retraction-watch"}


def sweep_retractions(
    db: Session, papers: list[Paper], timeout: float = 15, actor_id: int | None = None
) -> dict:
    """Check every paper with a DOI against Crossref's retraction data.
    Individual lookup failures are counted, not fatal."""
    checked = retracted = failed = 0
    existing = retractions_for(db, [p.id for p in papers])
    for paper in papers:
        if not paper.doi:
            continue
        result = _from_local_copy(db, paper.doi) or check_retraction(paper.doi, timeout)
        if result is None:
            failed += 1
            continue
        checked += 1
        row = existing.get(paper.id)
        if row is None:
            row = PaperRetraction(paper_id=paper.id)
            db.add(row)
            existing[paper.id] = row
        newly_retracted = result["retracted"] and row.status != RetractionStatus.retracted
        row.status = RetractionStatus.retracted if result["retracted"] else RetractionStatus.clear
        row.source = result.get("source", "crossref")
        row.source_url = result["source_url"]
        row.checked_at = utcnow()
        if newly_retracted:
            notify(
                db, library_member_ids(db, paper.library_id), "integrity",
                f"Marked as retracted: {paper.title}",
                "Crossref lists a retraction notice. Verify before citing it.",
                f"/papers/{paper.id}",
                key=f"retraction:{paper.id}", actor_id=actor_id,
            )
        if result["retracted"]:
            retracted += 1
    db.commit()
    return {"checked": checked, "retracted": retracted, "failed": failed}


def sweep_published_updates(
    db: Session,
    papers: list[Paper],
    timeout: float = 15,
    threshold: float = TITLE_MATCH_THRESHOLD,
    actor_id: int | None = None,
) -> dict:
    """Look for a peer-reviewed version of every DOI-less arXiv paper.
    Papers whose suggestion was already accepted or dismissed are left
    alone — respecting a prior user decision rather than re-nagging."""
    checked = found = no_match = 0
    existing = {
        u.paper_id: u
        for u in db.scalars(
            select(PaperPublishedUpdate).where(
                PaperPublishedUpdate.paper_id.in_([p.id for p in papers])
            )
        )
    }
    for paper in papers:
        if not paper.arxiv_id or paper.doi:
            continue
        prior = existing.get(paper.id)
        if prior is not None and prior.status != SuggestionStatus.pending:
            continue
        checked += 1
        match = find_published_version(paper.title, timeout, threshold)
        if match is None:
            no_match += 1
            continue
        found += 1
        is_new = prior is None or prior.doi != match["doi"]
        row = prior or PaperPublishedUpdate(paper_id=paper.id)
        row.doi = match["doi"]
        row.venue = match["venue"]
        row.year = match["year"]
        row.source = "crossref"
        row.status = SuggestionStatus.pending
        row.checked_at = utcnow()
        db.add(row)
        existing[paper.id] = row
        if is_new:
            venue = f" in {match['venue']}" if match.get("venue") else ""
            notify(
                db, library_member_ids(db, paper.library_id), "integrity",
                f"Published version found: {paper.title}",
                f"A peer-reviewed version appeared{venue}. Review it on the paper page.",
                f"/papers/{paper.id}",
                key=f"published:{paper.id}", actor_id=actor_id,
            )
    db.commit()
    return {"checked": checked, "found": found, "no_match": no_match}


def refresh_citation_metrics(
    db: Session, papers: list[Paper], email: str = "", timeout: float = 15
) -> dict:
    """Refresh OpenAlex cited-by counts for papers with a DOI or arXiv id,
    caching the rest of each OpenAlex record (FWCI, percentile) as well."""
    from . import scholarly

    checked = updated = failed = 0
    existing = citation_metrics_for(db, [p.id for p in papers])
    for paper in papers:
        if not paper.doi and not paper.arxiv_id:
            continue
        checked += 1
        work = openalex_work(paper.doi, paper.arxiv_id, email, timeout)
        if work is not None:
            scholarly.store_openalex_work(db, paper.doi, paper.arxiv_id, work)
        count = work.get("cited_by_count") if work is not None else None
        if not isinstance(count, int):
            failed += 1
            continue
        row = existing.get(paper.id)
        if row is None:
            row = PaperCitationMetric(paper_id=paper.id)
            db.add(row)
            existing[paper.id] = row
        row.cited_by_count = count
        row.source = "openalex"
        row.checked_at = utcnow()
        updated += 1
    db.commit()
    return {"checked": checked, "updated": updated, "failed": failed}


def retractions_for(db: Session, paper_ids: list[int]) -> dict[int, PaperRetraction]:
    if not paper_ids:
        return {}
    return {
        r.paper_id: r
        for r in db.scalars(
            select(PaperRetraction).where(PaperRetraction.paper_id.in_(paper_ids))
        )
    }


def retracted_ids(db: Session, paper_ids: list[int]) -> set[int]:
    return {pid for pid, row in retractions_for(db, paper_ids).items()
            if row.status == RetractionStatus.retracted}


def citation_metrics_for(db: Session, paper_ids: list[int]) -> dict[int, PaperCitationMetric]:
    if not paper_ids:
        return {}
    return {
        m.paper_id: m
        for m in db.scalars(
            select(PaperCitationMetric).where(PaperCitationMetric.paper_id.in_(paper_ids))
        )
    }


def published_update_for(db: Session, paper_id: int) -> PaperPublishedUpdate | None:
    return db.scalar(
        select(PaperPublishedUpdate).where(PaperPublishedUpdate.paper_id == paper_id)
    )
