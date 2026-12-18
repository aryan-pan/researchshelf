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
