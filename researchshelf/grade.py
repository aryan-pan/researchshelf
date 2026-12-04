"""GRADE certainty of evidence per outcome (one meta-analysis each) and the
Summary of findings table.

Reviewers rate five reasons to downgrade and three to upgrade. A domain
they haven't rated takes a suggestion worked out from what the project
already holds (risk-of-bias judgments, heterogeneity, the confidence
interval, the small-study test), shown as a suggestion with its reason so
it is never mistaken for a decision.
"""

import html
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import GradeAssessment

LEVELS = ["very_low", "low", "moderate", "high"]
LEVEL_LABELS = {"high": "High", "moderate": "Moderate", "low": "Low", "very_low": "Very low"}
SYMBOLS = {"high": "⊕⊕⊕⊕", "moderate": "⊕⊕⊕◯", "low": "⊕⊕◯◯", "very_low": "⊕◯◯◯"}
MEANINGS = {
    "high": "The true effect is probably close to the estimate.",
    "moderate": "The true effect is probably close to the estimate, but may differ "
                "substantially.",
    "low": "The true effect may differ substantially from the estimate.",
    "very_low": "The true effect is probably substantially different from the estimate.",
}
# (id, label, allowed changes)
DOMAINS = [
    ("risk_of_bias", "Risk of bias", (0, -1, -2)),
    ("inconsistency", "Inconsistency", (0, -1, -2)),
    ("indirectness", "Indirectness", (0, -1, -2)),
    ("imprecision", "Imprecision", (0, -1, -2, -3)),
    ("publication_bias", "Publication bias", (0, -1, -2)),
    ("large_effect", "Large effect", (0, 1, 2)),
    ("dose_response", "Dose–response gradient", (0, 1)),
    ("confounding", "Plausible confounding would reduce the effect", (0, 1)),
]
DOMAIN_IDS = [d for d, _, _ in DOMAINS]
STARTS = {"high": "Randomised trials (start high)", "low": "Observational studies (start low)"}
IMPORTANCE = ("critical", "important", "not_important", "")
SOME_CONCERNS = {"some", "moderate", "unclear", "low_ex"}
HIGH_RISK = {"high", "serious", "critical"}
# Rough optimal information size (GRADE guidance 6): below these totals a
# result is imprecise even when its interval looks narrow.
OIS_PARTICIPANTS = 400
OIS_EVENTS = 300


def _null(analysis: dict) -> float:
    return 1.0 if analysis["ratio"] else 0.0


def suggestions(analysis: dict, start: str) -> dict[str, dict]:
    """A suggested change and its reason for each domain, from an
    ``synthesis.analysis_out`` result."""
    out = {d: {"change": 0, "reason": ""} for d in DOMAIN_IDS}
    pooled = analysis.get("pooled")
    if not pooled:
        for d in DOMAIN_IDS:
            out[d]["reason"] = "No pooled result yet."
        return out
    studies = [s for s in analysis["studies"] if s["weight"] is not None]

    high = sum(s["weight"] for s in studies if (s["rob"] or "") in HIGH_RISK)
    some = sum(s["weight"] for s in studies if (s["rob"] or "") in SOME_CONCERNS)
    unjudged = sum(s["weight"] for s in studies if not s["rob"])
    rob = out["risk_of_bias"]
    low = 100 - high - some - unjudged
    parts = [f"{v:.0f}% {name}" for v, name in (
        (low, "low risk"), (some, "some concerns"), (high, "high risk"),
        (unjudged, "not yet judged")) if v >= 0.5]
    breakdown = "Weight by risk of bias: " + ", ".join(parts) + "."
    if unjudged >= 99.9:
        rob["reason"] = "No study has a final risk-of-bias judgment yet."
    elif high >= 50:
        rob.update(change=-2 if high >= 80 else -1, reason=breakdown)
    elif high + some >= 50:
        rob.update(change=-1, reason=breakdown)
    else:
        rob["reason"] = breakdown

    inc = out["inconsistency"]
    i2, k = pooled["i2"], pooled["k"]
    null = _null(analysis)
    pi_crosses = (pooled.get("pi_lower") is not None
                  and pooled["pi_lower"] < null < pooled["pi_upper"])
    ci_crosses = pooled["lower"] < null < pooled["upper"]
    if k < 2:
        inc["reason"] = "A single study: inconsistency can't be judged."
    elif i2 >= 75:
        inc.update(change=-1, reason=f"Considerable heterogeneity (I² = {i2:.0f}%).")
    elif i2 >= 50:
        inc.update(change=-1, reason=f"Substantial heterogeneity (I² = {i2:.0f}%).")
    else:
        inc["reason"] = f"I² = {i2:.0f}%."
    if pi_crosses and not ci_crosses:
        inc["reason"] += " The prediction interval includes no effect, so a new setting " \
                         "might see none."

    out["indirectness"]["reason"] = "Judge against the review question: population, " \
                                    "intervention, comparison and outcome."

    imp = out["imprecision"]
    reasons, change = [], 0
    if ci_crosses:
        change -= 1
        reasons.append("the confidence interval includes no effect")
    measure_binary = analysis["measure"] in ("or", "rr")
    if measure_binary:
        events = 0
        known = True
        for s in studies:
            try:
                events += int(float(s["inputs"]["events1"])) + int(float(s["inputs"]["events2"]))
            except (KeyError, TypeError, ValueError):
                known = False
        if known and events < OIS_EVENTS:
            change -= 1
            reasons.append(f"only {events} events in total (fewer than {OIS_EVENTS})")
    else:
        total = [s["participants"] for s in studies]
        if all(n is not None for n in total) and sum(total) < OIS_PARTICIPANTS:
            change -= 1
            reasons.append(f"only {sum(total)} participants (fewer than {OIS_PARTICIPANTS})")
    imp.update(change=max(change, -2),
               reason=("Imprecise: " + "; ".join(reasons) + ".") if reasons else
               "The interval excludes no effect and the sample is adequate.")

    pub = out["publication_bias"]
    test = analysis.get("small_study") or {}
    if test.get("test") and test["p"] < 0.10:
        pub.update(change=-1, reason=f"Funnel-plot asymmetry ({test['test'].title()} test, "
                                     f"p = {test['p']:.3f}).")
    elif test.get("test"):
        pub["reason"] = f"No clear asymmetry ({test['test'].title()} test, p = {test['p']:.2f})."
    else:
        pub["reason"] = "Too few studies to test; consider unpublished and ongoing studies."

    large = out["large_effect"]
    if start == "low" and analysis["ratio"] and not ci_crosses:
        est = pooled["estimate"]
        far = max(est, 1 / est) if est > 0 else 0
        if far >= 5:
            large.update(change=2, reason=f"A very large effect ({est:.2f}).")
        elif far >= 2:
            large.update(change=1, reason=f"A large effect ({est:.2f}).")
    if not large["reason"]:
        large["reason"] = "Upgrades apply to observational evidence with no serious " \
                          "limitations." if start == "high" else ""
    return out


