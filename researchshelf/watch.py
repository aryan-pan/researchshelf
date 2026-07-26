"""Background library watching: libraries with watching enabled rescan
their folder on an interval, so dropping a PDF in makes it appear without
anyone pressing Scan. Reuses `scan_library`, which is idempotent by
content hash, so nothing duplicates."""

import json
import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .config import Settings
from .models import Library, LibraryWatch
from .scanner import scan_library
from .server_settings import effective_settings

logger = logging.getLogger(__name__)

POLL_SECONDS = 60


def run_due_watches(sessionmaker, settings: Settings) -> int:
    """Rescan every library whose watch is enabled and due. Returns how
    many ran. Failures are recorded on the watch row, never raised."""
    ran = 0
    db = sessionmaker()
    try:
        now = datetime.now(timezone.utc)
        watches = db.scalars(
            select(LibraryWatch).where(LibraryWatch.enabled.is_(True))
        ).all()
        for watch in watches:
            last = watch.last_scanned_at
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if last is not None and now - last < timedelta(minutes=watch.interval_minutes):
                continue
            library = db.get(Library, watch.library_id)
            if library is None:
                db.delete(watch)
                db.commit()
                continue
            ran += 1
            run_watch(db, watch, library, settings)
    finally:
        db.close()
    return ran


def run_watch(db, watch: LibraryWatch, library: Library, settings: Settings) -> dict:
    try:
        report = scan_library(db, library, effective_settings(db, settings))
    except Exception as exc:
        logger.warning("watch scan failed for library %s: %s", library.id, exc)
        # A mid-scan DB error leaves the session needing a rollback; clear
        # it so recording the outcome below can still commit.
        db.rollback()
        report = {"error": str(exc)}
    watch.last_scanned_at = datetime.now(timezone.utc)
    watch.last_report = json.dumps(report)
    db.commit()
    return report


def start_scheduler(sessionmaker, settings: Settings) -> threading.Thread:
    def loop() -> None:
        while True:
            try:
                run_due_watches(sessionmaker, settings)
            except Exception:
                logger.exception("library watch scheduler tick failed")
            event.wait(POLL_SECONDS)

    event = threading.Event()
    thread = threading.Thread(target=loop, daemon=True, name="library-watch")
    thread.start()
    return thread
