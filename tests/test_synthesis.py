import math
from pathlib import Path

import pytest
from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from test_api import create_library, create_member

from researchshelf import synthesis


def _project(client, admin_token):
    project = client.post("/api/projects", json={"name": "Thesis"},
                          headers=auth(admin_token)).json()
    student = create_member(client, admin_token, "sam@lab.edu")
    viewer = create_member(client, admin_token, "vic@lab.edu")
    outsider = create_member(client, admin_token, "out@lab.edu")
    for email, role in (("sam@lab.edu", "editor"), ("vic@lab.edu", "viewer")):
        client.put(f"/api/projects/{project['id']}/members",
                   json={"email": email, "role": role}, headers=auth(admin_token))
    return project, student, viewer, outsider


def test_effect_sizes():
    y, v = synthesis.effect("md", {"mean1": 10, "sd1": 2, "n1": 20, "mean2": 8, "sd2": 2,
                                   "n2": 20})
    assert (y, v) == (2.0, 0.4)
    g, v = synthesis.effect("smd", {"mean1": 10, "sd1": 2, "n1": 20, "mean2": 8, "sd2": 2,
                                    "n2": 20})
    assert g == pytest.approx(0.98, abs=1e-3) and v == pytest.approx(0.112, abs=1e-3)
    y, v = synthesis.effect("or", {"events1": 10, "n1": 100, "events2": 20, "n2": 100})
    assert math.exp(y) == pytest.approx(0.4444, abs=1e-4)
    assert v == pytest.approx(1 / 10 + 1 / 90 + 1 / 20 + 1 / 80)
    y, _ = synthesis.effect("rr", {"events1": 0, "n1": 50, "events2": 5, "n2": 50})
    assert math.exp(y) < 1  # zero cell corrected
    y, v = synthesis.effect("rr", {"mode": "estimate", "estimate": 0.8, "lower": 0.64,
                                   "upper": 1.0})
    assert math.exp(y) == pytest.approx(0.8)
    assert math.sqrt(v) == pytest.approx((math.log(1.0) - math.log(0.64)) / (2 * 1.959964))
    for bad in ({"mean1": 1}, {"mean1": 1, "sd1": 0, "n1": 5, "mean2": 1, "sd2": 1, "n2": 5}):
        with pytest.raises(synthesis.InputError):
            synthesis.effect("md", bad)
    with pytest.raises(synthesis.InputError):
        synthesis.effect("or", {"events1": 0, "n1": 10, "events2": 0, "n2": 10})
    with pytest.raises(synthesis.InputError):
        synthesis.effect("generic", {"estimate": 2, "lower": 0, "upper": 1})


def test_pooling():
    effects = [(0.5, 0.04), (0.2, 0.09), (0.9, 0.05)]
    fixed = synthesis.pool(effects, "fixed")
    assert fixed.estimate == pytest.approx(0.5832, abs=1e-4)
    assert fixed.q == pytest.approx(3.811, abs=1e-3) and fixed.df == 2
    assert fixed.i2 == pytest.approx(47.53, abs=0.01)
    assert fixed.q_p == pytest.approx(math.exp(-fixed.q / 2))  # χ² with 2 df
    rand = synthesis.pool(effects, "random")
    assert rand.tau2 == pytest.approx(0.0508, abs=1e-4)
    assert rand.se > fixed.se and sum(rand.weights) == pytest.approx(100)
    assert synthesis.chi2_sf(3.841459, 1) == pytest.approx(0.05, abs=1e-6)
    assert synthesis.chi2_sf(18.307, 10) == pytest.approx(0.05, abs=1e-4)
    one = synthesis.pool([(0.3, 0.01)], "random")
    assert one.estimate == 0.3 and one.i2 == 0 and one.tau2 == 0


def _papers(client, token, tmp_path, project_id):
    folder = tmp_path / "lib"
    folder.mkdir()
    for name in ("Trial A", "Trial B", "Trial C"):
        make_pdf(folder / f"{name}.pdf", title=name)
    library_id = create_library(client, token, folder)
    client.post(f"/api/libraries/{library_id}/members",
                json={"email": "sam@lab.edu", "role": "viewer"}, headers=auth(token))
    scan(client, token, library_id)
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    for p in papers:
        client.put(f"/api/projects/{project_id}/papers/{p['id']}", headers=auth(token))
    return {p["title"]: p["id"] for p in papers}