def certainty(start: str, changes: dict[str, int]) -> str:
    level = LEVELS.index(start) + sum(changes.values())
    return LEVELS[max(0, min(len(LEVELS) - 1, level))]


def assessment_out(row: GradeAssessment | None, analysis: dict) -> dict:
    start = row.start if row and row.start in STARTS else "high"
    ratings = json.loads(row.ratings_json or "{}") if row else {}
    suggested = suggestions(analysis, start)
    domains, changes = [], {}
    for domain, label, allowed in DOMAINS:
        rated = ratings.get(domain)
        change = rated["change"] if rated else suggested[domain]["change"]
        changes[domain] = change
        domains.append({
            "id": domain, "label": label, "allowed": list(allowed),
            "change": change, "rated": rated is not None,
            "note": (rated or {}).get("note", ""), "suggested": suggested[domain],
        })
    level = certainty(start, changes)
    return {
        "analysis_id": analysis["id"], "start": start, "starts": STARTS,
        "domains": domains, "certainty": level, "certainty_label": LEVEL_LABELS[level],
        "symbol": SYMBOLS[level], "meaning": MEANINGS[level],
        "importance": row.importance if row else "", "comment": row.comment if row else "",
        "saved": row is not None,
    }


def clean_ratings(ratings: dict) -> dict:
    allowed = {d: a for d, _, a in DOMAINS}
    out = {}
    for domain, value in (ratings or {}).items():
        if domain not in allowed or not isinstance(value, dict):
            continue
        change = value.get("change")
        if change not in allowed[domain]:
            continue
        out[domain] = {"change": change, "note": str(value.get("note") or "")[:1000]}
    return out


def row_for(db: Session, analysis_id: int) -> GradeAssessment | None:
    return db.scalar(select(GradeAssessment).where(GradeAssessment.analysis_id == analysis_id))


# ---------------------------------------------------------------- Summary of findings


def _fmt(value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:.2f}"


def _absolute(analysis: dict) -> dict | None:
    """Assumed risk with the comparator (its pooled event rate) and the
    corresponding risk with the intervention, per 1000."""
    if analysis["measure"] not in ("or", "rr") or not analysis.get("pooled"):
        return None
    events = total = 0
    for s in analysis["studies"]:
        if s["weight"] is None:
            continue
        try:
            events += float(s["inputs"]["events2"])
            total += float(s["inputs"]["n2"])
        except (KeyError, TypeError, ValueError):
            return None
    if total <= 0:
        return None
    cr = events / total

    def risk(effect: float) -> float:
        if analysis["measure"] == "rr":
            return min(1.0, cr * effect)
        return effect * cr / (1 - cr + effect * cr)

    p = analysis["pooled"]
    return {
        "comparator": round(cr * 1000), "intervention": round(risk(p["estimate"]) * 1000),
        "lower": round(risk(p["lower"]) * 1000), "upper": round(risk(p["upper"]) * 1000),
    }


