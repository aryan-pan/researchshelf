"""A local copy of the Retraction Watch database, which Crossref publishes
as a CSV on GitLab and updates every working day.

With the copy, every paper on the server is checked against it locally:
no DOIs leave the server, the check covers corrections and expressions of
concern as well as retractions, and the reasons Retraction Watch records
are shown. A refresh downloads the file only when its ETag changed,
replaces the stored notices, and then applies them to papers: newly
retracted papers are flagged (and their library members notified), papers
whose latest notice is a reinstatement are cleared, and new expressions of
concern notify too.

``_download`` is the network call (stubbed in tests).
"""

import csv
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from .models import (
    Paper,
    PaperRetraction,
    RetractionMirror,
    RetractionNotice,
    RetractionStatus,
    utcnow,
)
from .notify import library_member_ids, notify
from .server_settings import get_bool, get_float, get_int

logger = logging.getLogger(__name__)

URL = "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
NATURES = ("Retraction", "Correction", "Expression of concern", "Reinstatement")
POLL_SECONDS = 600
CHUNK = 2000


def enabled(db: Session) -> bool:
    return get_bool(db, "research_integrity_enabled") and get_bool(db, "retraction_mirror_enabled")


def normalize_doi(value: str) -> str:
    doi = (value or "").strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if doi.startswith(prefix):
            doi = doi[len(prefix):]
    return doi if doi.startswith("10.") else ""


def _date(value: str) -> str:
    """"8/1/2026 0:00" → "2026-08-01" ("" when unreadable)."""
    try:
        return datetime.strptime((value or "").split()[0], "%m/%d/%Y").strftime("%Y-%m-%d")
    except (ValueError, IndexError):
        return ""


def reasons(value: str) -> list[str]:
    return [r.strip().lstrip("+").strip() for r in (value or "").split(";") if r.strip()]


def parse(path: Path):
    """Yield notice rows ready to insert from the Retraction Watch CSV."""
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        for row in csv.DictReader(handle):
            doi = normalize_doi(row.get("OriginalPaperDOI") or "")
            nature = (row.get("RetractionNature") or "").strip()
            if not doi or nature not in NATURES:
                continue
            try:
                record_id = int(row.get("Record ID") or 0)
            except ValueError:
                record_id = 0
            yield {
                "record_id": record_id,
                "original_doi": doi,
                "nature": nature,
                "reasons": "; ".join(reasons(row.get("Reason") or "")),
                "notice_doi": normalize_doi(row.get("RetractionDOI") or ""),
                "notice_date": _date(row.get("RetractionDate") or ""),
            }


