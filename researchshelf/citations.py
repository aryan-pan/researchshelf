"""Reference fetching and citation graph resolution.

References come from the Semantic Scholar Graph API (keyed by DOI or arXiv
id, no API key required), from a GROBID sidecar parsing the PDFs themselves
(offline, and covers papers S2 doesn't know), or are supplied directly via
the API by agents. Edges are computed by matching stored reference
identifiers against papers in scope.
"""

import logging
import time
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import grobid, integrity, semscholar
from .dedupe import normalized_title
from .models import Paper, PaperReference, ReadingState, RetractionStatus
from .server_settings import get_bool, get_float, get_str

logger = logging.getLogger(__name__)

S2_API = "https://api.semanticscholar.org/graph/v1/paper/{key}/references"

MIN_TITLE_KEY_LEN = 20


def match_keys(doi: str | None, arxiv_id: str | None, title: str | None) -> list[str]:
    """Identity keys for a work, most reliable first. Two records — papers,
    references, or one of each — are the same work when any key matches.
    Titles need enough characters to be discriminating."""
    keys = []
    if doi:
        keys.append(f"doi:{doi.strip().lower()}")
    if arxiv_id:
        keys.append(f"arxiv:{arxiv_id.strip()}")
    normalized = normalized_title(title or "")
    if len(normalized) >= MIN_TITLE_KEY_LEN:
        keys.append(f"title:{normalized}")
    return keys


def fetch_references_s2(
    doi: str | None, arxiv_id: str | None, timeout: float = 15
) -> list[dict] | None:
    """Fetch a paper's reference list from Semantic Scholar. Returns None on
    failure (distinct from an empty reference list)."""
    if arxiv_id:
        key = f"arXiv:{arxiv_id}"
    elif doi:
        key = f"DOI:{doi}"
    else:
        return None
    try:
        resp = httpx.get(
            S2_API.format(key=key),
            params={"fields": "externalIds,title,year", "limit": 1000},
            headers=semscholar.headers(),
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
    except Exception as exc:
        logger.info("semantic scholar lookup failed for %s: %s", key, exc)
        return None

    references = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        cited = row.get("citedPaper") or {}
        ids = cited.get("externalIds") or {}
        references.append(
            {
                "doi": ids.get("DOI"),
                "arxiv_id": ids.get("ArXiv"),
                "title": cited.get("title") or "",
                "year": cited.get("year"),
            }
        )
    return references


def replace_references(
    db: Session, paper: Paper, references: list[dict], source: str
) -> int:
    for row in db.scalars(
        select(PaperReference).where(PaperReference.paper_id == paper.id)
    ):
        db.delete(row)
    added = 0
    for ref in references:
        if not (ref.get("doi") or ref.get("arxiv_id") or ref.get("title")):
            continue
        db.add(
            PaperReference(
                paper_id=paper.id,
                doi=(ref.get("doi") or None),
                arxiv_id=(ref.get("arxiv_id") or None),
                title=ref.get("title") or "",
                year=ref.get("year"),
                source=source,
            )
        )
        added += 1
    return added


def refresh_papers(db: Session, papers: list[Paper]) -> dict:
    """Fetch references for papers with none stored yet: Semantic Scholar
    for papers with an identifier (unless the admin turned it off), then
    GROBID (when configured) parses the PDF itself. Settings are read from
    ``db`` when the refresh runs. Individual failures are counted, not
    fatal."""
    use_s2 = get_bool(db, "semantic_scholar_enabled")
    pause = max(get_float(db, "semantic_scholar_pause"), semscholar.min_pause())
    timeout = get_float(db, "external_timeout")
    grobid_url = get_str(db, "grobid_url")
    grobid_timeout = get_float(db, "grobid_timeout")
    updated = added_total = failed = 0
    existing = set(
        db.scalars(
            select(PaperReference.paper_id).where(
                PaperReference.paper_id.in_([p.id for p in papers])
            )
        ).all()
    )
    for paper in papers:
        if paper.id in existing:
            continue
        references, source, attempted = None, "", False
        if use_s2 and (paper.doi or paper.arxiv_id):
            attempted = True
            references = fetch_references_s2(paper.doi, paper.arxiv_id, timeout=timeout)
            source = "semanticscholar"
            if pause:
                time.sleep(pause)
        if not references and grobid_url and paper.file_path:
            pdf = Path(paper.library.folder_path) / paper.file_path
            if pdf.is_file():
                attempted = True
                grobid_refs = grobid.extract_references(pdf, grobid_url, timeout=grobid_timeout)
                if grobid_refs:
                    references, source = grobid_refs, "grobid"
        if references:
            added_total += replace_references(db, paper, references, source=source)
            updated += 1
        elif attempted:
            failed += 1
    db.commit()
    return {"papers_updated": updated, "references_added": added_total, "failed": failed}


def identifier_index(papers: list[Paper]) -> dict[str, int]:
    """Identity keys for the papers in scope, mapped to their paper id."""
    index: dict[str, int] = {}
    for paper in papers:
        for key in match_keys(paper.doi, paper.arxiv_id, paper.title):
            index[key] = paper.id
    return index


def resolve_reference(
    ref: PaperReference, index: dict[str, int], match_titles: bool = True
) -> int | None:
    """The paper a reference row points at, or None. `match_keys` orders keys
    so identifiers win over titles; pass `match_titles=False` to require an
    identifier, since a shared title is weaker evidence than a shared DOI."""
    for key in match_keys(ref.doi, ref.arxiv_id, ref.title):
        if key.startswith("title:") and not match_titles:
            continue
        if key in index:
            return index[key]
    return None


def build_graph(db: Session, papers: list[Paper], user_id: int) -> dict:
    """Nodes for the given papers; edges where one paper's stored references
    match another's identity keys."""
    paper_ids = [p.id for p in papers]
    index = identifier_index(papers)

    states = dict(
        db.execute(
            select(ReadingState.paper_id, ReadingState.status).where(
                ReadingState.user_id == user_id,
                ReadingState.paper_id.in_(paper_ids),
            )
        ).all()
    )
    has_refs = set(
        db.scalars(
            select(PaperReference.paper_id.distinct()).where(
                PaperReference.paper_id.in_(paper_ids)
            )
        )
    )
    retractions = integrity.retractions_for(db, paper_ids)
    metrics = integrity.citation_metrics_for(db, paper_ids)

    edges = set()
    if paper_ids:
        for ref in db.scalars(
            select(PaperReference).where(PaperReference.paper_id.in_(paper_ids))
        ):
            target = resolve_reference(ref, index)
            if target and target != ref.paper_id:
                edges.add((ref.paper_id, target))

    return {
        "nodes": [
            {
                "id": p.id,
                "title": p.title,
                "year": p.year,
                "reading_status": getattr(states.get(p.id), "value", "unread"),
                "has_references": p.id in has_refs,
                "retracted": retractions.get(p.id) is not None
                and retractions[p.id].status == RetractionStatus.retracted,
                "cited_by_count": metrics[p.id].cited_by_count if p.id in metrics else None,
            }
            for p in papers
        ],
        "edges": [{"source": s, "target": t} for s, t in sorted(edges)],
    }
