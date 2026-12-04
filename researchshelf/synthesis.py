"""Evidence synthesis for a project: meta-analyses (per-study effect sizes
from raw group data or a reported estimate with its confidence interval,
pooling with the methods in ``metastats``, heterogeneity, prediction
intervals, small-study tests, subgroups and sensitivity analyses) and
risk-of-bias assessments (RoB 2, ROBINS-I and its second version,
QUADAS-2) made independently by reviewers and reconciled into a
consensus."""

import json
import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import metastats
from .models import (
    GradeAssessment,
    MetaAnalysis,
    MetaAnalysisMethod,
    MetaStudy,
    RobAssessment,
    RobConsensus,
)

Z95 = metastats.Z95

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


# ---------------------------------------------------------------- pooling

normal_p = metastats.normal_p
chi2_sf = metastats.chi2_sf
Pooled = metastats.Pooled
pool = metastats.pool

LEGACY_METHODS = {"tau2_method": "dl", "hksj": False, "pooling": "iv"}
TAU2_LABELS = {"reml": "REML", "pm": "Paule–Mandel", "dl": "DerSimonian–Laird"}
POOLING_LABELS = {"iv": "Inverse variance", "mh": "Mantel–Haenszel", "peto": "Peto"}
# Overall judgments that count as high risk of bias, across the tools.
HIGH_RISK = {"high", "serious", "critical"}


def methods_of(db: Session, analysis: MetaAnalysis) -> dict:
    row = db.scalar(select(MetaAnalysisMethod).where(
        MetaAnalysisMethod.analysis_id == analysis.id))
    if row is None:
        return dict(LEGACY_METHODS)
    return {"tau2_method": row.tau2_method, "hksj": row.hksj, "pooling": row.pooling}


def set_methods(db: Session, analysis: MetaAnalysis, **changes) -> None:
    row = db.scalar(select(MetaAnalysisMethod).where(
        MetaAnalysisMethod.analysis_id == analysis.id))
    if row is None:
        row = MetaAnalysisMethod(analysis_id=analysis.id, **LEGACY_METHODS)
        db.add(row)
    for key, value in changes.items():
        setattr(row, key, value)


def pooling_options(measure: str) -> list[str]:
    """Mantel–Haenszel suits odds and risk ratios from raw counts; Peto
    only odds ratios."""
    return {"or": ["iv", "mh", "peto"], "rr": ["iv", "mh"]}.get(measure, ["iv"])


def _raw_counts(inputs: dict) -> bool:
    return inputs.get("mode") != "estimate" and all(
        k in inputs for k in ("events1", "n1", "events2", "n2"))


def _participants(inputs: dict) -> int | None:
    try:
        return int(float(inputs["n1"])) + int(float(inputs["n2"]))
    except (KeyError, TypeError, ValueError):
        return None


def _pool_set(measure: str, model: str, methods: dict, items: list[tuple]) -> Pooled | None:
    """Pool (inputs, (y, v)) items with the analysis's methods. Mantel–
    Haenszel and Peto are fixed-effect methods for raw 2×2 counts; with any
    study reported only as an estimate they fall back to inverse variance."""
    effects = [e for _, e in items]
    pooling = methods["pooling"] if methods["pooling"] in pooling_options(measure) else "iv"
    if model == "fixed" and pooling != "iv" and items and all(
            _raw_counts(i) for i, _ in items):
        counts = [i for i, _ in items]
        base = metastats.pool(effects, "fixed")
        try:
            if pooling == "peto":
                est, var, q = metastats.peto(counts)
                weights = [metastats.peto_parts(c)[1] for c in counts]
                base.q, base.q_p = q, metastats.chi2_sf(q, base.df) if base.df > 0 else 1.0
                base.i2 = max(0.0, (q - base.df) / q) * 100 if q > 0 and base.df > 0 else 0.0
            else:
                est, var = metastats.mantel_haenszel(counts, measure)
                weights = []
                for c in counts:
                    a, b, cc, d = metastats._cells(c)
                    n = a + b + cc + d
                    weights.append(b * cc / n if measure == "or" else cc * (a + b) / n)
        except (ValueError, ZeroDivisionError):
            return base
        se = var ** 0.5
        total = sum(weights) or 1.0
        base.estimate, base.se = est, se
        base.lower, base.upper = est - Z95 * se, est + Z95 * se
        base.z = est / se
        base.p = metastats.normal_p(base.z)
        base.weights = [100 * w / total for w in weights]
        base.extra["pooling"] = pooling
        return base
    return metastats.pool(effects, model, methods["tau2_method"], hksj=methods["hksj"])


