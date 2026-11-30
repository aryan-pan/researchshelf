"""A project's claim ledger: assertions and the evidence for and against
them. Viewing needs project viewer; writing needs project editor. Linking
evidence additionally needs read access to the library it lives in."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..claims import claims_for, delete_claim
from ..deps import get_current_user, get_db, get_paper_with_role, get_project_with_role
from ..models import (
    Annotation,
    ClaimEvidence,
    ClaimStance,
    Project,
    ProjectClaim,
    Role,
    User,
)
from ..schemas import ClaimEvidenceIn, ClaimEvidencePatch, ClaimIn, ClaimOut

router = APIRouter(prefix="/api/projects", tags=["claims"])


def _get_claim(db: Session, project: Project, claim_id: int) -> ProjectClaim:
    claim = db.get(ProjectClaim, claim_id)
    if claim is None or claim.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Claim not found")
    return claim


def _claim_out(db: Session, user: User, project: Project, claim_id: int) -> dict:
    return next(c for c in claims_for(db, user, project) if c["id"] == claim_id)


def _clean_text(text: str) -> str:
    text = text.strip()
    if not text:
        raise HTTPException(422, "A claim needs some text")
    return text


@router.get("/{project_id}/claims", response_model=list[ClaimOut])
def list_claims(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    return claims_for(db, user, project)


@router.post("/{project_id}/claims", response_model=ClaimOut, status_code=201)
def create_claim(
    project_id: int,
    req: ClaimIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    claim = ProjectClaim(project_id=project.id, text=_clean_text(req.text), created_by=user.id)
    db.add(claim)
    db.commit()
    return _claim_out(db, user, project, claim.id)


@router.patch("/{project_id}/claims/{claim_id}", response_model=ClaimOut)
def update_claim(
    project_id: int,
    claim_id: int,
    req: ClaimIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    claim = _get_claim(db, project, claim_id)
    claim.text = _clean_text(req.text)
    db.commit()
    return _claim_out(db, user, project, claim.id)


@router.delete("/{project_id}/claims/{claim_id}", status_code=204)
def remove_claim(
    project_id: int,
    claim_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    delete_claim(db, _get_claim(db, project, claim_id))
    db.commit()


@router.post(
    "/{project_id}/claims/{claim_id}/evidence", response_model=ClaimOut, status_code=201
)
def add_evidence(
    project_id: int,
    claim_id: int,
    req: ClaimEvidenceIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Link a highlight or a whole paper the caller can read. Linking the
    same one again updates its stance and note instead of duplicating it."""
    project = get_project_with_role(db, user, project_id, Role.editor)
    claim = _get_claim(db, project, claim_id)
    if (req.annotation_id is None) == (req.paper_id is None):
        raise HTTPException(
            422,
            "Link exactly one of annotation_id or paper_id",
        )
    if req.annotation_id is not None:
        annotation = db.get(Annotation, req.annotation_id)
        if annotation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Highlight not found")
        try:
            get_paper_with_role(db, user, annotation.paper_id, Role.viewer)
        except HTTPException as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Highlight not found") from exc
        match = ClaimEvidence.annotation_id == annotation.id
        target = {"annotation_id": annotation.id}
    else:
        paper = get_paper_with_role(db, user, req.paper_id, Role.viewer)
        match = ClaimEvidence.paper_id == paper.id
        target = {"paper_id": paper.id}

    link = db.scalar(select(ClaimEvidence).where(ClaimEvidence.claim_id == claim.id, match))
    if link is None:
        link = ClaimEvidence(claim_id=claim.id, created_by=user.id, **target)
        db.add(link)
    link.stance = ClaimStance(req.stance)
    link.note = req.note.strip()
    db.commit()
    return _claim_out(db, user, project, claim.id)


def _get_link(db: Session, claim: ProjectClaim, evidence_id: int) -> ClaimEvidence:
    link = db.get(ClaimEvidence, evidence_id)
    if link is None or link.claim_id != claim.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evidence not found")
    return link


@router.patch("/{project_id}/claims/{claim_id}/evidence/{evidence_id}", response_model=ClaimOut)
def update_evidence(
    project_id: int,
    claim_id: int,
    evidence_id: int,
    req: ClaimEvidencePatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    claim = _get_claim(db, project, claim_id)
    link = _get_link(db, claim, evidence_id)
    if req.stance is not None:
        link.stance = ClaimStance(req.stance)
    if req.note is not None:
        link.note = req.note.strip()
    db.commit()
    return _claim_out(db, user, project, claim.id)


@router.delete("/{project_id}/claims/{claim_id}/evidence/{evidence_id}", status_code=204)
def remove_evidence(
    project_id: int,
    claim_id: int,
    evidence_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = get_project_with_role(db, user, project_id, Role.editor)
    claim = _get_claim(db, project, claim_id)
    db.delete(_get_link(db, claim, evidence_id))
    db.commit()
