from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_workflow import seed_library

from researchshelf import integrity
from researchshelf.manuscript_audit import cited_keys, cites_everything


def _by_title(papers: list[dict]) -> dict[str, dict]:
    return {p["title"]: p for p in papers}


def _manuscript(client: TestClient, token: str, content: str, **extra) -> dict:
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Draft", **extra}, headers=auth(token)
    ).json()
    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"content": content},
        headers=auth(token),
    )
    return manuscript


def _audit(client: TestClient, token: str, manuscript: dict) -> dict:
    resp = client.get(f"/api/manuscripts/{manuscript['id']}/audit", headers=auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_parser_handles_the_natbib_family_and_optional_arguments():
    source = r"""
    \citep[see][p.~4]{a,b} \citet*{c} \citealp{ b }
    \cite{a} \citeauthor{d} \citeyear{e}
    % \cite{commented}
    \text{notacite}
    """
    assert cited_keys(source) == ["a", "b", "c", "d", "e"]
    assert cites_everything(source) is False


def test_nocite_wildcard_is_reported_apart_from_real_keys():
    source = r"\nocite{*} \nocite{alpha} \cite{beta}"
    assert cited_keys(source) == ["alpha", "beta"]
    assert cites_everything(source) is True
    assert cites_everything(r"\cite{star}") is False


def test_audit_counts_citations_and_flags_keys_that_resolve_to_nothing(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = _by_title(seed_library(client, admin_token, library_dir, ["Alpha", "Beta"]))
    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    alpha_key = keys[str(papers["Alpha"]["id"])]

    manuscript = _manuscript(
        client,
        admin_token,
        rf"\cite{{{alpha_key}}} and \citep[cf.][]{{{alpha_key},smith1999ghost}}",
    )
    report = _audit(client, admin_token, manuscript)

    assert report["cited_count"] == 1
    assert report["unresolved"] == ["smith1999ghost"]
    assert report["retracted"] == []
    assert report["superseded"] == []
    assert report["uncited_project_papers"] == []
    assert report["cites_everything"] is False


def test_empty_draft_has_nothing_to_flag(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed_library(client, admin_token, library_dir, ["Alpha"])
    manuscript = _manuscript(client, admin_token, "No citations here.")
    report = _audit(client, admin_token, manuscript)
    assert report["cited_count"] == 0
    assert report["unresolved"] == []
    assert report["retracted"] == []


def test_audit_flags_a_cited_retracted_paper_with_its_notice(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = _by_title(seed_library(client, admin_token, library_dir, ["Alpha", "Beta"]))
    library_id = papers["Alpha"]["library_id"]
    client.patch(
        f"/api/papers/{papers['Alpha']['id']}",
        json={"doi": "10.1/retracted"},
        headers=auth(admin_token),
    )
    monkeypatch.setattr(
        integrity,
        "check_retraction",
        lambda doi, timeout=15: {
            "retracted": doi == "10.1/retracted",
            "source_url": "https://doi.org/10.1/notice",
        },
    )
    job = client.post(
        f"/api/libraries/{library_id}/retractions/check", headers=auth(admin_token)
    )
    wait_job(client, admin_token, job.json())

    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    alpha_key = keys[str(papers["Alpha"]["id"])]
    beta_key = keys[str(papers["Beta"]["id"])]
    manuscript = _manuscript(
        client, admin_token, rf"\citep{{{alpha_key},{beta_key}}}"
    )
    report = _audit(client, admin_token, manuscript)

    assert report["cited_count"] == 2
    assert [r["citekey"] for r in report["retracted"]] == [alpha_key]
    flagged = report["retracted"][0]
    assert flagged["paper_id"] == papers["Alpha"]["id"]
    assert flagged["title"] == "Alpha"
    assert flagged["source_url"] == "https://doi.org/10.1/notice"
    assert flagged["checked_at"]


def test_audit_flags_a_cited_preprint_with_a_published_version(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    client.patch(
        f"/api/papers/{papers[0]['id']}",
        json={"arxiv_id": "1706.03762"},
        headers=auth(admin_token),
    )
    monkeypatch.setattr(
        integrity,
        "find_published_version",
        lambda title, timeout=15, threshold=0.8: {
            "doi": "10.5555/published",
            "venue": "NeurIPS",
            "year": 2017,
        },
    )
    job = client.post(
        f"/api/libraries/{library_id}/preprints/check", headers=auth(admin_token)
    )
    wait_job(client, admin_token, job.json())

    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    manuscript = _manuscript(
        client, admin_token, rf"\cite{{{keys[str(papers[0]['id'])]}}}"
    )
    report = _audit(client, admin_token, manuscript)

    assert len(report["superseded"]) == 1
    assert report["superseded"][0]["published_doi"] == "10.5555/published"
    assert report["superseded"][0]["published_venue"] == "NeurIPS"

    client.post(
        f"/api/papers/{papers[0]['id']}/published-update/dismiss",
        headers=auth(admin_token),
    )
    assert _audit(client, admin_token, manuscript)["superseded"] == []


def test_audit_lists_project_papers_the_draft_never_cites(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = _by_title(seed_library(client, admin_token, library_dir, ["Alpha", "Beta"]))
    project = client.post(
        "/api/projects", json={"name": "Survey"}, headers=auth(admin_token)
    ).json()
    for paper in papers.values():
        resp = client.put(
            f"/api/projects/{project['id']}/papers/{paper['id']}",
            headers=auth(admin_token),
        )
        assert resp.status_code == 204, resp.text
    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    alpha_key = keys[str(papers["Alpha"]["id"])]

    manuscript = _manuscript(
        client, admin_token, rf"\cite{{{alpha_key}}}", project_id=project["id"]
    )
    report = _audit(client, admin_token, manuscript)

    assert [p["citekey"] for p in report["uncited_project_papers"]] == [
        keys[str(papers["Beta"]["id"])]
    ]
    assert report["uncited_project_papers"][0]["title"] == "Beta"

    unbound = _manuscript(client, admin_token, rf"\cite{{{alpha_key}}}")
    assert _audit(client, admin_token, unbound)["uncited_project_papers"] == []


def test_rich_text_citations_are_audited_through_the_latex_conversion(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    alpha_key = keys[str(papers[0]["id"])]

    manuscript = _manuscript(
        client,
        admin_token,
        f"As shown [@{alpha_key}], and also [@nobody2000missing].",
        mode="rich",
    )
    report = _audit(client, admin_token, manuscript)

    assert report["cited_count"] == 1
    assert report["unresolved"] == ["nobody2000missing"]