def _pooled_out(p: Pooled, show, k: int) -> dict:
    out = {
        "k": k, "estimate": show(p.estimate), "lower": show(p.lower), "upper": show(p.upper),
        "z": p.z, "p": p.p, "q": p.q, "df": p.df, "q_p": p.q_p, "i2": p.i2, "tau2": p.tau2,
        "tau2_method": p.tau2_method, "ci_method": p.ci_method, "t_df": p.t_df,
        "pi_lower": show(p.pi_lower) if p.pi_lower is not None else None,
        "pi_upper": show(p.pi_upper) if p.pi_upper is not None else None,
        "pooling": p.extra.get("pooling", "iv"),
    }
    return out


def _small_study(measure: str, items: list[tuple]) -> dict:
    k = len(items)
    if k < metastats.SMALL_STUDY_MIN_K:
        return {"test": None, "k": k, "note": (
            f"Tests for funnel-plot asymmetry need at least "
            f"{metastats.SMALL_STUDY_MIN_K} studies; with {k} they are too weak to tell "
            "small-study effects from chance.")}
    try:
        if measure == "or" and all(_raw_counts(i) for i, _ in items):
            result = metastats.harbord([i for i, _ in items])
        else:
            result = metastats.egger([e for _, e in items])
    except (ValueError, ZeroDivisionError):
        return {"test": None, "k": k, "note": "The studies' precisions are too alike to test."}
    result["k"] = k
    result["note"] = (
        "Possible small-study effects (p < 0.10): smaller studies show different results. "
        "Publication bias is one explanation among several." if result["p"] < 0.10 else
        "No clear funnel-plot asymmetry (p ≥ 0.10).")
    return result