def test_meta_analysis_api(client: TestClient, admin_token: str, tmp_path: Path):
    project, student, viewer, outsider = _project(client, admin_token)
    pid = project["id"]
    papers = _papers(client, admin_token, tmp_path, pid)
    base = f"/api/projects/{pid}/meta-analyses"
    assert client.post(base, json={"name": "x"}, headers=auth(viewer)).status_code == 403
    assert client.get(base, headers=auth(outsider)).status_code == 404

    analysis = client.post(base, json={"name": "Mortality", "measure": "or", "model": "fixed",
                                       "group1": "Drug", "group2": "Placebo"},
                           headers=auth(student)).json()
    aid = analysis["id"]
    url = f"/api/meta-analyses/{aid}/studies"
    client.put(f"{url}/{papers['Trial A']}", json={"label": "A 2019", "inputs": {
        "events1": 10, "n1": 100, "events2": 20, "n2": 100}}, headers=auth(student))
    client.put(f"{url}/{papers['Trial B']}", json={"inputs": {
        "mode": "estimate", "estimate": 0.7, "lower": 0.5, "upper": 0.98}}, headers=auth(student))
    out = client.put(f"{url}/{papers['Trial C']}", json={"inputs": {"events1": "x"}},
                     headers=auth(student)).json()
    a, b, c = out["studies"]
    assert a["label"] == "A 2019" and a["estimate"] == pytest.approx(0.4444, abs=1e-4)
    assert b["label"] == "Trial B" and b["lower"] == pytest.approx(0.5)
    assert c["estimate"] is None and "events1" in c["error"]
    assert out["pooled"]["k"] == 2 and out["ratio"] is True
    assert a["weight"] + b["weight"] == pytest.approx(100)
    assert 0.4444 < out["pooled"]["estimate"] < 0.7

    assert client.put(f"{url}/999999", json={"inputs": {}},
                      headers=auth(student)).status_code == 422
    listed = client.get(base, headers=auth(viewer)).json()
    assert [a["name"] for a in listed["analyses"]] == ["Mortality"]
    # The viewer can't open the library: the papers are listed without titles.
    assert [p["title"] for p in listed["papers"]] == ["A paper you can't open"] * 3
    assert listed["analyses"][0]["studies"][0]["title"] == "A paper you can't open"
    mine = client.get(base, headers=auth(student)).json()
    assert {p["title"] for p in mine["papers"]} == set(papers)
    csv = client.get(f"/api/meta-analyses/{aid}/studies.csv", headers=auth(viewer)).text
    assert csv.splitlines()[0].startswith("study,paper_id,") and "Pooled (fixed, k=2)" in csv

    patched = client.patch(f"/api/meta-analyses/{aid}", json={"model": "random"},
                           headers=auth(student)).json()
    assert patched["model"] == "random"
    counts = client.get(f"/api/projects/{pid}/synthesis", headers=auth(viewer)).json()["counts"]
    assert counts == {"meta": 1, "rob": 0}
    assert client.get(f"/api/projects/{pid}/synthesis",
                      headers=auth(outsider)).status_code == 404
    client.delete(f"{url}/{papers['Trial C']}", headers=auth(student))
    assert client.delete(f"/api/meta-analyses/{aid}", headers=auth(viewer)).status_code == 403
    assert client.delete(f"/api/meta-analyses/{aid}", headers=auth(student)).status_code == 204


