"""Evidence synthesis endpoints: meta-analyses with their studies and pooled
results, and risk-of-bias assessments with consensus. Viewers read; editors
enter data and judgments. See ``synthesis``."""

import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import grade, review, richtext, synthesis, teamwork
from ..deps import get_current_user, get_db, get_project_with_role
from ..models import (
    GradeAssessment,
    MetaAnalysis,
    MetaStudy,
    Project,
    RobAssessment,
    RobConsensus,
    Role,
    User,
)
from ..schemas import (
    GradeIn,
    MetaAnalysisIn,
    MetaAnalysisPatch,
    MetaStudyIn,
    RobAssessmentIn,
    RobConsensusIn,
)

router = APIRouter(prefix="/api", tags=["synthesis"])


def _study_papers(db: Session, user: User, project: Project) -> list[dict]:
    """The papers a synthesis draws on: the review's included set when the
    project runs a systematic review with inclusions, else all its papers.
    Titles of papers the caller can't read are withheld."""
    ids = review.project_paper_ids(db, project.id)
    protocol = review.protocol_for(db, project.id)
    if protocol and protocol.enabled:
        included = review.included_ids(db, project.id)
        if included:
            ids = [i for i in ids if i in included]
    papers = teamwork.Papers(db, user)
    out = []
    for paper_id in ids:
        known = papers.get(paper_id)
        out.append({"id": paper_id, "title": known["title"] if known else "A paper you can't open"})
    return out


def _titles(papers: list[dict]) -> dict[int, str]:
    return {p["id"]: p["title"] for p in papers}


def _analysis(db: Session, user: User, analysis_id: int, minimum: Role):
    analysis = db.get(MetaAnalysis, analysis_id)
    if analysis is None:
        raise HTTPException(404, "Meta-analysis not found")
    project = get_project_with_role(db, user, analysis.project_id, minimum)
    return analysis, project


def _rob_overall(db: Session, project_id: int) -> dict[int, str]:
    """Each paper's final overall risk of bias, from whichever tool judged it."""
    rob: dict[int, str] = {}
    for tool in synthesis.ROB_TOOLS:
        for pid, final in synthesis.final_judgments(db, project_id, tool).items():
            if final["overall"]:
                rob[pid] = final["overall"]
    return rob


def _out(db: Session, user: User, project: Project, analysis: MetaAnalysis) -> dict:
    papers = _study_papers(db, user, project)
    rob = _rob_overall(db, project.id)
    titles = _titles(papers)
    teamwork_papers = teamwork.Papers(db, user)
    for row in db.scalars(select(MetaStudy.paper_id).where(MetaStudy.analysis_id == analysis.id)):
        if row not in titles:
            known = teamwork_papers.get(row)
            titles[row] = known["title"] if known else "A paper you can't open"
    return synthesis.analysis_out(db, analysis, titles, rob)


# ---------------------------------------------------------------- meta-analysis


