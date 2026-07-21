"""Background Zotero sync: libraries with a configured Zotero directory
re-import on an interval, so the shelf follows Zotero without manual
imports. The importer is idempotent — only new items land."""

import json
import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .models import Library, LibrarySync
from .zotero import import_zotero

logger = logging.getLogger(__name__)

POLL_SECONDS = 60


def run_due_syncs(sessionmaker) -> int:
    """Run every sync whose interval has elapsed. Returns how many ran.
    Failures are recorded on the sync row, never raised."""
    ran = 0
    db = sessionmaker()
    try:
        now = datetime.now(timezone.utc)
        for sync in db.scalars(select(LibrarySync)).all():
            last = sync.last_synced_at
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if last is not None and now - last < timedelta(minutes=sync.interval_minutes):
                continue
            library = db.get(Library, sync.library_id)
            if library is None:
                db.delete(sync)
                db.commit()
                continue
            ran += 1
            run_sync(db, sync, library)
    finally:
        db.close()
    return ran


def run_sync(db, sync: LibrarySync, library: Library) -> dict:
    from pathlib import Path

    try:
        report = import_zotero(db, library, Path(sync.zotero_dir), sync.created_by)
    except Exception as exc:
        logger.warning("zotero sync failed for library %s: %s", library.id, exc)
        # A mid-import DB error leaves the session needing a rollback;
        # clear it so recording the outcome below can still commit.
        db.rollback()
        report = {"error": str(exc)}
    sync.last_synced_at = datetime.now(timezone.utc)
    sync.last_report = json.dumps(report)
    db.commit()
    return report


def start_scheduler(sessionmaker) -> threading.Thread:
    def loop() -> None:
        while True:
            try:
                run_due_syncs(sessionmaker)
            except Exception:
                logger.exception("zotero sync scheduler tick failed")
            event.wait(POLL_SECONDS)

    event = threading.Event()
    thread = threading.Thread(target=loop, daemon=True, name="zotero-sync")
    thread.start()
    return thread
