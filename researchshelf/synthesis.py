"""Evidence synthesis for a project: meta-analyses (per-study effect sizes
from raw group data or a reported estimate with its confidence interval,
inverse-variance pooling with a fixed or DerSimonian–Laird random-effects
model, heterogeneity) and risk-of-bias assessments (RoB 2, ROBINS-I) made
independently by reviewers and reconciled into a consensus."""

import json
import math
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import MetaAnalysis, MetaStudy, RobAssessment, RobConsensus

Z95 = 1.959963984540054

# ---------------------------------------------------------------- measures

MEASURES = {
    "md": {"label": "Mean difference", "ratio": False, "data": "continuous"},
    "smd": {"label": "Standardised mean difference (Hedges' g)", "ratio": False,
            "data": "continuous"},
    "or": {"label": "Odds ratio", "ratio": True, "data": "binary"},
    "rr": {"label": "Risk ratio", "ratio": True, "data": "binary"},
    "generic": {"label": "Other (enter estimates and CIs)", "ratio": False, "data": "estimate"},
}
MODELS = ("random", "fixed")


class InputError(ValueError):
    """A study's numbers can't give an effect size; the message says why."""


def _num(inputs: dict, key: str) -> float:
    value = inputs.get(key)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise InputError(f"{key} is missing") from None
    if not math.isfinite(number):
        raise InputError(f"{key} is not a number")
    return number


def _count(inputs: dict, key: str) -> float:
    n = _num(inputs, key)
    if n < 0 or n != int(n):
        raise InputError(f"{key} must be a whole number")
    return n


def effect(measure: str, inputs: dict) -> tuple[float, float]:
    """(y, variance) on the analysis scale (log for ratios). Studies may give
    ``estimate``, ``lower`` and ``upper`` (a 95% CI, as reported) instead of
    raw data."""
    ratio = MEASURES[measure]["ratio"]
    if inputs.get("mode") == "estimate" or measure == "generic":
        est, lo, hi = _num(inputs, "estimate"), _num(inputs, "lower"), _num(inputs, "upper")
        if not lo < hi or not lo <= est <= hi:
            raise InputError("the estimate must lie inside a non-empty interval")
        if ratio:
            if lo <= 0:
                raise InputError("ratios and their limits must be above 0")
            est, lo, hi = math.log(est), math.log(lo), math.log(hi)
        se = (hi - lo) / (2 * Z95)
        return est, se * se

    if MEASURES[measure]["data"] == "continuous":
        m1, sd1, n1 = _num(inputs, "mean1"), _num(inputs, "sd1"), _count(inputs, "n1")
        m2, sd2, n2 = _num(inputs, "mean2"), _num(inputs, "sd2"), _count(inputs, "n2")
        if n1 < 2 or n2 < 2:
            raise InputError("each group needs at least 2 participants")
        if sd1 <= 0 or sd2 <= 0:
            raise InputError("standard deviations must be above 0")
        if measure == "md":
            return m1 - m2, sd1 * sd1 / n1 + sd2 * sd2 / n2
        pooled = math.sqrt(((n1 - 1) * sd1 * sd1 + (n2 - 1) * sd2 * sd2) / (n1 + n2 - 2))
        d = (m1 - m2) / pooled
        g = (1 - 3 / (4 * (n1 + n2) - 9)) * d
        return g, (n1 + n2) / (n1 * n2) + g * g / (2 * (n1 + n2))

    e1, n1 = _count(inputs, "events1"), _count(inputs, "n1")
    e2, n2 = _count(inputs, "events2"), _count(inputs, "n2")
    if e1 > n1 or e2 > n2 or n1 == 0 or n2 == 0:
        raise InputError("events can't exceed the group size")
    if (e1 == 0 and e2 == 0) or (e1 == n1 and e2 == n2):
        raise InputError("no events (or all events) in both groups: not estimable")
    a, b, c, d = e1, n1 - e1, e2, n2 - e2
    if 0 in (a, b, c, d):
        a, b, c, d = a + 0.5, b + 0.5, c + 0.5, d + 0.5
    if measure == "or":
        return math.log(a * d / (b * c)), 1 / a + 1 / b + 1 / c + 1 / d
    return math.log((a / (a + b)) / (c / (c + d))), 1 / a - 1 / (a + b) + 1 / c - 1 / (c + d)


# ---------------------------------------------------------------- statistics


def normal_p(z: float) -> float:
    """Two-sided p-value of a standard normal statistic."""
    return math.erfc(abs(z) / math.sqrt(2))