@router.get("/projects/{project_id}/meta-analyses")
def list_analyses(project_id: int, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    rows = db.scalars(select(MetaAnalysis).where(MetaAnalysis.project_id == project.id)
                      .order_by(MetaAnalysis.id)).all()
    return {
        "analyses": [_out(db, user, project, a) for a in rows],
        "papers": _study_papers(db, user, project),
        "measures": [{"id": k, "label": v["label"], "data": v["data"], "ratio": v["ratio"]}
                     for k, v in synthesis.MEASURES.items()],
        "docx": richtext.docx_available(),
    }


@router.post("/projects/{project_id}/meta-analyses", status_code=201)
def create_analysis(project_id: int, body: MetaAnalysisIn, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.editor)
    methods = {k: getattr(body, k) for k in ("tau2_method", "hksj", "pooling")}
    analysis = MetaAnalysis(project_id=project.id, created_by=user.id,
                            **body.model_dump(exclude=set(methods)))
    db.add(analysis)
    db.flush()
    synthesis.set_methods(db, analysis, **methods)
    db.commit()
    return _out(db, user, project, analysis)


@router.patch("/meta-analyses/{analysis_id}")
def update_analysis(analysis_id: int, body: MetaAnalysisPatch, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    analysis, project = _analysis(db, user, analysis_id, Role.editor)
    changes = body.model_dump(exclude_unset=True)
    methods = {k: changes.pop(k) for k in ("tau2_method", "hksj", "pooling")
               if changes.get(k) is not None}
    changes = {k: v for k, v in changes.items() if v is not None}
    for key, value in changes.items():
        setattr(analysis, key, value)
    if methods:
        synthesis.set_methods(db, analysis, **methods)
    db.commit()
    return _out(db, user, project, analysis)


@router.delete("/meta-analyses/{analysis_id}", status_code=204)
def delete_analysis(analysis_id: int, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    analysis, _ = _analysis(db, user, analysis_id, Role.editor)
    synthesis.delete_analysis(db, analysis)
    db.commit()


@router.put("/meta-analyses/{analysis_id}/studies/{paper_id}")
def put_study(analysis_id: int, paper_id: int, body: MetaStudyIn,
              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    analysis, project = _analysis(db, user, analysis_id, Role.editor)
    if paper_id not in review.project_paper_ids(db, project.id):
        raise HTTPException(422, "That paper isn't in this project.")
    row = db.scalar(select(MetaStudy).where(MetaStudy.analysis_id == analysis.id,
                                            MetaStudy.paper_id == paper_id))
    if row is None:
        count = len(db.scalars(select(MetaStudy.id).where(
            MetaStudy.analysis_id == analysis.id)).all())
        row = MetaStudy(analysis_id=analysis.id, paper_id=paper_id, position=count)
        db.add(row)
    row.label = body.label.strip()
    row.inputs_json = json.dumps(body.inputs)
    row.updated_by = user.id
    db.commit()
    return _out(db, user, project, analysis)


@router.delete("/meta-analyses/{analysis_id}/studies/{paper_id}")
def delete_study(analysis_id: int, paper_id: int, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    analysis, project = _analysis(db, user, analysis_id, Role.editor)
    row = db.scalar(select(MetaStudy).where(MetaStudy.analysis_id == analysis.id,
                                            MetaStudy.paper_id == paper_id))
    if row is not None:
        db.delete(row)
        db.commit()
    return _out(db, user, project, analysis)


@router.get("/meta-analyses/{analysis_id}/studies.csv", response_class=PlainTextResponse)
def studies_csv(analysis_id: int, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    analysis, project = _analysis(db, user, analysis_id, Role.viewer)
    data = _out(db, user, project, analysis)
    keys = sorted({k for s in data["studies"] for k in s["inputs"] if k != "mode"})
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["study", "paper_id", *keys, "estimate", "ci_lower", "ci_upper",
                     "weight_percent", "risk_of_bias", "problem"])
    for s in data["studies"]:
        writer.writerow([s["label"], s["paper_id"], *(s["inputs"].get(k, "") for k in keys),
                         s["estimate"], s["lower"], s["upper"], s["weight"], s["rob"] or "",
                         s["error"]])
    pooled = data["pooled"]
    if pooled:
        writer.writerow([f"Pooled ({data['model']}, k={pooled['k']})", "", *([""] * len(keys)),
                         pooled["estimate"], pooled["lower"], pooled["upper"], 100, "", ""])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="meta-analysis-{analysis.id}.csv"'})


# ---------------------------------------------------------------- GRADE


def _grade(db: Session, analysis: dict) -> dict:
    return grade.assessment_out(grade.row_for(db, analysis["id"]), analysis)


@router.get("/meta-analyses/{analysis_id}/grade")
def get_grade(analysis_id: int, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    analysis, project = _analysis(db, user, analysis_id, Role.viewer)
    return _grade(db, _out(db, user, project, analysis))


@router.put("/meta-analyses/{analysis_id}/grade")
def put_grade(analysis_id: int, body: GradeIn, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    """Save the GRADE rating. Domains left out of ``ratings`` keep following
    the suggestion worked out from the analysis."""
    analysis, project = _analysis(db, user, analysis_id, Role.editor)
    row = grade.row_for(db, analysis.id)
    if row is None:
        row = GradeAssessment(analysis_id=analysis.id)
        db.add(row)
    row.start = body.start
    row.ratings_json = json.dumps(grade.clean_ratings(body.ratings))
    row.importance = body.importance
    row.comment = body.comment.strip()
    row.updated_by = user.id
    db.commit()
    return _grade(db, _out(db, user, project, analysis))


def _sof(db: Session, user: User, project: Project) -> tuple[list[dict], str]:
    rows = db.scalars(select(MetaAnalysis).where(MetaAnalysis.project_id == project.id)
                      .order_by(MetaAnalysis.id)).all()
    analyses = [_out(db, user, project, a) for a in rows]
    grades = {a["id"]: _grade(db, a) for a in analyses}
    protocol = review.protocol_for(db, project.id)
    return grade.sof_rows(analyses, grades), (protocol.question if protocol else "") or ""


@router.get("/projects/{project_id}/summary-of-findings")
def summary_of_findings(project_id: int, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    rows, question = _sof(db, user, project)
    return {"rows": rows, "question": question, "docx": richtext.docx_available()}


@router.get("/projects/{project_id}/summary-of-findings.html", response_class=HTMLResponse)
def summary_of_findings_html(project_id: int, db: Session = Depends(get_db),
                             user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    rows, question = _sof(db, user, project)
    return HTMLResponse(grade.sof_html(project.name, question, rows), headers={
        "Content-Disposition": 'attachment; filename="summary-of-findings.html"'})


@router.get("/projects/{project_id}/summary-of-findings.docx")
def summary_of_findings_docx(project_id: int, db: Session = Depends(get_db),
                             user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    if not richtext.docx_available():
        raise HTTPException(422, "Word export needs the optional python-docx package "
                                 "(pip install \"researchshelf[docx]\"). The HTML table "
                                 "opens in Word too.")
    rows, question = _sof(db, user, project)
    return Response(grade.sof_docx(project.name, question, rows), headers={
        "Content-Disposition": 'attachment; filename="summary-of-findings.docx"'},
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


# ---------------------------------------------------------------- risk of bias


def _tool(tool: str) -> str:
    if tool not in synthesis.ROB_TOOLS:
        raise HTTPException(422, "tool must be one of " + ", ".join(synthesis.ROB_TOOLS))
    return tool


@router.get("/projects/{project_id}/risk-of-bias")
def risk_of_bias(project_id: int, tool: str = "rob2", db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    """Each study's assessments. Others' judgments stay hidden from a
    reviewer until they have assessed that study themselves."""
    project = get_project_with_role(db, user, project_id, Role.viewer)
    tool = _tool(tool)
    names = teamwork.Names(db)
    finals = synthesis.final_judgments(db, project.id, tool)
    rows = []
    for paper in _study_papers(db, user, project):
        assessments = db.scalars(select(RobAssessment).where(
            RobAssessment.project_id == project.id, RobAssessment.paper_id == paper["id"],
            RobAssessment.tool == tool).order_by(RobAssessment.id)).all()
        mine = next((a for a in assessments if a.user_id == user.id), None)
        consensus = db.scalar(select(RobConsensus).where(
            RobConsensus.project_id == project.id, RobConsensus.paper_id == paper["id"],
            RobConsensus.tool == tool))
        others = [a for a in assessments if a.user_id != user.id]
        reveal = mine is not None or consensus is not None
        conflicts = []
        if len(assessments) > 1:
            judged = [json.loads(a.judgments_json or "{}") for a in assessments]
            for domain, _ in synthesis.ROB_TOOLS[tool]["domains"]:
                if len({j.get(domain) for j in judged}) > 1:
                    conflicts.append(domain)
        rows.append({
            "paper": paper,
            "mine": _assessment_out(mine, names) if mine else None,
            "others": [_assessment_out(a, names) for a in others] if reveal else [],
            "others_count": len(others),
            "conflicts": conflicts if reveal else [],
            "consensus": {
                "judgments": json.loads(consensus.judgments_json or "{}"),
                "overall": consensus.overall, "by": names.get(consensus.decided_by),
            } if consensus else None,
            "final": finals.get(paper["id"]),
        })
    return {"tool": synthesis.tool_out(tool),
            "tools": [synthesis.tool_out(t) for t in synthesis.ROB_TOOLS], "rows": rows}


def _assessment_out(row: RobAssessment, names: teamwork.Names) -> dict:
    return {
        "user_id": row.user_id, "by": names.get(row.user_id),
        "judgments": json.loads(row.judgments_json or "{}"),
        "notes": json.loads(row.notes_json or "{}"), "overall": row.overall,
        "updated_at": row.updated_at,
    }


def _rob_paper(db: Session, user: User, project_id: int, paper_id: int) -> Project:
    project = get_project_with_role(db, user, project_id, Role.editor)
    if paper_id not in review.project_paper_ids(db, project.id):
        raise HTTPException(422, "That paper isn't in this project.")
    return project


@router.put("/projects/{project_id}/risk-of-bias/{paper_id}")
def put_assessment(project_id: int, paper_id: int, body: RobAssessmentIn,
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = _rob_paper(db, user, project_id, paper_id)
    tool = _tool(body.tool)
    judgments = synthesis.clean_judgments(tool, body.judgments)
    row = db.scalar(select(RobAssessment).where(
        RobAssessment.project_id == project.id, RobAssessment.paper_id == paper_id,
        RobAssessment.tool == tool, RobAssessment.user_id == user.id))
    if row is None:
        row = RobAssessment(project_id=project.id, paper_id=paper_id, tool=tool, user_id=user.id)
        db.add(row)
    row.judgments_json = json.dumps(judgments)
    row.notes_json = json.dumps({k: v[:2000] for k, v in body.notes.items()
                                 if k in judgments or k == "overall"})
    row.overall = synthesis.overall_of(tool, judgments, body.overall)
    db.commit()
    return {"ok": True, "overall": row.overall}


@router.put("/projects/{project_id}/risk-of-bias/{paper_id}/consensus")
def put_consensus(project_id: int, paper_id: int, body: RobConsensusIn,
                  db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = _rob_paper(db, user, project_id, paper_id)
    tool = _tool(body.tool)
    judgments = synthesis.clean_judgments(tool, body.judgments)
    row = db.scalar(select(RobConsensus).where(
        RobConsensus.project_id == project.id, RobConsensus.paper_id == paper_id,
        RobConsensus.tool == tool))
    if row is None:
        row = RobConsensus(project_id=project.id, paper_id=paper_id, tool=tool)
        db.add(row)
    row.judgments_json = json.dumps(judgments)
    row.overall = synthesis.overall_of(tool, judgments, body.overall)
    row.decided_by = user.id
    db.commit()
    return {"ok": True, "overall": row.overall}


@router.get("/projects/{project_id}/risk-of-bias.csv", response_class=PlainTextResponse)
def risk_of_bias_csv(project_id: int, tool: str = "rob2", db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    project = get_project_with_role(db, user, project_id, Role.viewer)
    tool = _tool(tool)
    spec = synthesis.ROB_TOOLS[tool]
    finals = synthesis.final_judgments(db, project.id, tool)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["paper_id", "study", *(label for _, label in spec["domains"]), "overall"])
    for paper in _study_papers(db, user, project):
        final = finals.get(paper["id"])
        if final is None:
            continue
        writer.writerow([paper["id"], paper["title"],
                         *(final["judgments"].get(d, "") for d, _ in spec["domains"]),
                         final["overall"] or ""])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="risk-of-bias-{tool}.csv"'})
