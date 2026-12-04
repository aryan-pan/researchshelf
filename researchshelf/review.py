"""Systematic review: screening state, conflicts, agreement and PRISMA.

Screening runs in two stages over a project's papers: ``ta`` (title and
abstract) and then ``ft`` (full text, only for papers included at ``ta``).
Each editor records a decision — include, exclude or maybe — with an
exclusion reason. With single screening one decision settles a paper; with
dual screening it takes two reviewers who agree, anything else (a
disagreement, or a "maybe") is a conflict until someone resolves it. A
resolution always wins over the votes.

While dual screening, reviewers are blind: someone sees the others'
decisions on a paper only after recording their own, or once the paper is
in conflict or resolved.
"""

import json
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import domains, integrity
from .models import (
    Paper,
    ProjectPaper,
    ReviewProtocol,
    ScreeningDecision,
    ScreeningResolution,
    User,
)

STAGES = ("ta", "ft")
DECISIONS = ("include", "exclude", "maybe")


@dataclass
class PaperState:
    status: str  # unscreened | awaiting | maybe | conflict | include | exclude
    final: str | None = None
    reason: str = ""
    resolved: bool = False
    votes: list[ScreeningDecision] = field(default_factory=list)


def protocol_for(db: Session, project_id: int) -> ReviewProtocol | None:
    return db.scalar(select(ReviewProtocol).where(ReviewProtocol.project_id == project_id))


def exclusion_reasons(db: Session, project_id: int, protocol: ReviewProtocol | None) -> list[str]:
    if protocol is not None:
        try:
            reasons = json.loads(protocol.exclusion_reasons_json or "[]")
        except ValueError:
            reasons = []
        if reasons:
            return [str(r) for r in reasons]
    return list(domains.domain_of(db, project_id).exclusion_reasons)


def _state(
    votes: list[ScreeningDecision], resolution: ScreeningResolution | None, dual: bool
) -> PaperState:
    if resolution is not None:
        return PaperState(resolution.decision, resolution.decision, resolution.reason, True, votes)
    if not votes:
        return PaperState("unscreened", votes=votes)
    if not dual:
        latest = max(votes, key=lambda v: v.updated_at)
        if latest.decision == "maybe":
            return PaperState("maybe", votes=votes)
        return PaperState(latest.decision, latest.decision, latest.reason, votes=votes)
    if len(votes) < 2:
        return PaperState("awaiting", votes=votes)
    decisions = {v.decision for v in votes}
    if len(decisions) == 1 and "maybe" not in decisions:
        final = decisions.pop()
        reasons = Counter(v.reason for v in votes if v.reason)
        reason = reasons.most_common(1)[0][0] if reasons else ""
        return PaperState(final, final, reason, votes=votes)
    return PaperState("conflict", votes=votes)


def project_paper_ids(db: Session, project_id: int) -> list[int]:
    return list(
        db.scalars(
            select(ProjectPaper.paper_id)
            .where(ProjectPaper.project_id == project_id)
            .order_by(ProjectPaper.added_at, ProjectPaper.id)
        )
    )


def states(db: Session, project_id: int, stage: str, dual: bool) -> dict[int, PaperState]:
    """Screening state of every project paper eligible for ``stage``."""
    paper_ids = project_paper_ids(db, project_id)
    if stage == "ft":
        ta = states(db, project_id, "ta", dual)
        paper_ids = [pid for pid in paper_ids if ta[pid].final == "include"]
    votes: dict[int, list[ScreeningDecision]] = {}
    for vote in db.scalars(
        select(ScreeningDecision).where(
            ScreeningDecision.project_id == project_id, ScreeningDecision.stage == stage
        )
    ):
        votes.setdefault(vote.paper_id, []).append(vote)
    resolutions = {
        r.paper_id: r
        for r in db.scalars(
            select(ScreeningResolution).where(
                ScreeningResolution.project_id == project_id,
                ScreeningResolution.stage == stage,
            )
        )
    }
    return {
        pid: _state(votes.get(pid, []), resolutions.get(pid), dual) for pid in paper_ids
    }


def records(db: Session, user: User, project_id: int, stage: str, dual: bool) -> list[dict]:
    by_paper = states(db, project_id, stage, dual)
    papers = {
        p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_(list(by_paper))))
    }
    names = {
        u.id: u.name
        for u in db.scalars(
            select(User).where(
                User.id.in_({v.user_id for s in by_paper.values() for v in s.votes})
            )
        )
    }
    retracted = integrity.retracted_ids(db, list(papers))
    out = []
    for pid, state in by_paper.items():
        paper = papers[pid]
        mine = next((v for v in state.votes if v.user_id == user.id), None)
        visible = (
            not dual or mine is not None or state.status in ("conflict",) or state.resolved
        )
        out.append({
            "paper_id": pid,
            "title": paper.title,
            "authors": paper.authors,
            "year": paper.year,
            "venue": paper.venue,
            "doi": paper.doi,
            "abstract": paper.abstract,
            "has_pdf": bool(paper.file_path),
            "retracted": pid in retracted,
            "status": state.status,
            "final": state.final,
            "final_reason": state.reason,
            "resolved": state.resolved,
            "vote_count": len(state.votes),
            "mine": (
                {"decision": mine.decision, "reason": mine.reason, "note": mine.note}
                if mine else None
            ),
            "votes": [
                {
                    "user_id": v.user_id,
                    "user_name": names.get(v.user_id, "Former member"),
                    "decision": v.decision,
                    "reason": v.reason,
                    "note": v.note,
                }
                for v in sorted(state.votes, key=lambda v: v.id)
            ] if visible else [],
        })
    return out


