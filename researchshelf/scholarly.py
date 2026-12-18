"""The open scholarly data cache: small slices of OpenAlex and Semantic
Scholar records for a work, stored once per identifier and shared by every
library (they hold public data only).

- OpenAlex: cited-by count, field-weighted citation impact (FWCI), the
  citation percentile among similar works, open-access link, topic, and
  OpenAlex's own retraction flag.
- Semantic Scholar: the one-sentence TL;DR and influential-citation count.

Records are refreshed when older than their time to live, by a job (never
in a request). Which sources may be asked follows the privacy settings.
"""

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import integrity, semscholar
from .deps import accessible_library_ids
from .models import Paper, PaperReference, ScholarlyRecord, User, utcnow
from .server_settings import get_bool

TTL = {"openalex": timedelta(days=14), "s2": timedelta(days=30)}
MISS_TTL = timedelta(days=7)
S2_FIELDS = "tldr,citationCount,influentialCitationCount"
_NO_SUCH_WORK = object()


def ident(doi: str | None, arxiv_id: str | None) -> str | None:
    if doi:
        return f"doi:{doi.strip().lower()}"
    if arxiv_id:
        return f"arxiv:{arxiv_id.strip().lower()}"
    return None


def allowed_sources(db: Session) -> list[str]:
    sources = []
    if get_bool(db, "research_integrity_enabled") and get_bool(db, "integrity_cited_by_enabled"):
        sources.append("openalex")
    if get_bool(db, "semantic_scholar_enabled") and get_bool(
            db, "semantic_scholar_summaries_enabled"):
        sources.append("s2")
    return sources


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def is_fresh(record: ScholarlyRecord | None, now: datetime | None = None) -> bool:
    if record is None:
        return False
    ttl = TTL[record.source] if record.found else MISS_TTL
    return _aware(record.fetched_at) + ttl > (now or datetime.now(timezone.utc))


def openalex_slice(work: dict) -> dict:
    percentile = work.get("citation_normalized_percentile") or {}
    access = work.get("open_access") or {}
    topic = work.get("primary_topic") or {}
    field = topic.get("field") or {}
    return {
        "openalex_id": (work.get("id") or "").rsplit("/", 1)[-1],
        "cited_by_count": work.get("cited_by_count"),
        "fwci": work.get("fwci"),
        "percentile": percentile.get("value"),
        "top_1_percent": bool(percentile.get("is_in_top_1_percent")),
        "top_10_percent": bool(percentile.get("is_in_top_10_percent")),
        "is_retracted": bool(work.get("is_retracted")),
        "oa_url": access.get("oa_url") or None,
        "topic": topic.get("display_name") or None,
        "field": field.get("display_name") or None,
    }


def s2_slice(record: dict) -> dict:
    tldr = record.get("tldr") or {}
    return {
        "tldr": (tldr.get("text") or "").strip() or None,
        "s2_citation_count": record.get("citationCount"),
        "influential_citations": record.get("influentialCitationCount"),
    }


def store(db: Session, source: str, key: str, payload: dict | None) -> ScholarlyRecord:
    """Save a source's answer (None = the source has no such work)."""
    row = db.scalar(select(ScholarlyRecord).where(
        ScholarlyRecord.source == source, ScholarlyRecord.ident == key))
    if row is None:
        row = ScholarlyRecord(source=source, ident=key)
        db.add(row)
    row.found = payload is not None
    row.payload = json.dumps(payload or {})
    row.fetched_at = utcnow()
    return row


def store_openalex_work(db: Session, doi: str | None, arxiv_id: str | None,
                        work: dict | None) -> None:
    key = ident(doi, arxiv_id)
    if key is not None:
        store(db, "openalex", key, openalex_slice(work) if work else None)


def records(db: Session, key: str) -> dict[str, ScholarlyRecord]:
    return {r.source: r for r in db.scalars(
        select(ScholarlyRecord).where(ScholarlyRecord.ident == key))}


def stale_sources(db: Session, doi: str | None, arxiv_id: str | None) -> list[str]:
    key = ident(doi, arxiv_id)
    if key is None:
        return []
    have = records(db, key)
    now = datetime.now(timezone.utc)
    return [s for s in allowed_sources(db) if not is_fresh(have.get(s), now)]


def refresh(db: Session, doi: str | None, arxiv_id: str | None,
            sources: list[str] | None = None) -> None:
    """Fetch the stale sources for one work and cache their answers, "no
    such work" included. A failed lookup leaves the cache alone."""
    key = ident(doi, arxiv_id)
    if key is None:
        return
    for source in sources if sources is not None else stale_sources(db, doi, arxiv_id):
        if source == "openalex":
            work = integrity.openalex_work(doi, arxiv_id, missing=_NO_SUCH_WORK)
            if work is _NO_SUCH_WORK:
                store(db, "openalex", key, None)
            elif work is not None:
                store(db, "openalex", key, openalex_slice(work))
        elif source == "s2":
            record = semscholar.paper(doi, arxiv_id, S2_FIELDS, missing=_NO_SUCH_WORK)
            if record is _NO_SUCH_WORK:
                store(db, "s2", key, None)
            elif record is not None:
                store(db, "s2", key, s2_slice(record))
    db.commit()


def summary(db: Session, user: User, doi: str | None, arxiv_id: str | None) -> dict:
    """Everything cached about a work, plus how it sits in the caller's
    shelf: the paper that holds it, and how many of their papers cite it."""
    key = ident(doi, arxiv_id)
    out: dict = {"doi": doi, "arxiv_id": arxiv_id, "fetched_at": None,
                 "pending": [], "paper_id": None, "cited_by_yours": 0}
    if key is None:
        return out
    newest = None
    for source, row in records(db, key).items():
        if source not in TTL:
            continue
        if row.found:
            out.update(json.loads(row.payload or "{}"))
        fetched = _aware(row.fetched_at)
        newest = fetched if newest is None or fetched > newest else newest
    out["fetched_at"] = newest
    out["pending"] = stale_sources(db, doi, arxiv_id)

    library_ids = accessible_library_ids(db, user)
    papers = select(Paper.id)
    if library_ids is not None:
        papers = papers.where(Paper.library_id.in_(library_ids))
    match = []
    if doi:
        match.append(func.lower(PaperReference.doi) == doi.lower())
    if arxiv_id:
        match.append(func.lower(PaperReference.arxiv_id) == arxiv_id.lower())
    out["cited_by_yours"] = db.scalar(
        select(func.count(func.distinct(PaperReference.paper_id))).where(
            or_(*match), PaperReference.paper_id.in_(papers))) or 0
    holder = select(Paper.id).where(Paper.id.in_(papers))
    if doi:
        holder = holder.where(func.lower(Paper.doi) == doi.lower())
    else:
        holder = holder.where(func.lower(Paper.arxiv_id) == arxiv_id.lower())
    out["paper_id"] = db.scalar(holder.order_by(Paper.id).limit(1))
    return out
