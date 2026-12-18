"""Personal alerts: new works by followed authors, new works citing watched
papers, and recommendations related to what a member has been reading —
all from OpenAlex, gathered into the member's For you feed.

``openalex_get`` is the one network call (fail-soft, stubbed in tests).
Works already on the member's shelves never appear; a work found again
keeps its state, so dismissing is permanent.
"""

import json
import logging
import threading
from collections import Counter
from datetime import date, timedelta

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import integrity
from .citations import match_keys
from .deps import accessible_library_ids
from .discovery import parse_openalex
from .models import (
    AlertCheck,
    AlertItem,
    Annotation,
    AuthorFollow,
    CitationWatch,
    Note,
    Paper,
    ReadingState,
    User,
    utcnow,
)
from .notify import notify
from .server_settings import all_settings, conf_value, get_int

logger = logging.getLogger(__name__)

OPENALEX = "https://api.openalex.org"
FIRST_LOOKBACK_DAYS = 120
OVERLAP_DAYS = 7
MAX_PER_SOURCE = 25
RECOMMEND_SEEDS = 12
RECOMMEND_COUNT = 15
KINDS = ("author", "citation", "recommended")


def openalex_get(path: str, params: dict, email: str = "", timeout: float = 15) -> dict | None:
    """GET an OpenAlex API path; None on any failure."""
    params = dict(params)
    if email:
        params["mailto"] = email
    try:
        resp = httpx.get(f"{OPENALEX}{path}", params=params, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.info("openalex %s failed: %s", path, exc)
        return None


def short_id(openalex_id: str) -> str:
    """"https://openalex.org/A123" → "A123"."""
    return (openalex_id or "").rstrip("/").rsplit("/", 1)[-1]


def _conf(db: Session) -> tuple[str, float]:
    conf = all_settings(db)
    return conf.get("contact_email") or "", conf_value(conf, "external_timeout")


# ------------------------------------------------------------------ authors


def search_authors(db: Session, query: str) -> list[dict]:
    email, timeout = _conf(db)
    payload = openalex_get("/authors", {"search": query, "per-page": 8}, email, timeout)
    out = []
    for author in (payload or {}).get("results") or []:
        institutions = author.get("last_known_institutions") or []
        topics = [t.get("display_name") for t in (author.get("topics") or [])[:3]]
        out.append({
            "openalex_id": short_id(author.get("id", "")),
            "name": author.get("display_name") or "",
            "orcid": (author.get("orcid") or "").removeprefix("https://orcid.org/"),
            "institution": (institutions[0] or {}).get("display_name", "") if institutions else "",
            "works_count": author.get("works_count") or 0,
            "cited_by_count": author.get("cited_by_count") or 0,
            "topics": [t for t in topics if t],
        })
    return [a for a in out if a["openalex_id"] and a["name"]]


# ------------------------------------------------------------------ feed


def shelf_keys(db: Session, user: User) -> set[str]:
    query = select(Paper.doi, Paper.arxiv_id, Paper.title)
    library_ids = accessible_library_ids(db, user)
    if library_ids is not None:
        query = query.where(Paper.library_id.in_(library_ids))
    keys: set[str] = set()
    for doi, arxiv_id, title in db.execute(query):
        keys.update(match_keys(doi, arxiv_id, title))
    return keys


def _since(checked_at) -> str:
    if checked_at is None:
        return (date.today() - timedelta(days=FIRST_LOOKBACK_DAYS)).isoformat()
    return (checked_at.date() - timedelta(days=OVERLAP_DAYS)).isoformat()


def _works(db: Session, filters: str, since: str | None = None, per_page: int = MAX_PER_SOURCE):
    email, timeout = _conf(db)
    if since:
        filters += f",from_publication_date:{since}"
    payload = openalex_get(
        "/works",
        {"filter": filters, "sort": "publication_date:desc", "per-page": per_page},
        email, timeout,
    )
    if not payload:
        return None
    works = parse_openalex(payload)
    raws = [r for r in payload.get("results") or [] if isinstance(r, dict)]
    for work, raw in zip(works, raws, strict=False):
        work["published"] = (raw.get("publication_date") or "")[:10]
        work["openalex_id"] = short_id(raw.get("id") or "")
    return works


def _add(
    db: Session, user: User, kind: str, work: dict, reason: str, source_id: int | None,
    shelf: set[str], seen: set[str],
) -> bool:
    keys = match_keys(work.get("doi"), work.get("arxiv_id"), work.get("title"))
    if not keys or shelf.intersection(keys) or keys[0] in seen:
        return False
    seen.add(keys[0])
    existing = db.scalar(
        select(AlertItem).where(
            AlertItem.user_id == user.id, AlertItem.kind == kind, AlertItem.key == keys[0]
        )
    )
    if existing is not None:
        return False
    db.add(AlertItem(
        user_id=user.id, kind=kind, key=keys[0][:500], source_id=source_id,
        title=work.get("title") or "Untitled", authors_json=json.dumps(work.get("authors") or []),
        year=work.get("year"), venue=(work.get("venue") or "")[:500],
        doi=work.get("doi") or "", arxiv_id=work.get("arxiv_id") or "",
        url=(work.get("url") or "")[:1000], abstract=work.get("abstract") or "",
        reason=reason, published=work.get("published") or "",
    ))
    return True


def recommendation_seeds(db: Session, user: User) -> list[Paper]:
    """The member's most recently engaged papers that OpenAlex can find."""
    touched: dict[int, object] = {}
    for paper_id, when in db.execute(
        select(ReadingState.paper_id, ReadingState.updated_at)
        .where(ReadingState.user_id == user.id)
        .order_by(ReadingState.updated_at.desc())
        .limit(60)
    ):
        touched.setdefault(paper_id, when)
    for model in (Annotation, Note):
        for (paper_id,) in db.execute(
            select(model.paper_id)
            .where(model.user_id == user.id)
            .order_by(model.id.desc())
            .limit(60)
        ):
            touched.setdefault(paper_id, None)
    if not touched:
        return []
    papers = db.scalars(select(Paper).where(Paper.id.in_(list(touched))))
    usable = [p for p in papers if p.doi or p.arxiv_id]
    order = list(touched)
    usable.sort(key=lambda p: order.index(p.id))
    return usable[:RECOMMEND_SEEDS]


def recommend(db: Session, user: User, shelf: set[str], seen: set[str]) -> int:
    email, timeout = _conf(db)
    seeds = recommendation_seeds(db, user)
    related: Counter = Counter()
    because: dict[str, list[str]] = {}
    for paper in seeds:
        work = integrity.openalex_work(paper.doi, paper.arxiv_id, email, timeout)
        for rid in (work or {}).get("related_works") or []:
            wid = short_id(rid)
            related[wid] += 1
            because.setdefault(wid, []).append(paper.title)
    if not related:
        return 0
    top = [wid for wid, _ in related.most_common(RECOMMEND_COUNT * 2)]
    works = _works(db, "openalex_id:" + "|".join(top), per_page=len(top)) or []
    payload_order = {w["openalex_id"]: w for w in works if w.get("openalex_id")}
    added = 0
    for wid in top:
        work = payload_order.get(wid)
        if work is None:
            continue
        titles = because.get(wid, [])
        reason = f"Related to “{titles[0]}”"
        if len(titles) > 1:
            reason += f" and {len(titles) - 1} more you read"
        if _add(db, user, "recommended", work, reason, None, shelf, seen):
            added += 1
        if added >= RECOMMEND_COUNT:
            break
    return added


def refresh_user(db: Session, user: User) -> dict:
    """One refresh of a member's feed. Returns counts per kind."""
    conf = all_settings(db)
    report = {"author": 0, "citation": 0, "recommended": 0, "failed": 0}
    if conf.get("alerts_enabled") != "1":
        return report
    shelf = shelf_keys(db, user)
    seen: set[str] = set()
    now = utcnow()
    email, timeout = _conf(db)

    for follow in db.scalars(select(AuthorFollow).where(AuthorFollow.user_id == user.id)):
        works = _works(db, f"author.id:{follow.openalex_id}", _since(follow.checked_at))
        if works is None:
            report["failed"] += 1
            continue
        for work in works:
            if _add(db, user, "author", work, f"New from {follow.name}", follow.id, shelf, seen):
                report["author"] += 1
        follow.checked_at = now

    for watch in db.scalars(select(CitationWatch).where(CitationWatch.user_id == user.id)):
        paper = db.get(Paper, watch.paper_id)
        if paper is None:
            continue
        if not watch.openalex_id:
            work = integrity.openalex_work(paper.doi, paper.arxiv_id, email, timeout)
            watch.openalex_id = short_id((work or {}).get("id", ""))
            if not watch.openalex_id:
                continue
        works = _works(db, f"cites:{watch.openalex_id}", _since(watch.checked_at))
        if works is None:
            report["failed"] += 1
            continue
        reason = f"Cites “{paper.title}”"
        for work in works:
            if _add(db, user, "citation", work, reason, watch.id, shelf, seen):
                report["citation"] += 1
        watch.checked_at = now

    if conf.get("alerts_recommendations_enabled") == "1":
        report["recommended"] = recommend(db, user, shelf, seen)

    check = db.scalar(select(AlertCheck).where(AlertCheck.user_id == user.id))
    if check is None:
        check = AlertCheck(user_id=user.id)
        db.add(check)
    check.checked_at = now
    check.report_json = json.dumps(report)

    found = report["author"] + report["citation"]
    if found:
        parts = []
        if report["author"]:
            parts.append(f"{report['author']} from authors you follow")
        if report["citation"]:
            parts.append(f"{report['citation']} citing papers you watch")
        notify(
            db, [user.id], "alerts", f"{found} new paper{'s' if found != 1 else ''} for you",
            "; ".join(parts) + ".", link="/alerts", key=f"alerts:{user.id}",
        )
    db.execute(delete(AlertItem).where(
        AlertItem.user_id == user.id, AlertItem.state == "dismissed",
        AlertItem.found_at < now - timedelta(days=365),
    ))
    db.commit()
    return report


def item_out(item: AlertItem) -> dict:
    return {
        "id": item.id, "kind": item.kind, "title": item.title,
        "authors": json.loads(item.authors_json or "[]"), "year": item.year,
        "venue": item.venue, "doi": item.doi or None, "arxiv_id": item.arxiv_id or None,
        "url": item.url, "abstract": item.abstract, "reason": item.reason,
        "published": item.published, "state": item.state,
        "added_paper_id": item.added_paper_id, "found_at": item.found_at,
    }


# ------------------------------------------------------------------ scheduler


def due_users(db: Session) -> list[int]:
    hours = get_int(db, "alerts_interval_hours")
    cutoff = utcnow() - timedelta(hours=hours)
    interested = set(db.scalars(select(AuthorFollow.user_id))) | set(
        db.scalars(select(CitationWatch.user_id))
    ) | set(db.scalars(select(ReadingState.user_id)))
    checked = {
        c.user_id: c.checked_at for c in db.scalars(select(AlertCheck))
    }
    return sorted(
        uid for uid in interested
        if uid not in checked or checked[uid].replace(tzinfo=None) < cutoff.replace(tzinfo=None)
    )


def run_due(sessionmaker) -> int:
    with sessionmaker() as db:
        if all_settings(db).get("alerts_enabled") != "1":
            return 0
        users = due_users(db)
    done = 0
    for uid in users:
        with sessionmaker() as db:
            user = db.get(User, uid)
            if user is None:
                continue
            try:
                refresh_user(db, user)
                done += 1
            except Exception:
                db.rollback()
                logger.exception("alerts refresh failed for user %s", uid)
    return done


def start_scheduler(sessionmaker) -> threading.Thread:
    stop = threading.Event()

    def loop() -> None:
        while True:
            with sessionmaker() as db:
                wait = get_int(db, "alerts_poll_seconds")
            if stop.wait(wait):
                return
            try:
                run_due(sessionmaker)
            except Exception:
                logger.exception("alerts scheduler failed")

    thread = threading.Thread(target=loop, name="alerts", daemon=True)
    thread.stop = stop  # type: ignore[attr-defined]
    thread.start()
    return thread


def remove_paper(db: Session, paper_id: int, into: int | None = None) -> None:
    """Duplicate merge: watches move to the surviving paper (or go)."""
    for watch in db.scalars(select(CitationWatch).where(CitationWatch.paper_id == paper_id)):
        clash = into is not None and db.scalar(
            select(CitationWatch).where(
                CitationWatch.user_id == watch.user_id, CitationWatch.paper_id == into
            )
        )
        if into is None or clash:
            db.delete(watch)
        else:
            watch.paper_id = into