def _download(url: str, etag: str, dest: Path, timeout: float) -> str | None:
    """Fetch the CSV into ``dest`` unless unchanged. Returns the new ETag,
    the old one when unchanged (304), or None on failure."""
    headers = {"User-Agent": "researchshelf (https://github.com/aryan-pan/researchshelf)"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with httpx.stream("GET", url, headers=headers, timeout=timeout,
                          follow_redirects=True) as resp:
            if resp.status_code == 304:
                return etag
            resp.raise_for_status()
            partial = dest.with_suffix(".part")
            with partial.open("wb") as out:
                for chunk in resp.iter_bytes():
                    out.write(chunk)
            partial.replace(dest)
            return resp.headers.get("ETag") or "downloaded"
    except Exception as exc:
        logger.warning("retraction watch download failed: %s", exc)
        return None


def state(db: Session) -> RetractionMirror:
    row = db.scalar(select(RetractionMirror).limit(1))
    if row is None:
        row = RetractionMirror()
        db.add(row)
        db.flush()
    return row


def notices_for(db: Session, dois: list[str]) -> dict[str, list[dict]]:
    """Notices by lower-cased DOI, oldest first."""
    wanted = sorted({d.lower() for d in dois if d})
    out: dict[str, list[dict]] = {}
    for i in range(0, len(wanted), 500):
        for n in db.scalars(select(RetractionNotice).where(
                RetractionNotice.original_doi.in_(wanted[i:i + 500]))
                .order_by(RetractionNotice.notice_date, RetractionNotice.record_id)):
            out.setdefault(n.original_doi, []).append({
                "nature": n.nature,
                "date": n.notice_date or None,
                "reasons": [r for r in n.reasons.split("; ") if r],
                "url": f"https://doi.org/{n.notice_doi}" if n.notice_doi else None,
                "record_id": n.record_id,
            })
    return out


def retracted_dois(db: Session, dois: list[str]) -> set[str]:
    """Which of these DOIs (lower-cased) the local copy lists as retracted."""
    return {doi for doi, found in notices_for(db, dois).items() if verdict(found) == "retracted"}


def verdict(notices: list[dict]) -> str | None:
    """"retracted" when the latest retraction-or-reinstatement notice is a
    retraction, "reinstated" when it is a reinstatement, else None."""
    decisive = [n for n in notices if n["nature"] in ("Retraction", "Reinstatement")]
    if not decisive:
        return None
    return "retracted" if decisive[-1]["nature"] == "Retraction" else "reinstated"


def apply(db: Session, papers: list[Paper], new_records: set[int] | None = None) -> dict:
    """Bring papers' retraction flags in line with the copy. ``new_records``
    are notice ids that arrived in this refresh: expressions of concern
    among them notify (None on a first load, which notifies only new
    retractions, as a sweep does)."""
    by_doi: dict[str, list[Paper]] = {}
    for paper in papers:
        if paper.doi:
            by_doi.setdefault(paper.doi.lower(), []).append(paper)
    notices = notices_for(db, list(by_doi))
    existing = {r.paper_id: r for r in db.scalars(select(PaperRetraction).where(
        PaperRetraction.paper_id.in_([p.id for ps in by_doi.values() for p in ps])))}
    flagged = cleared = concerns = 0
    for doi, found in notices.items():
        outcome = verdict(found)
        latest = next((n for n in reversed(found) if n["nature"] == "Retraction"), None)
        for paper in by_doi.get(doi, []):
            row = existing.get(paper.id)
            if outcome == "retracted":
                if row is None:
                    row = PaperRetraction(paper_id=paper.id)
                    db.add(row)
                    existing[paper.id] = row
                newly = row.status != RetractionStatus.retracted
                row.status = RetractionStatus.retracted
                row.source = "retraction-watch"
                row.source_url = latest["url"] if latest else None
                row.checked_at = utcnow()
                if newly:
                    flagged += 1
                    notify(db, library_member_ids(db, paper.library_id), "integrity",
                           f"Marked as retracted: {paper.title}",
                           "Retraction Watch lists a retraction notice. Verify before citing it.",
                           f"/papers/{paper.id}", key=f"retraction:{paper.id}")
            elif (outcome == "reinstated" and row is not None
                  and row.status == RetractionStatus.retracted
                  and row.source == "retraction-watch"):
                row.status = RetractionStatus.clear
                row.checked_at = utcnow()
                cleared += 1
            for notice in found:
                if (notice["nature"] == "Expression of concern" and new_records
                        and notice["record_id"] in new_records):
                    concerns += 1
                    notify(db, library_member_ids(db, paper.library_id), "integrity",
                           f"Expression of concern: {paper.title}",
                           "The journal has raised concerns about this paper. "
                           "See the notice on the paper page.",
                           f"/papers/{paper.id}", key=f"concern:{paper.id}")
    db.commit()
    return {"flagged": flagged, "cleared": cleared, "concerns": concerns}


def refresh(db: Session, data_dir: Path) -> dict:
    """Download the file if it changed, reload the notices and apply them
    to every paper with a DOI. Failures are recorded, never raised."""
    mirror = state(db)
    mirror.checked_at = utcnow()
    dest = Path(data_dir) / "retraction_watch.csv"
    etag = _download(URL, mirror.etag, dest, max(get_float(db, "external_timeout"), 120))
    if etag is None:
        mirror.error = "The download failed; the previous copy is still in use."
        db.commit()
        return {"ok": False, "changed": False}
    changed = etag != mirror.etag or not mirror.entries
    previous: set[int] | None = None
    if changed and dest.is_file():
        if mirror.entries:
            previous = set(db.scalars(select(RetractionNotice.record_id)))
        db.execute(delete(RetractionNotice))
        batch: list[dict] = []
        count = 0
        for row in parse(dest):
            batch.append(row)
            if len(batch) >= CHUNK:
                db.execute(insert(RetractionNotice), batch)
                count += len(batch)
                batch = []
        if batch:
            db.execute(insert(RetractionNotice), batch)
            count += len(batch)
        mirror.entries = count
        mirror.etag = etag
        mirror.refreshed_at = utcnow()
        dest.unlink(missing_ok=True)
    mirror.error = ""
    db.commit()
    new_records = None
    if previous is not None:
        new_records = set(db.scalars(select(RetractionNotice.record_id))) - previous
    papers = db.scalars(select(Paper).where(
        Paper.doi.is_not(None), func.lower(Paper.doi).in_(
            select(RetractionNotice.original_doi)))).all()
    report = apply(db, list(papers), new_records)
    return {"ok": True, "changed": changed, "entries": mirror.entries, **report}


def note(db: Session) -> str:
    mirror = db.scalar(select(RetractionMirror).limit(1))
    if mirror is None or not mirror.checked_at:
        return "Waiting for the first download (within ten minutes of turning it on)."
    if mirror.error and not mirror.entries:
        return mirror.error
    when = (mirror.refreshed_at or mirror.checked_at).strftime("%Y-%m-%d")
    text = f"{mirror.entries:,} notices, copy from {when}."
    return f"{text} {mirror.error}" if mirror.error else text


def due(db: Session, now: datetime | None = None) -> bool:
    if not enabled(db):
        return False
    mirror = db.scalar(select(RetractionMirror).limit(1))
    if mirror is None or mirror.checked_at is None:
        return True
    last = mirror.checked_at if mirror.checked_at.tzinfo else mirror.checked_at.replace(
        tzinfo=timezone.utc)
    hours = get_int(db, "retraction_mirror_hours")
    return last + timedelta(hours=hours) <= (now or datetime.now(timezone.utc))


def start_scheduler(sessionmaker, data_dir: Path) -> threading.Thread:
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(POLL_SECONDS):
            try:
                with sessionmaker() as db:
                    if due(db):
                        refresh(db, data_dir)
            except Exception:
                logger.exception("retraction watch refresh failed")

    thread = threading.Thread(target=loop, name="retraction-watch", daemon=True)
    thread.stop = stop  # type: ignore[attr-defined]
    thread.start()
    return thread
