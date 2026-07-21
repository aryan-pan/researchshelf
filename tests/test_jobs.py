import time

from researchshelf.jobs import MAX_JOBS, JobManager


class _DummySession:
    def close(self) -> None:
        pass


def _wait_done(mgr: JobManager, job_id: str, timeout: float = 2.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = mgr.get(job_id)
        if job and job["status"] != "running":
            return job
        time.sleep(0.005)
    raise AssertionError(f"job {job_id} did not finish in time")


def test_finished_job_history_is_capped():
    """The in-memory job map must not grow without bound: once past the
    cap, the oldest finished jobs drop while newer ones remain pollable."""
    mgr = JobManager(lambda: _DummySession())
    ids = []
    for _ in range(MAX_JOBS + 30):
        job = mgr.start("test", 1, lambda db: {})
        _wait_done(mgr, job["id"])
        ids.append(job["id"])

    assert len(mgr.recent(limit=10_000)) == MAX_JOBS
    assert mgr.get(ids[-1]) is not None  # newest kept
    assert mgr.get(ids[0]) is None  # oldest evicted


def test_running_jobs_are_never_evicted():
    """A job still running is kept even when the map is over the cap."""
    release = {}

    def blocking(db):
        while not release.get("go"):
            time.sleep(0.005)
        return {}

    mgr = JobManager(lambda: _DummySession())
    long_job = mgr.start("test", 1, blocking)
    for _ in range(MAX_JOBS + 5):
        done = mgr.start("test", 1, lambda db: {})
        _wait_done(mgr, done["id"])

    assert mgr.get(long_job["id"]) is not None
    assert mgr.get(long_job["id"])["status"] == "running"
    release["go"] = True
    _wait_done(mgr, long_job["id"])
