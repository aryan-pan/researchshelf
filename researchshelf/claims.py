"""The claim ledger: a project's assertions, each tied to the highlights and
papers that support or contradict it.

Evidence lives in libraries, claims live in projects, and a project can be
shared with people who cannot read every library it draws on. So what a
caller sees of a link depends on them: the link and its stance always show,
the quote, page and file details only when the caller can read the library
the evidence is in. Bibliographic details of an unreadable paper show only
if the paper is in the project, where collaborators already see them.

Rows here point at projects, annotations and papers. SQLite reuses row ids,
so every path that deletes or merges one of those parents calls into the
lifecycle helpers below rather than leaving links that would re-attach to
whatever row takes the id next.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .deps import accessible_library_ids
from .models import (
    Annotation,
    ClaimEvidence,
    Paper,
    Project,
    ProjectClaim,
    ProjectPaper,
    User,
)

# ---------- lifecycle ----------


def delete_claim(db: Session, claim: ProjectClaim) -> None:
    for link in db.scalars(select(ClaimEvidence).where(ClaimEvidence.claim_id == claim.id)):
        db.delete(link)
    db.delete(claim)


def delete_project_claims(db: Session, project_id: int) -> None:
    for claim in db.scalars(select(ProjectClaim).where(ProjectClaim.project_id == project_id)):
        delete_claim(db, claim)


def delete_annotation_evidence(db: Session, annotation_id: int) -> None:
    for link in db.scalars(
        select(ClaimEvidence).where(ClaimEvidence.annotation_id == annotation_id)
    ):
        db.delete(link)


def delete_paper_evidence(db: Session, paper_id: int) -> None:
    for link in db.scalars(select(ClaimEvidence).where(ClaimEvidence.paper_id == paper_id)):
        db.delete(link)


def repoint_paper_evidence(db: Session, keep_id: int, merged_id: int) -> None:
    """Whole-paper links follow a merged duplicate to the keeper; a claim
    that already cites the keeper keeps its own link and drops the other.
    Highlight links need nothing: they reach their paper through the
    annotation, which the merge re-points."""
    has_keeper = set(
        db.scalars(select(ClaimEvidence.claim_id).where(ClaimEvidence.paper_id == keep_id))
    )
    for link in db.scalars(select(ClaimEvidence).where(ClaimEvidence.paper_id == merged_id)):
        if link.claim_id in has_keeper:
            db.delete(link)
        else:
            link.paper_id = keep_id
            has_keeper.add(link.claim_id)


# ---------- reading ----------


def _evidence_out(
    link: ClaimEvidence,
    annotation: Annotation | None,
    paper: Paper,
    readable: set[int] | None,
    project_paper_ids: set[int],
    names: dict[int, str],
) -> dict:
    out = {
        "id": link.id,
        "kind": "highlight" if link.annotation_id is not None else "paper",
        "stance": link.stance.value,
        "note": link.note,
        "annotation_id": link.annotation_id,
        "paper_id": paper.id,
        "library_id": paper.library_id,
        "title": paper.title or "Untitled",
        "authors": paper.authors,
        "year": paper.year,
        "page": annotation.page if annotation else None,
        "quote": annotation.quote if annotation else "",
        "color": annotation.color if annotation else "",
        "openable": True,
        "added_by": names.get(link.created_by, ""),
        "created_at": link.created_at,
    }
    if readable is None or paper.library_id in readable:
        return out
    out.update(
        annotation_id=None,
        library_id=None,
        page=None,
        quote="",
        color="",
        openable=False,
    )
    if paper.id not in project_paper_ids:
        out.update(paper_id=None, title="", authors=[], year=None)
    return out


def claims_for(db: Session, user: User, project: Project) -> list[dict]:
    """Every claim in the project with its evidence, redacted for `user`."""
    claims = db.scalars(
        select(ProjectClaim)
        .where(ProjectClaim.project_id == project.id)
        .order_by(ProjectClaim.created_at, ProjectClaim.id)
    ).all()
    if not claims:
        return []
    links = db.scalars(
        select(ClaimEvidence)
        .where(ClaimEvidence.claim_id.in_([c.id for c in claims]))
        .order_by(ClaimEvidence.created_at, ClaimEvidence.id)
    ).all()
    annotation_ids = {link.annotation_id for link in links if link.annotation_id is not None}
    annotations = {
        a.id: a
        for a in db.scalars(select(Annotation).where(Annotation.id.in_(annotation_ids)))
    }
    paper_ids = {link.paper_id for link in links if link.paper_id is not None}
    paper_ids |= {a.paper_id for a in annotations.values()}
    papers = {p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_(paper_ids)))}
    user_ids = {c.created_by for c in claims} | {link.created_by for link in links}
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(user_ids))).all())
    project_paper_ids = set(
        db.scalars(select(ProjectPaper.paper_id).where(ProjectPaper.project_id == project.id))
    )
    readable_ids = accessible_library_ids(db, user)
    readable = None if readable_ids is None else set(readable_ids)

    by_claim: dict[int, list[dict]] = {}
    for link in links:
        annotation = annotations.get(link.annotation_id) if link.annotation_id else None
        paper_id = annotation.paper_id if annotation else link.paper_id
        paper = papers.get(paper_id) if paper_id is not None else None
        if paper is None:
            continue
        by_claim.setdefault(link.claim_id, []).append(
            _evidence_out(link, annotation, paper, readable, project_paper_ids, names)
        )
    return [
        {
            "id": claim.id,
            "project_id": claim.project_id,
            "text": claim.text,
            "created_by": claim.created_by,
            "author": names.get(claim.created_by, ""),
            "created_at": claim.created_at,
            "updated_at": claim.updated_at,
            "evidence": by_claim.get(claim.id, []),
        }
        for claim in claims
    ]


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def claims_markdown(db: Session, user: User, project: Project) -> list[str]:
    """The ledger as brief sections, under the same redaction as the API.
    Empty when the project has no claims."""
    claims = claims_for(db, user, project)
    if not claims:
        return []
    lines = [f"## Claims ({len(claims)})\n"]
    for claim in claims:
        block = [f"### {_one_line(claim['text'])}\n"]
        for item in claim["evidence"]:
            label = "Supports" if item["stance"] == "supports" else "Contradicts"
            if not item["openable"]:
                source = "evidence in a library you cannot access"
                if item["title"]:
                    source += f" ({item['title']})"
                entry = f"- {label}: {source}"
            else:
                where = item["title"] + (f" ({item['year']})" if item["year"] else "")
                if item["page"]:
                    where += f", p. {item['page']}"
                if item["kind"] == "highlight":
                    entry = f"- {label}: “{_one_line(item['quote'])}” — {where}"
                else:
                    entry = f"- {label}: {where} (whole paper)"
            if item["note"].strip():
                entry += f" — note: {_one_line(item['note'])}"
            block.append(entry)
        if not claim["evidence"]:
            block.append("- No evidence linked yet.")
        lines.append("\n".join(block) + "\n")
    return lines