def chi2_sf(x: float, df: int) -> float:
    """P(X > x) for a chi-square variable: the regularized upper gamma
    function Q(df/2, x/2) by series or continued fraction."""
    if x <= 0:
        return 1.0
    a, x = df / 2, x / 2
    lg = math.lgamma(a)
    if x < a + 1:
        term = total = 1 / a
        ap = a
        for _ in range(500):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1 - total * math.exp(-x + a * math.log(x) - lg))
    b = x + 1 - a
    c = 1 / 1e-300
    d = 1 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return min(1.0, math.exp(-x + a * math.log(x) - lg) * h)


@dataclass
class Pooled:
    estimate: float
    se: float
    lower: float
    upper: float
    z: float
    p: float
    q: float
    df: int
    q_p: float
    i2: float
    tau2: float
    weights: list[float]


def pool(effects: list[tuple[float, float]], model: str = "random") -> Pooled | None:
    """Inverse-variance pooling; DerSimonian–Laird τ² for the random model.
    Weights come back as percentages in input order."""
    if not effects:
        return None
    w = [1 / v for _, v in effects]
    sw = sum(w)
    fixed = sum(wi * y for wi, (y, _) in zip(w, effects, strict=True)) / sw
    q = sum(wi * (y - fixed) ** 2 for wi, (y, _) in zip(w, effects, strict=True))
    df = len(effects) - 1
    c = sw - sum(wi * wi for wi in w) / sw
    tau2 = max(0.0, (q - df) / c) if df > 0 and c > 0 else 0.0
    i2 = max(0.0, (q - df) / q) * 100 if q > 0 and df > 0 else 0.0
    if model == "random":
        w = [1 / (v + tau2) for _, v in effects]
        sw = sum(w)
    estimate = sum(wi * y for wi, (y, _) in zip(w, effects, strict=True)) / sw
    se = math.sqrt(1 / sw)
    z = estimate / se
    return Pooled(
        estimate=estimate, se=se, lower=estimate - Z95 * se, upper=estimate + Z95 * se,
        z=z, p=normal_p(z), q=q, df=df, q_p=chi2_sf(q, df) if df > 0 else 1.0,
        i2=i2, tau2=tau2, weights=[100 * wi / sw for wi in w],
    )


def analysis_out(db: Session, analysis: MetaAnalysis, titles: dict[int, str],
                 rob: dict[int, str]) -> dict:
    """An analysis with each study's effect (or why it has none) and the
    pooled result, on the display scale (ratios exponentiated)."""
    ratio = MEASURES.get(analysis.measure, MEASURES["generic"])["ratio"]
    show = math.exp if ratio else (lambda v: v)
    studies, usable = [], []
    rows = db.scalars(select(MetaStudy).where(MetaStudy.analysis_id == analysis.id)
                      .order_by(MetaStudy.position, MetaStudy.id)).all()
    for row in rows:
        inputs = json.loads(row.inputs_json or "{}")
        out = {
            "id": row.id, "paper_id": row.paper_id, "label": row.label or titles.get(
                row.paper_id, "Study"),
            "title": titles.get(row.paper_id), "inputs": inputs, "rob": rob.get(row.paper_id),
            "estimate": None, "lower": None, "upper": None, "weight": None, "error": "",
        }
        try:
            y, v = effect(analysis.measure, inputs)
            if v <= 0:
                raise InputError("the variance is zero")
            se = math.sqrt(v)
            out.update(estimate=show(y), lower=show(y - Z95 * se), upper=show(y + Z95 * se))
            usable.append((out, (y, v)))
        except InputError as exc:
            out["error"] = str(exc)
        studies.append(out)
    pooled = pool([e for _, e in usable], analysis.model)
    result = None
    if pooled is not None:
        for (out, _), weight in zip(usable, pooled.weights, strict=True):
            out["weight"] = weight
        result = {
            "k": len(usable), "estimate": show(pooled.estimate), "lower": show(pooled.lower),
            "upper": show(pooled.upper), "z": pooled.z, "p": pooled.p, "q": pooled.q,
            "df": pooled.df, "q_p": pooled.q_p, "i2": pooled.i2, "tau2": pooled.tau2,
        }
    return {
        "id": analysis.id, "name": analysis.name, "outcome": analysis.outcome or "",
        "measure": analysis.measure, "measure_label": MEASURES.get(
            analysis.measure, MEASURES["generic"])["label"],
        "ratio": ratio, "model": analysis.model, "group1": analysis.group1 or "Intervention",
        "group2": analysis.group2 or "Control", "studies": studies, "pooled": result,
    }


# ---------------------------------------------------------------- risk of bias