def analysis_out(db: Session, analysis: MetaAnalysis, titles: dict[int, str],
                 rob: dict[int, str]) -> dict:
    """An analysis with each study's effect (or why it has none), the pooled
    result, and the checks around it: prediction interval, small-study test,
    subgroups, leave-one-out and the analysis without high-risk studies.
    Values are on the display scale (ratios exponentiated); each study also
    carries ``y`` and ``se`` on the analysis scale for the funnel plot."""
    ratio = MEASURES.get(analysis.measure, MEASURES["generic"])["ratio"]
    show = math.exp if ratio else (lambda v: v)
    methods = methods_of(db, analysis)
    studies, usable = [], []
    rows = db.scalars(select(MetaStudy).where(MetaStudy.analysis_id == analysis.id)
                      .order_by(MetaStudy.position, MetaStudy.id)).all()
    for row in rows:
        inputs = json.loads(row.inputs_json or "{}")
        out = {
            "id": row.id, "paper_id": row.paper_id, "label": row.label or titles.get(
                row.paper_id, "Study"),
            "title": titles.get(row.paper_id), "inputs": inputs, "rob": rob.get(row.paper_id),
            "subgroup": str(inputs.get("subgroup") or "").strip(),
            "participants": _participants(inputs),
            "estimate": None, "lower": None, "upper": None, "weight": None, "error": "",
            "y": None, "se": None,
        }
        try:
            y, v = effect(analysis.measure, inputs)
            if v <= 0:
                raise InputError("the variance is zero")
            se = math.sqrt(v)
            out.update(estimate=show(y), lower=show(y - Z95 * se), upper=show(y + Z95 * se),
                       y=y, se=se)
            usable.append((out, inputs, (y, v)))
        except InputError as exc:
            out["error"] = str(exc)
        studies.append(out)

    def run(subset):
        return _pool_set(analysis.measure, analysis.model, methods,
                         [(i, e) for _, i, e in subset])

    pooled = run(usable) if usable else None
    result = None
    extras: dict = {"subgroups": None, "leave_one_out": [], "without_high_risk": None,
                    "small_study": None}
    if pooled is not None:
        for (out, _, _), weight in zip(usable, pooled.weights, strict=True):
            out["weight"] = weight
        result = _pooled_out(pooled, show, len(usable))
        extras["small_study"] = _small_study(analysis.measure, [(i, e) for _, i, e in usable])
        if len(usable) >= 3:
            for skip in range(len(usable)):
                rest = usable[:skip] + usable[skip + 1:]
                p = run(rest)
                extras["leave_one_out"].append({
                    "paper_id": usable[skip][0]["paper_id"], "label": usable[skip][0]["label"],
                    "estimate": show(p.estimate), "lower": show(p.lower),
                    "upper": show(p.upper), "i2": p.i2,
                })
        low = [u for u in usable if (u[0]["rob"] or "") not in HIGH_RISK]
        if len(low) < len(usable) and low:
            p = run(low)
            extras["without_high_risk"] = {**_pooled_out(p, show, len(low)),
                                           "dropped": len(usable) - len(low)}
        named = {}
        for u in usable:
            if u[0]["subgroup"]:
                named.setdefault(u[0]["subgroup"], []).append(u)
        if len(named) >= 2:
            groups, parts = [], []
            for name in sorted(named, key=str.lower):
                p = run(named[name])
                groups.append({"name": name, **_pooled_out(p, show, len(named[name]))})
                parts.append((p.estimate, p.se))
            unassigned = len(usable) - sum(len(v) for v in named.values())
            extras["subgroups"] = {"groups": groups, "test": metastats.subgroup_difference(parts),
                                   "unassigned": unassigned}
    measure = MEASURES.get(analysis.measure, MEASURES["generic"])
    return {
        "id": analysis.id, "name": analysis.name, "outcome": analysis.outcome or "",
        "measure": analysis.measure, "measure_label": measure["label"],
        "ratio": ratio, "model": analysis.model, "group1": analysis.group1 or "Intervention",
        "group2": analysis.group2 or "Control", "studies": studies, "pooled": result,
        "methods": {**methods, "pooling_options": pooling_options(analysis.measure)},
        **extras,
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
    "robins_i_v2": {
        "label": "ROBINS-I V2 (non-randomised studies, 2024)",
        "levels": [("low", "Low"),
                   ("low_ex", "Low, except for concerns about uncontrolled confounding"),
                   ("moderate", "Moderate"), ("serious", "Serious"), ("critical", "Critical")],
        "domains": [
            ("d1", "Confounding"),
            ("d2", "Classification of interventions"),
            ("d3", "Selection of participants into the study or analysis"),
            ("d4", "Deviations from intended interventions"),
            ("d5", "Missing data"),
            ("d6", "Measurement of the outcome"),
            ("d7", "Selection of the reported result"),
        ],
    },
    "quadas2": {
        "label": "QUADAS-2 (diagnostic accuracy studies)",
        "levels": [("low", "Low"), ("unclear", "Unclear"), ("high", "High")],
        "domains": [
            ("d1", "Patient selection"),
            ("d2", "Index test"),
            ("d3", "Reference standard"),
            ("d4", "Flow and timing"),
            ("a1", "Applicability: patient selection"),
            ("a2", "Applicability: index test"),
            ("a3", "Applicability: reference standard"),
        ],
        # Applicability concerns are reported beside risk of bias, not in it.
        "overall_domains": ["d1", "d2", "d3", "d4"],
    },
}


def _overall_domains(tool: str) -> list[str]:
    spec = ROB_TOOLS[tool]
    return spec.get("overall_domains") or [k for k, _ in spec["domains"]]


def tool_out(tool: str) -> dict:
    spec = ROB_TOOLS[tool]
    return {
        "id": tool, "label": spec["label"],
        "levels": [{"id": k, "label": v} for k, v in spec["levels"]],
        "domains": [{"id": k, "label": v, "in_overall": k in _overall_domains(tool)}
                    for k, v in spec["domains"]],
    }


def clean_judgments(tool: str, judgments: dict) -> dict:
    levels = {k for k, _ in ROB_TOOLS[tool]["levels"]}
    domains = [k for k, _ in ROB_TOOLS[tool]["domains"]]
    return {d: judgments[d] for d in domains if judgments.get(d) in levels}


def worst(tool: str, judgments: dict) -> str | None:
    """The overall judgment the domains suggest: the worst of them, once
    every domain is judged."""
    order = [k for k, _ in ROB_TOOLS[tool]["levels"]]
    domains = _overall_domains(tool)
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
    for model in (MetaStudy, MetaAnalysisMethod, GradeAssessment):
        for row in db.scalars(select(model).where(model.analysis_id == analysis.id)):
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