def agreement(db: Session, project_id: int, stage: str) -> dict:
    """Inter-rater agreement over papers two reviewers both screened:
    percent agreement and Cohen's kappa (the reviewer with the lower id as
    rater A), on include / exclude / maybe."""
    votes: dict[int, list[ScreeningDecision]] = {}
    for vote in db.scalars(
        select(ScreeningDecision)
        .where(ScreeningDecision.project_id == project_id, ScreeningDecision.stage == stage)
        .order_by(ScreeningDecision.user_id)
    ):
        votes.setdefault(vote.paper_id, []).append(vote)
    pairs = [(v[0].decision, v[1].decision) for v in votes.values() if len(v) >= 2]
    if not pairs:
        return {"pairs": 0, "percent_agreement": None, "kappa": None}
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    first = Counter(a for a, _ in pairs)
    second = Counter(b for _, b in pairs)
    expected = sum(first[c] * second[c] for c in DECISIONS) / (n * n)
    kappa = None if expected >= 1 else round((observed - expected) / (1 - expected), 3)
    return {"pairs": n, "percent_agreement": round(observed * 100, 1), "kappa": kappa}


def prisma(db: Session, project_id: int) -> dict:
    """The PRISMA 2020 flow counts for the project as it stands."""
    protocol = protocol_for(db, project_id)
    dual = bool(protocol and protocol.dual_screening)
    ta = states(db, project_id, "ta", dual)
    ft = states(db, project_id, "ft", dual)
    from . import searches

    logged = searches.prisma_parts(db, project_id)
    duplicates = (protocol.duplicates_removed if protocol else 0) + logged["duplicates"]
    other = (protocol.records_other_sources if protocol else 0) + sum(
        s["records"] for s in logged["sources"] if s["kind"] == "other")
    ft_reasons = Counter(
        s.reason or "No reason given" for s in ft.values() if s.final == "exclude"
    )
    return {
        "identified": len(ta) + duplicates,
        "from_other_sources": other,
        "duplicates_removed": duplicates,
        "screened": len(ta),
        "screen_excluded": sum(s.final == "exclude" for s in ta.values()),
        "screen_pending": sum(s.final is None for s in ta.values()),
        "fulltext_assessed": len(ft),
        "fulltext_excluded": sum(s.final == "exclude" for s in ft.values()),
        "fulltext_pending": sum(s.final is None for s in ft.values()),
        "fulltext_exclusion_reasons": [
            {"reason": reason, "count": count} for reason, count in ft_reasons.most_common()
        ],
        "included": sum(s.final == "include" for s in ft.values()),
        "conflicts": {
            "ta": sum(s.status == "conflict" for s in ta.values()),
            "ft": sum(s.status == "conflict" for s in ft.values()),
        },
        "sources": logged["sources"],
        "pending_duplicates": logged["pending_duplicates"],
        "dedupe_method": logged["dedupe_method"],
    }


def included_ids(db: Session, project_id: int) -> set[int]:
    protocol = protocol_for(db, project_id)
    dual = bool(protocol and protocol.dual_screening)
    return {pid for pid, s in states(db, project_id, "ft", dual).items() if s.final == "include"}


def delete_project_review(db: Session, project_id: int) -> None:
    from .models import MatrixCell, MatrixColumn, ProjectDomain

    for model in (ScreeningDecision, ScreeningResolution, ReviewProtocol, ProjectDomain):
        for row in db.scalars(select(model).where(model.project_id == project_id)):
            db.delete(row)
    columns = list(db.scalars(select(MatrixColumn).where(MatrixColumn.project_id == project_id)))
    if columns:
        for cell in db.scalars(
            select(MatrixCell).where(MatrixCell.column_id.in_([c.id for c in columns]))
        ):
            db.delete(cell)
        for column in columns:
            db.delete(column)


def repoint_paper(db: Session, keep_id: int, merged_id: int) -> None:
    """After a duplicate merge: the keeper takes the merged paper's votes,
    resolutions and matrix cells wherever it has none of its own."""
    from .models import MatrixCell

    keyed = (
        (ScreeningDecision, lambda r: (r.project_id, r.stage, r.user_id)),
        (ScreeningResolution, lambda r: (r.project_id, r.stage)),
        (MatrixCell, lambda r: (r.column_id,)),
    )
    for model, key in keyed:
        held = {key(r) for r in db.scalars(select(model).where(model.paper_id == keep_id))}
        for row in db.scalars(select(model).where(model.paper_id == merged_id)):
            if key(row) in held:
                db.delete(row)
            else:
                row.paper_id = keep_id