ROB_TOOLS = {
    "rob2": {
        "label": "RoB 2 (randomised trials)",
        "levels": [("low", "Low"), ("some", "Some concerns"), ("high", "High")],
        "domains": [
            ("d1", "Randomisation process"),
            ("d2", "Deviations from intended interventions"),
            ("d3", "Missing outcome data"),
            ("d4", "Measurement of the outcome"),
            ("d5", "Selection of the reported result"),
        ],
    },
    "robins_i": {
        "label": "ROBINS-I (non-randomised studies)",
        "levels": [("low", "Low"), ("moderate", "Moderate"), ("serious", "Serious"),
                   ("critical", "Critical")],
        "domains": [
            ("d1", "Confounding"),
            ("d2", "Selection of participants"),
            ("d3", "Classification of interventions"),
            ("d4", "Deviations from intended interventions"),
            ("d5", "Missing data"),
            ("d6", "Measurement of outcomes"),
            ("d7", "Selection of the reported result"),
        ],
    },
}


def tool_out(tool: str) -> dict:
    spec = ROB_TOOLS[tool]
    return {
        "id": tool, "label": spec["label"],
        "levels": [{"id": k, "label": v} for k, v in spec["levels"]],
        "domains": [{"id": k, "label": v} for k, v in spec["domains"]],
    }


def clean_judgments(tool: str, judgments: dict) -> dict:
    levels = {k for k, _ in ROB_TOOLS[tool]["levels"]}
    domains = [k for k, _ in ROB_TOOLS[tool]["domains"]]
    return {d: judgments[d] for d in domains if judgments.get(d) in levels}


def worst(tool: str, judgments: dict) -> str | None:
    """The overall judgment the domains suggest: the worst of them, once
    every domain is judged."""
    order = [k for k, _ in ROB_TOOLS[tool]["levels"]]
    domains = [k for k, _ in ROB_TOOLS[tool]["domains"]]
    if any(d not in judgments for d in domains):
        return None
    return max((judgments[d] for d in domains), key=order.index)


def overall_of(tool: str, judgments: dict, override: str | None) -> str | None:
    levels = {k for k, _ in ROB_TOOLS[tool]["levels"]}
    return override if override in levels else worst(tool, judgments)


def final_judgments(db: Session, project_id: int, tool: str) -> dict[int, dict]:
    """Per paper: the consensus if there is one, else the only assessment;
    papers whose assessors disagree have none."""
    out: dict[int, dict] = {}
    consensus = {
        r.paper_id: r for r in db.scalars(select(RobConsensus).where(
            RobConsensus.project_id == project_id, RobConsensus.tool == tool))
    }
    by_paper: dict[int, list[RobAssessment]] = {}
    for row in db.scalars(select(RobAssessment).where(
            RobAssessment.project_id == project_id, RobAssessment.tool == tool)):
        by_paper.setdefault(row.paper_id, []).append(row)
    for paper_id in set(consensus) | set(by_paper):
        if paper_id in consensus:
            row = consensus[paper_id]
        else:
            rows = by_paper[paper_id]
            sets = {(r.judgments_json, r.overall) for r in rows}
            if len(sets) != 1:
                continue
            row = rows[0]
        judgments = json.loads(row.judgments_json or "{}")
        out[paper_id] = {"judgments": judgments, "overall": row.overall or worst(tool, judgments)}
    return out


# ---------------------------------------------------------------- lifecycle


def counts(db: Session, project_id: int) -> dict[str, int]:
    meta = len(db.scalars(select(MetaAnalysis.id).where(
        MetaAnalysis.project_id == project_id)).all())
    rob = len(db.scalars(select(RobAssessment.id).where(
        RobAssessment.project_id == project_id)).all())
    return {"meta": meta, "rob": rob}


def delete_analysis(db: Session, analysis: MetaAnalysis) -> None:
    for row in db.scalars(select(MetaStudy).where(MetaStudy.analysis_id == analysis.id)):
        db.delete(row)
    db.delete(analysis)


def remove_project(db: Session, project_id: int) -> None:
    for analysis in db.scalars(select(MetaAnalysis).where(MetaAnalysis.project_id == project_id)):
        delete_analysis(db, analysis)
    for model in (RobAssessment, RobConsensus):
        for row in db.scalars(select(model).where(model.project_id == project_id)):
            db.delete(row)


def remove_paper(db: Session, paper_id: int, into: int) -> None:
    """After a duplicate merge: the keeper takes the merged paper's rows
    wherever it has none of its own."""
    keyed = (
        (MetaStudy, lambda r: (r.analysis_id,)),
        (RobAssessment, lambda r: (r.project_id, r.tool, r.user_id)),
        (RobConsensus, lambda r: (r.project_id, r.tool)),
    )
    for model, key in keyed:
        held = {key(r) for r in db.scalars(select(model).where(model.paper_id == into))}
        for row in db.scalars(select(model).where(model.paper_id == paper_id)):
            if key(row) in held:
                db.delete(row)
            else:
                row.paper_id = into
