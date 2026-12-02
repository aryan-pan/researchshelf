"""Project domain presets.

A project picks the field it's in. The choice is only a set of defaults —
which discovery sources fill its inbox, which literature-matrix columns
are suggested, which citation style is suggested, and whether the
systematic-review tools are offered up front. Every tool stays available
to every project whatever its domain.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ProjectDomain

DEFAULT_DOMAIN = "general"


@dataclass(frozen=True)
class ColumnPreset:
    name: str
    kind: str = "text"
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Domain:
    id: str
    label: str
    sources: tuple[str, ...]
    columns: tuple[ColumnPreset, ...]
    citation_style: str
    review_first: bool = False
    exclusion_reasons: tuple[str, ...] = ()


_COMMON_REASONS = ("Off topic", "Wrong publication type", "Not in English", "Duplicate")

DOMAINS: dict[str, Domain] = {d.id: d for d in (
    Domain(
        "general", "General", ("arxiv", "openalex"),
        (ColumnPreset("Research question"), ColumnPreset("Method"),
         ColumnPreset("Key findings"), ColumnPreset("Limitations")),
        "apa", exclusion_reasons=_COMMON_REASONS,
    ),
    Domain(
        "cs", "Computer science & engineering", ("arxiv", "openalex"),
        (ColumnPreset("Task"), ColumnPreset("Method"), ColumnPreset("Datasets"),
         ColumnPreset("Metrics"), ColumnPreset("Results"),
         ColumnPreset("Code available", "yesno")),
        "ieee", exclusion_reasons=_COMMON_REASONS + ("No evaluation",),
    ),
    Domain(
        "biomedical", "Biomedical & health", ("pubmed", "openalex"),
        (ColumnPreset("Study design", "choice", (
            "RCT", "Cohort", "Case-control", "Cross-sectional", "Case series",
            "Systematic review", "Other")),
         ColumnPreset("Population"), ColumnPreset("Sample size", "number"),
         ColumnPreset("Intervention"), ColumnPreset("Comparator"),
         ColumnPreset("Outcomes"), ColumnPreset("Effect size"),
         ColumnPreset("Risk of bias", "choice", ("Low", "Some concerns", "High"))),
        "vancouver", review_first=True,
        exclusion_reasons=(
            "Wrong population", "Wrong intervention", "Wrong comparator",
            "Wrong outcome", "Wrong study design", "Not peer reviewed",
        ) + _COMMON_REASONS,
    ),
    Domain(
        "psychology", "Psychology & behavioural science", ("pubmed", "openalex"),
        (ColumnPreset("Design", "choice", (
            "Experiment", "Quasi-experiment", "Correlational", "Longitudinal",
            "Qualitative", "Meta-analysis", "Other")),
         ColumnPreset("Participants"), ColumnPreset("N", "number"),
         ColumnPreset("Measures"), ColumnPreset("Effect size"),
         ColumnPreset("Preregistered", "yesno")),
        "apa", review_first=True,
        exclusion_reasons=(
            "Wrong population", "Wrong measure", "Wrong study design", "No usable data",
        ) + _COMMON_REASONS,
    ),
    Domain(
        "social", "Social sciences", ("openalex",),
        (ColumnPreset("Theory"), ColumnPreset("Method", "choice", (
            "Qualitative", "Quantitative", "Mixed methods")),
         ColumnPreset("Sample"), ColumnPreset("Setting / country"),
         ColumnPreset("Findings")),
        "apa", exclusion_reasons=_COMMON_REASONS + ("Wrong setting",),
    ),
    Domain(
        "physical", "Physical sciences & mathematics", ("arxiv", "openalex"),
        (ColumnPreset("Problem"), ColumnPreset("Approach"),
         ColumnPreset("Data / experiment"), ColumnPreset("Results")),
        "aip", exclusion_reasons=_COMMON_REASONS,
    ),
    Domain(
        "humanities", "Humanities", ("openalex",),
        (ColumnPreset("Argument"), ColumnPreset("Sources / corpus"),
         ColumnPreset("Approach"), ColumnPreset("Contribution")),
        "chicago", exclusion_reasons=_COMMON_REASONS,
    ),
)}


def domain_of(db: Session, project_id: int) -> Domain:
    row = db.scalar(select(ProjectDomain).where(ProjectDomain.project_id == project_id))
    return DOMAINS.get(row.domain if row else DEFAULT_DOMAIN, DOMAINS[DEFAULT_DOMAIN])


def set_domain(db: Session, project_id: int, domain: str) -> None:
    row = db.scalar(select(ProjectDomain).where(ProjectDomain.project_id == project_id))
    if row is None:
        row = ProjectDomain(project_id=project_id)
        db.add(row)
    row.domain = domain


def domain_out(domain: Domain) -> dict:
    return {
        "id": domain.id,
        "label": domain.label,
        "sources": list(domain.sources),
        "columns": [
            {"name": c.name, "kind": c.kind, "options": list(c.options)} for c in domain.columns
        ],
        "citation_style": domain.citation_style,
        "review_first": domain.review_first,
        "exclusion_reasons": list(domain.exclusion_reasons),
    }