def test_risk_of_bias(client: TestClient, admin_token: str, tmp_path: Path):
    project, student, viewer, outsider = _project(client, admin_token)
    pid = project["id"]
    papers = _papers(client, admin_token, tmp_path, pid)
    trial = papers["Trial A"]
    url = f"/api/projects/{pid}/risk-of-bias"
    low = {d: "low" for d in ("d1", "d2", "d3", "d4", "d5")}

    assert client.put(f"{url}/{trial}", json={"judgments": low},
                      headers=auth(viewer)).status_code == 403
    mine = client.put(f"{url}/{trial}", json={"judgments": {**low, "d3": "some", "d9": "x"}},
                      headers=auth(student)).json()
    assert mine["overall"] == "some"

    # The admin has not assessed it yet: the student's judgments stay hidden.
    rows = {r["paper"]["id"]: r for r in client.get(url, headers=auth(admin_token)).json()["rows"]}
    assert rows[trial]["others_count"] == 1 and rows[trial]["others"] == []
    assert rows[trial]["mine"] is None
    assert rows[trial]["final"] is None
    assert str(trial) not in client.get(f"{url}.csv?tool=rob2", headers=auth(admin_token)).text
    blind = client.post(f"/api/projects/{pid}/meta-analyses", json={"name": "b", "measure": "md"},
                        headers=auth(admin_token)).json()
    shown = client.put(f"/api/meta-analyses/{blind['id']}/studies/{trial}", json={"inputs": {}},
                       headers=auth(admin_token)).json()
    assert shown["studies"][0]["rob"] is None
    client.delete(f"/api/meta-analyses/{blind['id']}", headers=auth(admin_token))
    # Someone who only reads the project sees the one assessment there is.
    seen = {r["paper"]["id"]: r for r in client.get(url, headers=auth(viewer)).json()["rows"]}
    assert seen[trial]["final"]["overall"] == "some"

    client.put(f"{url}/{trial}", json={"judgments": {**low, "d3": "high"}},
               headers=auth(admin_token))
    rows = {r["paper"]["id"]: r for r in client.get(url, headers=auth(admin_token)).json()["rows"]}
    row = rows[trial]
    assert row["others"][0]["judgments"]["d3"] == "some" and row["conflicts"] == ["d3"]
    assert row["final"] is None

    client.put(f"{url}/{trial}/consensus", json={"judgments": {**low, "d3": "some"}},
               headers=auth(admin_token))
    rows = {r["paper"]["id"]: r for r in client.get(url, headers=auth(viewer)).json()["rows"]}
    assert rows[trial]["final"]["overall"] == "some" and rows[trial]["consensus"]["by"]

    assert client.put(f"{url}/{trial}", json={"tool": "nope"},
                      headers=auth(student)).status_code == 422
    robins = client.put(f"{url}/{papers['Trial B']}", json={
        "tool": "robins_i", "judgments": {f"d{i}": "moderate" for i in range(1, 8)},
        "overall": "serious"}, headers=auth(student)).json()
    assert robins["overall"] == "serious"
    csv = client.get(f"{url}.csv?tool=rob2", headers=auth(viewer)).text
    assert "Randomisation process" in csv.splitlines()[0] and str(trial) in csv

    # A study's overall risk of bias shows next to its effect.
    analysis = client.post(f"/api/projects/{pid}/meta-analyses", json={"name": "x", "measure": "md"},
                           headers=auth(student)).json()
    out = client.put(f"/api/meta-analyses/{analysis['id']}/studies/{trial}", json={"inputs": {
        "mean1": 5, "sd1": 1, "n1": 30, "mean2": 4, "sd2": 1, "n2": 30}},
        headers=auth(student)).json()
    assert out["studies"][0]["rob"] == "some"

    client.delete(f"/api/projects/{pid}", headers=auth(admin_token))
    from researchshelf.models import MetaAnalysis, RobAssessment, RobConsensus
    db = client.app.state.sessionmaker()
    try:
        for model in (MetaAnalysis, RobAssessment, RobConsensus):
            assert db.query(model).count() == 0
    finally:
        db.close()


def test_deleting_a_paper_drops_its_study_and_bias_rows(
    client: TestClient, admin_token: str, tmp_path: Path
):
    from researchshelf.models import MetaStudy, RobAssessment

    project, student, *_ = _project(client, admin_token)
    pid = project["id"]
    papers = _papers(client, admin_token, tmp_path, pid)
    gone = papers["Trial A"]
    aid = client.post(f"/api/projects/{pid}/meta-analyses", json={"name": "M", "measure": "or"},
                      headers=auth(student)).json()["id"]
    client.put(f"/api/meta-analyses/{aid}/studies/{gone}", json={"inputs": {
        "events1": 1, "n1": 10, "events2": 2, "n2": 10}}, headers=auth(student))
    client.put(f"/api/projects/{pid}/risk-of-bias/{gone}",
               json={"judgments": {"d1": "low"}}, headers=auth(student))
    with client.app.state.sessionmaker() as db:
        for model in (MetaStudy, RobAssessment):
            assert db.query(model).filter(model.paper_id == gone).count() == 1, model.__name__

    assert client.delete(f"/api/papers/{gone}", headers=auth(admin_token)).status_code == 204
    with client.app.state.sessionmaker() as db:
        for model in (MetaStudy, RobAssessment):
            assert db.query(model).filter(model.paper_id == gone).count() == 0, model.__name__
    out = client.get(f"/api/projects/{pid}/meta-analyses", headers=auth(student)).json()
    assert out["analyses"][0]["studies"] == []


