"""Global paper search: query arXiv and OpenAlex by free text and return
combined results to add to a library. This keeps discovery inside
ResearchShelf — the one workflow step that used to mean leaving for a
publisher or Google Scholar tab. External calls fail soft (empty list)."""

import re
from itertools import zip_longest

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import discovery
from ..deps import get_current_user, get_db
from ..models import User
from ..schemas import SearchResult
from ..server_settings import get_setting

router = APIRouter(prefix="/api", tags=["search"])

_NORM = re.compile(r"[^a-z0-9]")


def _key(result: dict) -> str:
    if result.get("arxiv_id"):
        return f"arxiv:{result['arxiv_id']}"
    if result.get("doi"):
        return f"doi:{result['doi'].lower()}"
    return "title:" + _NORM.sub("", (result.get("title") or "").lower())[:60]


@router.get("/search", response_model=list[SearchResult])
def search_papers(
    q: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Search arXiv and OpenAlex; interleave and de-duplicate by identifier
    or title so both sources show near the top. Short queries return
    nothing rather than flooding the services."""
    q = q.strip()
    if len(q) < 3:
        return []
    email = get_setting(db, "contact_email")
    arxiv = discovery.fetch_arxiv([q], max_results=12)
    openalex = discovery.fetch_openalex([q], email=email, max_results=12)

    seen: set[str] = set()
    merged: list[dict] = []
    for pair in zip_longest(arxiv, openalex):
        for result in pair:
            if result is None or not result.get("title"):
                continue
            key = _key(result)
            if key in seen:
                continue
            seen.add(key)
            merged.append(result)
    return merged[:24]
