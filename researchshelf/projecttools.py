"""Which tools a project shows as tabs.

Papers and the inbox are always there. The rest are optional: a project
starts from a small set (a template) and its editors switch tools on and
off in the project's settings. A tool that already holds something stays
visible whatever the setting, so nothing a team is using disappears. No
stored row means the starting set for the project's field.
"""

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import domains, synthesis
from .models import (
    Manuscript,
    MatrixColumn,
    NotebookEntry,
    ProjectClaim,
    ProjectTools,
    ReviewProtocol,
)

TOOLS = (
    ("graph", "Graph", "How the project's papers cite each other"),
    ("write", "Write", "Manuscripts that cite from the project"),
    ("notebook", "Notebook", "Dated notes: what you read, decided and wondered"),
    ("matrix", "Matrix", "A table comparing the papers column by column"),
    ("claims", "Claims", "Claims with the passages that support or contradict them"),
    ("review", "Review", "Systematic review: protocol, screening, searches, PRISMA"),
    ("meta", "Meta-analysis", "Pool effect sizes across studies, with a forest plot"),
    ("rob", "Risk of bias", "Structured risk-of-bias judgments by independent reviewers"),
)
TOOL_IDS = tuple(tool for tool, _, _ in TOOLS)
TEMPLATES = (
    ("basic", "Basic", "Collect, read and write", ("graph", "write")),
    ("literature", "Literature review", "Compare papers and keep track of what they claim",
     ("graph", "write", "notebook", "matrix", "claims")),
    ("systematic", "Systematic review", "Screening, PRISMA and evidence synthesis",
     ("graph", "write", "matrix", "review", "meta", "rob")),
    ("everything", "Everything", "Every tool", TOOL_IDS),
)
_TEMPLATE_TOOLS = {template: tools for template, _, _, tools in TEMPLATES}


def clean(tools) -> list[str]:
    wanted = set(tools or ())
    return [tool for tool in TOOL_IDS if tool in wanted]


def starting(db: Session, project_id: int) -> list[str]:
    """The tools a project shows before anyone has chosen."""
    review_first = domains.domain_of(db, project_id).review_first
    return clean(_TEMPLATE_TOOLS["basic"] + (("review", "matrix") if review_first else ()))


def enabled(db: Session, project_id: int) -> list[str]:
    row = db.scalar(select(ProjectTools).where(ProjectTools.project_id == project_id))
    if row is None:
        return starting(db, project_id)
    try:
        return clean(json.loads(row.tools_json or "[]"))
    except ValueError:
        return starting(db, project_id)


def set_enabled(db: Session, project_id: int, tools) -> None:
    row = db.scalar(select(ProjectTools).where(ProjectTools.project_id == project_id))
    if row is None:
        row = ProjectTools(project_id=project_id)
        db.add(row)
    row.tools_json = json.dumps(clean(tools))


def in_use(db: Session, project_id: int) -> list[str]:
    """Optional tools that already hold something in this project."""
    def has(model) -> bool:
        return bool(db.scalar(select(func.count()).select_from(model).where(
            model.project_id == project_id)))

    counts = synthesis.counts(db, project_id)
    used = {
        "write": has(Manuscript), "notebook": has(NotebookEntry), "matrix": has(MatrixColumn),
        "claims": has(ProjectClaim), "review": has(ReviewProtocol),
        "meta": counts["meta"] > 0, "rob": counts["rob"] > 0,
    }
    return [tool for tool in TOOL_IDS if used.get(tool)]


def out(db: Session, project_id: int) -> dict:
    return {
        "enabled": enabled(db, project_id),
        "in_use": in_use(db, project_id),
        "tools": [{"id": t, "label": label, "hint": hint} for t, label, hint in TOOLS],
        "templates": [{"id": t, "label": label, "hint": hint, "tools": list(tools)}
                      for t, label, hint, tools in TEMPLATES],
    }


def remove_project(db: Session, project_id: int) -> None:
    for row in db.scalars(select(ProjectTools).where(ProjectTools.project_id == project_id)):
        db.delete(row)
