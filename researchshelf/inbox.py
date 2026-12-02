"""The project discovery inbox: filing suggestions without duplicates, a
discovery refresh (keyword sources plus subscribed feeds), and the
scheduler that keeps inboxes current without anyone opening the project.

A refresh makes several outbound requests, so it always runs off the
request path: as a background job when a member asks, or from the
scheduler."""

import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import discovery, domains
from .models import (
    Paper,
    Project,
    ProjectFeed,
    ProjectPaper,
    ProjectSuggestion,
    SuggestionStatus,
)
from .notify import notify, project_member_ids
from .schemas import SuggestionBatchResult, SuggestionIn
from .server_settings import discovery_enabled, get_bool, get_float, get_int, get_setting, reader
from .settings_registry import default_value

logger = logging.getLogger(__name__)

POLL_SECONDS = default_value("discovery_poll_seconds")

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _project_lock(project_id: int) -> threading.Lock:
    """One refresh per project at a time, so a member's refresh and the
    scheduler's never file the same result twice."""
    with _locks_guard:
        return _locks.setdefault(project_id, threading.Lock())


def project_keywords(project: Project) -> list[str]:
    return [kw.strip() for kw in project.keywords.split(",") if kw.strip()]


def existing_identifiers(db: Session, project: Project) -> tuple[set[str], set[str], set[str]]:
    """DOIs, arXiv ids, and URLs already present in the project's
    suggestions or papers. URLs matter for feed items, which often carry
    neither identifier."""
    dois: set[str] = set()
    arxiv_ids: set[str] = set()
    urls: set[str] = set()
    for doi, arxiv_id, url in db.execute(
        select(
            ProjectSuggestion.doi, ProjectSuggestion.arxiv_id, ProjectSuggestion.url
        ).where(ProjectSuggestion.project_id == project.id)
    ):
        if doi:
            dois.add(doi.lower())
        if arxiv_id:
            arxiv_ids.add(arxiv_id)
        if url:
            urls.add(url)
    for doi, arxiv_id in db.execute(
        select(Paper.doi, Paper.arxiv_id)
        .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
        .where(ProjectPaper.project_id == project.id)
    ):
        if doi:
            dois.add(doi.lower())
        if arxiv_id:
            arxiv_ids.add(arxiv_id)
    return dois, arxiv_ids, urls


def insert_suggestions(
    db: Session, project: Project, incoming: list[SuggestionIn]
) -> SuggestionBatchResult:
    dois, arxiv_ids, urls = existing_identifiers(db, project)
    added = duplicates = 0
    for item in incoming:
        doi = item.doi.lower() if item.doi else None
        identified = doi or item.arxiv_id
        if (
            (doi and doi in dois)
            or (item.arxiv_id and item.arxiv_id in arxiv_ids)
            or (not identified and item.url and item.url in urls)
        ):
            duplicates += 1
            continue
        suggestion = ProjectSuggestion(
            project_id=project.id,
            **item.model_dump(exclude={"authors"}),
        )
        suggestion.authors = item.authors
        db.add(suggestion)
        if doi:
            dois.add(doi)
        if item.arxiv_id:
            arxiv_ids.add(item.arxiv_id)
        if item.url:
            urls.add(item.url)
        added += 1
    db.commit()
    return SuggestionBatchResult(added=added, duplicates=duplicates)


