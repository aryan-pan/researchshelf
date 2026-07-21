"""Background jobs for long-running library work (scans, imports).

Jobs run in their own thread with their own database session, so they
survive the user navigating away and never tie up a request. State is
in-memory: restarting the server forgets finished jobs, but batch commits
mean completed work is already persisted.
"""

import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

MAX_JOBS = 200


class JobManager:
    def __init__(self, sessionmaker) -> None:
        self._sessionmaker = sessionmaker
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _evict_finished(self) -> None:
        """Cap in-memory history so a long-running server doesn't grow the
        job map without bound. Running jobs are always kept; the oldest
        finished ones drop first. Caller holds the lock."""
        overflow = len(self._jobs) - MAX_JOBS
        if overflow <= 0:
            return
        finished = sorted(
            (j for j in self._jobs.values() if j["status"] != "running"),
            key=lambda j: j["started_at"],
        )
        for job in finished[:overflow]:
            del self._jobs[job["id"]]

    def start(
        self,
        kind: str,
        library_id: int,
        work: Callable[[Session], dict],
        user_id: int | None = None,
    ) -> dict:
        """Jobs are scoped to a library, or to a user (user_id set,
        library_id 0) for work that isn't tied to one library."""
        job = {
            "id": uuid.uuid4().hex[:12],
            "kind": kind,
            "library_id": library_id,
            "user_id": user_id,
            "status": "running",
            "report": None,
            "error": None,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
        }
        with self._lock:
            self._jobs[job["id"]] = job
            self._evict_finished()

        def run() -> None:
            db = self._sessionmaker()
            try:
                job["report"] = work(db)
                job["status"] = "done"
            except Exception as exc:
                logger.exception("job %s (%s) failed", job["id"], kind)
                job["error"] = str(exc)
                job["status"] = "failed"
            finally:
                db.close()
                job["finished_at"] = datetime.now(timezone.utc).isoformat()

        threading.Thread(target=run, daemon=True, name=f"job-{kind}-{job['id']}").start()
        return job

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            return self._jobs.get(job_id)

    def for_library(self, library_id: int) -> list[dict]:
        with self._lock:
            return [j for j in self._jobs.values() if j["library_id"] == library_id]

    def recent(self, limit: int = 25) -> list[dict]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j["started_at"], reverse=True)
        return jobs[:limit]