def _trials(client, token, tmp_path, project_id, n):
    folder = tmp_path / "trials"
    folder.mkdir()
    for i in range(n):
        make_pdf(folder / f"t{i:02d}.pdf", title=f"BCG trial {i:02d}")
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    for p in papers:
        client.put(f"/api/projects/{project_id}/papers/{p['id']}", headers=auth(token))
    return [p["id"] for p in sorted(papers, key=lambda p: p["title"])]


def test_methods_checks_and_grade(client: TestClient, admin_token: str, tmp_path: Path):
    from test_metastats import BCG, REF

    from researchshelf.models import MetaAnalysisMethod

    project, student, viewer, _ = _project(client, admin_token)
    pid = project["id"]
    ids = _trials(client, admin_token, tmp_path, pid, len(BCG))
    created = client.post(f"/api/projects/{pid}/meta-analyses", json={
        "name": "TB", "outcome": "Tuberculosis", "measure": "rr", "group1": "BCG",
        "group2": "No vaccine"}, headers=auth(student)).json()
    aid = created["id"]
    # New analyses use REML with the HKSJ interval.
    assert created["methods"]["tau2_method"] == "reml" and created["methods"]["hksj"] is True
    assert created["methods"]["pooling_options"] == ["iv", "mh"]
    for i, ((a, b, c, d), paper_id) in enumerate(zip(BCG, ids, strict=True)):
        out = client.put(f"/api/meta-analyses/{aid}/studies/{paper_id}", json={"inputs": {
            "events1": a, "n1": a + b, "events2": c, "n2": c + d,
            "subgroup": "Cold climate" if i % 2 else "Warm climate"}},
            headers=auth(student)).json()
    pooled = out["pooled"]
    assert math.log(pooled["estimate"]) == pytest.approx(REF["reml_est"], rel=1e-6)
    assert math.log(pooled["lower"]) == pytest.approx(REF["hk_lower"], rel=1e-6)
    # With HKSJ the prediction interval uses its standard error (as metafor's
    # predict() does for test="knha"): t(11) = 2.200985160091639.
    half = 2.200985160091639 * math.sqrt(REF["tau2_reml"] + REF["hk_se"] ** 2)
    assert math.log(pooled["pi_upper"]) == pytest.approx(REF["reml_est"] + half, rel=1e-6)
    assert pooled["ci_method"] == "hksj" and pooled["t_df"] == 12
    assert out["studies"][0]["se"] > 0 and out["studies"][0]["participants"] == 262
    # k = 13: the small-study test runs (Egger for a risk ratio).
    assert out["small_study"]["test"] == "egger"
    assert out["small_study"]["p"] == pytest.approx(REF["egger_p"], rel=1e-6)
    assert len(out["leave_one_out"]) == 13
    names = [g["name"] for g in out["subgroups"]["groups"]]
    assert names == ["Cold climate", "Warm climate"] and out["subgroups"]["test"]["df"] == 1
    assert out["without_high_risk"] is None

    fixed = client.patch(f"/api/meta-analyses/{aid}", json={
        "model": "fixed", "pooling": "mh"}, headers=auth(student)).json()
    assert fixed["pooled"]["pooling"] == "mh"
    assert math.log(fixed["pooled"]["estimate"]) == pytest.approx(REF["mh_logrr"], rel=1e-6)
    assert sum(s["weight"] for s in fixed["studies"]) == pytest.approx(100)

    # An analysis from before methods were stored pools as it always did.
    db = client.app.state.sessionmaker()
    try:
        db.query(MetaAnalysisMethod).filter_by(analysis_id=aid).delete()
        db.commit()
    finally:
        db.close()
    legacy = client.patch(f"/api/meta-analyses/{aid}", json={"model": "random"},
                          headers=auth(student)).json()
    assert legacy["methods"]["tau2_method"] == "dl" and legacy["pooled"]["ci_method"] == "z"
    assert legacy["pooled"]["tau2"] == pytest.approx(REF["tau2_dl"], rel=1e-6)

    # High risk of bias in two trials: the sensitivity analysis drops them.
    high = {f"d{i}": "high" for i in range(1, 6)}
    for paper_id in ids[:2]:
        client.put(f"/api/projects/{pid}/risk-of-bias/{paper_id}", json={"judgments": high},
                   headers=auth(student))
    out = client.get(f"/api/projects/{pid}/meta-analyses", headers=auth(student)).json()
    analysis = out["analyses"][0]
    assert analysis["without_high_risk"]["k"] == 11
    assert analysis["without_high_risk"]["dropped"] == 2

    grade = client.get(f"/api/meta-analyses/{aid}/grade", headers=auth(viewer)).json()
    domains = {d["id"]: d for d in grade["domains"]}
    # I² is about 92%: inconsistency is suggested, not decided.
    assert domains["inconsistency"]["change"] == -1 and not domains["inconsistency"]["rated"]
    assert "I²" in domains["inconsistency"]["suggested"]["reason"]
    assert domains["imprecision"]["change"] == 0
    assert grade["certainty"] == "moderate" and grade["symbol"] == "⊕⊕⊕◯"
    assert client.put(f"/api/meta-analyses/{aid}/grade", json={},
                      headers=auth(viewer)).status_code == 403
    saved = client.put(f"/api/meta-analyses/{aid}/grade", json={
        "importance": "critical", "ratings": {
            "inconsistency": {"change": -2, "note": "Effects vary with latitude"},
            "indirectness": {"change": -1}, "bogus": {"change": -1},
            "large_effect": {"change": -1}}}, headers=auth(student)).json()
    domains = {d["id"]: d for d in saved["domains"]}
    assert domains["inconsistency"]["rated"] and domains["inconsistency"]["note"]
    assert domains["large_effect"]["change"] == 0  # -1 isn't an upgrade
    assert saved["certainty"] == "very_low" and saved["importance"] == "critical"

    sof = client.get(f"/api/projects/{pid}/summary-of-findings", headers=auth(viewer)).json()
    row = sof["rows"][0]
    assert row["outcome"] == "Tuberculosis" and row["studies"] == 13
    assert row["certainty"] == "very_low" and row["absolute"]["comparator"] > 0
    assert any("Effects vary with latitude" in r for r in row["reasons"])
    page = client.get(f"/api/projects/{pid}/summary-of-findings.html", headers=auth(viewer))
    assert page.status_code == 200 and "⊕◯◯◯" in page.text and "Tuberculosis" in page.text

    client.delete(f"/api/meta-analyses/{aid}", headers=auth(student))
    db = client.app.state.sessionmaker()
    try:
        from researchshelf.models import GradeAssessment
        assert db.query(GradeAssessment).count() == 0
        assert db.query(MetaAnalysisMethod).count() == 0
    finally:
        db.close()