def refresh_project_inbox(
    db: Session, project_id: int, actor_id: int | None = None
) -> SuggestionBatchResult:
    """Run built-in discovery for one project and file new results into its
    inbox. A no-op when the admin has disabled discovery or the project is
    gone. Fetchers fail soft, so a source that is down only adds nothing."""
    with _project_lock(project_id):
        project = db.get(Project, project_id)
        if project is None or not discovery_enabled(db):
            return SuggestionBatchResult(added=0, duplicates=0)
        keywords = project_keywords(project)
        email = get_setting(db, "contact_email")
        max_results = get_int(db, "discovery_max_results")
        timeout = get_float(db, "external_timeout")
        sources = domains.domain_of(db, project.id).sources
        results: list[dict] = []
        if keywords and "arxiv" in sources and get_bool(db, "discovery_arxiv_enabled"):
            results += discovery.fetch_arxiv(keywords, max_results=max_results, timeout=timeout)
        if keywords and "openalex" in sources and get_bool(db, "discovery_openalex_enabled"):
            results += discovery.fetch_openalex(
                keywords, email, max_results=max_results, timeout=timeout
            )
        if keywords and "pubmed" in sources and get_bool(db, "discovery_pubmed_enabled"):
            results += discovery.fetch_pubmed(
                keywords, email, max_results=max_results, timeout=timeout
            )
        if get_bool(db, "discovery_feeds_enabled"):
            for feed in db.scalars(
                select(ProjectFeed).where(ProjectFeed.project_id == project.id)
            ).all():
                feed_title, entries = discovery.fetch_feed(feed.url, timeout=timeout)
                if feed_title and feed.title != feed_title:
                    feed.title = feed_title
                results += entries
        outcome = insert_suggestions(db, project, [SuggestionIn(**item) for item in results])
        project.last_refreshed_at = datetime.now(timezone.utc)
        if outcome.added:
            announce_new_suggestions(db, project, actor_id)
        db.commit()
        return outcome


def announce_new_suggestions(db: Session, project: Project, actor_id: int | None) -> None:
    """One unread "papers waiting" notification per member and project,
    updated in place as more arrive."""
    pending = db.scalars(
        select(ProjectSuggestion.title)
        .where(
            ProjectSuggestion.project_id == project.id,
            ProjectSuggestion.status == SuggestionStatus.pending,
        )
        .order_by(ProjectSuggestion.created_at.desc(), ProjectSuggestion.id.desc())
    ).all()
    if not pending:
        return
    count = len(pending)
    newest = "; ".join(t for t in pending[:3] if t)
    notify(
        db,
        project_member_ids(db, project),
        "inbox",
        f"{count} paper{'s' if count != 1 else ''} waiting in {project.name}",
        f"Newest: {newest}" if newest else "",
        f"/projects/{project.id}?tab=inbox",
        key=f"inbox:project:{project.id}",
        actor_id=actor_id,
    )


def _has_sources(db: Session, project: Project) -> bool:
    if project_keywords(project):
        return True
    return db.scalar(
        select(ProjectFeed.id).where(ProjectFeed.project_id == project.id).limit(1)
    ) is not None


def run_due_refreshes(sessionmaker) -> int:
    """Refresh every project whose inbox is older than the staleness window.
    Returns how many were refreshed. Failures are logged per project."""
    ran = 0
    db = sessionmaker()
    try:
        if not discovery_enabled(db) or not get_bool(db, "discovery_scheduled"):
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(
            hours=get_int(db, "discovery_stale_hours")
        )
        for project in db.scalars(select(Project).order_by(Project.id)).all():
            last = project.last_refreshed_at
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if last is not None and last > cutoff:
                continue
            if not _has_sources(db, project):
                continue
            try:
                refresh_project_inbox(db, project.id)
                ran += 1
            except Exception:
                logger.exception("scheduled discovery failed for project %s", project.id)
                db.rollback()
    finally:
        db.close()
    return ran


def poll_seconds(sessionmaker) -> int:
    try:
        return reader(sessionmaker, "discovery_poll_seconds")()
    except Exception:
        logger.exception("reading discovery_poll_seconds failed")
        return POLL_SECONDS


def start_scheduler(sessionmaker) -> threading.Thread:
    """Waits one interval before the first check, so a server that has just
    started (or a test app) never fires a burst of outbound requests."""

    def loop() -> None:
        while True:
            event.wait(poll_seconds(sessionmaker))
            try:
                run_due_refreshes(sessionmaker)
            except Exception:
                logger.exception("discovery scheduler tick failed")

    event = threading.Event()
    thread = threading.Thread(target=loop, daemon=True, name="discovery-refresh")
    thread.start()
    return thread
