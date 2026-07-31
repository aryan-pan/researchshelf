"""Citation-chain gaps for a project.

Every reference row the server has extracted points at some work. A work
that several of a project's papers cite, and that no library the caller can
read holds, is a hole in the reading list — the paper you would have found
by walking those bibliographies by hand. Gaps come out of stored
`PaperReference` rows alone (no external lookups), and works are identified
with `citations.match_keys`, the same DOI/arXiv/title matching that resolves
citation-graph edges, so a DOI-carrying reference and a title-only one for
the same work count once.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .citations import match_keys
from .deps import accessible_library_ids
from .models import Paper, PaperReference, Project, ProjectPaper, User


def _owned_keys(db: Session, user: User) -> set[str]:
    """Identity keys of every paper the caller can already read."""
    query = select(Paper.doi, Paper.arxiv_id, Paper.title)
    library_ids = accessible_library_ids(db, user)
    if library_ids is not None:
        query = query.where(Paper.library_id.in_(library_ids))
    keys: set[str] = set()
    for doi, arxiv_id, title in db.execute(query):
        keys.update(match_keys(doi, arxiv_id, title))
    return keys


def _group_references(refs: list[PaperReference]) -> list[list[PaperReference]]:
    """Union-find over identity keys: references sharing any key describe the
    same work, so a DOI and a bare title collapse into one group."""
    parent: dict[int, int] = {ref.id: ref.id for ref in refs}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        parent[find(b)] = find(a)

    seen: dict[str, int] = {}
    for ref in refs:
        for key in match_keys(ref.doi, ref.arxiv_id, ref.title):
            if key in seen:
                union(seen[key], ref.id)
            else:
                seen[key] = ref.id

    groups: dict[int, list[PaperReference]] = {}
    for ref in refs:
        groups.setdefault(find(ref.id), []).append(ref)
    return list(groups.values())


def _describe(group: list[PaperReference]) -> dict:
    """One actionable record for a group: the identifiers any member carries
    and the longest title seen, since reference lists vary in completeness."""
    doi = next((ref.doi for ref in group if ref.doi), None)
    arxiv_id = next((ref.arxiv_id for ref in group if ref.arxiv_id), None)
    year = next((ref.year for ref in group if ref.year), None)
    title = max((ref.title or "" for ref in group), key=len)
    return {"doi": doi, "arxiv_id": arxiv_id, "year": year, "title": title}


def citation_gaps(
    db: Session, user: User, project: Project, min_shared: int = 2
) -> list[dict]:
    """Works cited by at least `min_shared` of the project's papers that the
    caller does not have, most-cited first."""
    papers = {
        paper_id: title
        for paper_id, title in db.execute(
            select(Paper.id, Paper.title)
            .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
            .where(ProjectPaper.project_id == project.id)
        )
    }
    if not papers:
        return []

    refs = [
        ref
        for ref in db.scalars(
            select(PaperReference)
            .where(PaperReference.paper_id.in_(papers))
            .order_by(PaperReference.id)
        )
        if match_keys(ref.doi, ref.arxiv_id, ref.title)
    ]

    owned = _owned_keys(db, user)
    gaps = []
    for group in _group_references(refs):
        keys = {
            key
            for ref in group
            for key in match_keys(ref.doi, ref.arxiv_id, ref.title)
        }
        if keys & owned:
            continue
        citing_ids = sorted({ref.paper_id for ref in group})
        if len(citing_ids) < min_shared:
            continue
        gaps.append(
            {
                **_describe(group),
                "key": sorted(keys)[0],
                "citing_count": len(citing_ids),
                "citing_papers": [
                    {"id": paper_id, "title": papers[paper_id]} for paper_id in citing_ids
                ],
            }
        )
    gaps.sort(key=lambda gap: (-gap["citing_count"], gap["title"].lower()))
    return gaps