def test_quadas2_and_robins_i_v2(client: TestClient, admin_token: str, tmp_path: Path):
    project, student, viewer, _ = _project(client, admin_token)
    pid = project["id"]
    papers = _papers(client, admin_token, tmp_path, pid)
    url = f"/api/projects/{pid}/risk-of-bias"
    tools = {t["id"]: t for t in client.get(url, headers=auth(viewer)).json()["tools"]}
    assert {"rob2", "robins_i", "robins_i_v2", "quadas2"} <= set(tools)
    applicability = [d for d in tools["quadas2"]["domains"] if not d["in_overall"]]
    assert [d["id"] for d in applicability] == ["a1", "a2", "a3"]

    # Applicability concerns don't make the risk of bias high.
    judged = client.put(f"{url}/{papers['Trial A']}", json={"tool": "quadas2", "judgments": {
        "d1": "low", "d2": "unclear", "d3": "low", "d4": "low",
        "a1": "high", "a2": "high", "a3": "high"}}, headers=auth(student)).json()
    assert judged["overall"] == "unclear"
    v2 = client.put(f"{url}/{papers['Trial B']}", json={"tool": "robins_i_v2", "judgments": {
        "d1": "low_ex", **{f"d{i}": "low" for i in range(2, 8)}}}, headers=auth(student)).json()
    assert v2["overall"] == "low_ex"
    csv = client.get(f"{url}.csv?tool=quadas2", headers=auth(viewer)).text
    assert "Applicability: index test" in csv.splitlines()[0]