def sof_rows(analyses: list[dict], grades: dict[int, dict]) -> list[dict]:
    rows = []
    for a in analyses:
        pooled = a.get("pooled")
        grade = grades[a["id"]]
        participants = [s["participants"] for s in a["studies"] if s["weight"] is not None]
        reasons = [
            f"{d['label']} ({'+' if d['change'] > 0 else ''}{d['change']})"
            + (f": {d['note']}" if d["note"] else "")
            for d in grade["domains"] if d["change"]
        ]
        effect = (f"{a['measure'].upper() if a['ratio'] else a['measure_label']} "
                  f"{_fmt(pooled['estimate'])} ({_fmt(pooled['lower'])} to "
                  f"{_fmt(pooled['upper'])})") if pooled else "Not estimable"
        rows.append({
            "analysis_id": a["id"], "outcome": a["outcome"] or a["name"],
            "importance": grade["importance"], "effect": effect,
            "absolute": _absolute(a), "studies": pooled["k"] if pooled else 0,
            "participants": sum(participants) if participants and all(
                n is not None for n in participants) else None,
            "certainty": grade["certainty"], "certainty_label": grade["certainty_label"],
            "symbol": grade["symbol"], "reasons": reasons, "comment": grade["comment"],
            "group1": a["group1"], "group2": a["group2"],
        })
    return rows


def sof_html(title: str, question: str, rows: list[dict]) -> str:
    e = html.escape
    body = []
    for r in rows:
        absolute = r["absolute"]
        abs_cell = (
            f"{absolute['comparator']} per 1000 with {e(r['group2'])}<br>"
            f"{absolute['intervention']} per 1000 with {e(r['group1'])} "
            f"({absolute['lower']} to {absolute['upper']})" if absolute else "–")
        notes = "; ".join(e(x) for x in r["reasons"])
        if r["comment"]:
            notes = (notes + "<br>" if notes else "") + e(r["comment"])
        body.append(
            f"<tr><td>{e(r['outcome'])}</td><td>{abs_cell}</td><td>{e(r['effect'])}</td>"
            f"<td>{r['participants'] if r['participants'] is not None else '–'} "
            f"({r['studies']} {'study' if r['studies'] == 1 else 'studies'})</td>"
            f"<td>{r['symbol']} {e(r['certainty_label'])}</td><td>{notes}</td></tr>")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Summary of findings: {e(title)}</title>
<style>
body {{ font-family: Helvetica, Arial, sans-serif; margin: 2rem; color: #222; }}
table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
th, td {{ border: 1px solid #999; padding: 6px 8px; vertical-align: top; text-align: left; }}
th {{ background: #eee; }}
.legend {{ font-size: 12px; color: #444; margin-top: 1rem; }}
</style></head><body>
<h1>Summary of findings</h1>
<p><strong>{e(title)}</strong>{('<br>' + e(question)) if question else ''}</p>
<table><thead><tr><th>Outcome</th><th>Anticipated absolute effects (95% CI)</th>
<th>Relative effect (95% CI)</th><th>Participants (studies)</th>
<th>Certainty of the evidence (GRADE)</th><th>Comments</th></tr></thead>
<tbody>{''.join(body)}</tbody></table>
<p class="legend">GRADE certainty: High: {e(MEANINGS['high'])} Moderate: {e(MEANINGS['moderate'])}
Low: {e(MEANINGS['low'])} Very low: {e(MEANINGS['very_low'])}</p>
</body></html>
"""


def sof_docx(title: str, question: str, rows: list[dict]) -> bytes:
    import io

    from docx import Document

    doc = Document()
    doc.add_heading("Summary of findings", level=1)
    doc.add_paragraph(title + (f"\n{question}" if question else ""))
    headers = ["Outcome", "Anticipated absolute effects (95% CI)", "Relative effect (95% CI)",
               "Participants (studies)", "Certainty (GRADE)", "Comments"]
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, headers, strict=True):
        cell.text = text
    for r in rows:
        a = r["absolute"]
        cells = table.add_row().cells
        values = [
            r["outcome"],
            (f"{a['comparator']} per 1000 with {r['group2']}; {a['intervention']} per 1000 "
             f"with {r['group1']} ({a['lower']} to {a['upper']})") if a else "–",
            r["effect"],
            f"{r['participants'] if r['participants'] is not None else '–'} ({r['studies']})",
            f"{r['symbol']} {r['certainty_label']}",
            "; ".join(r["reasons"] + ([r["comment"]] if r["comment"] else [])),
        ]
        for cell, text in zip(cells, values, strict=True):
            cell.text = text
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
