from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_api import create_library, create_member

from researchshelf.models import ClaimEvidence, ProjectClaim


def seed_paper(client: TestClient, token: str, folder: Path, title: str) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    make_pdf(folder / f"{title.lower().replace(' ', '-')}.pdf", title=title)
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    return next(p for p in papers if p["title"] == title)


def highlight(client: TestClient, token: str, paper_id: int, quote: str, page: int = 3) -> dict:
    resp = client.post(
        f"/api/papers/{paper_id}/annotations",
        json={"page": page, "rects": [[0.1, 0.2, 0.9, 0.24]], "quote": quote},
        headers=auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def new_project(client: TestClient, token: str, name: str = "Ledger") -> dict:
    resp = client.post("/api/projects", json={"name": name}, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def share_project(client, owner_token, project_id, email, role):
    resp = client.put(
        f"/api/projects/{project_id}/members",
        json={"email": email, "role": role},
        headers=auth(owner_token),
    )
    assert resp.status_code == 200, resp.text


def new_claim(client, token, project_id, text="Warmup increases stability") -> dict:
    resp = client.post(
        f"/api/projects/{project_id}/claims", json={"text": text}, headers=auth(token)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def link(client, token, project_id, claim_id, **body) -> dict:
    resp = client.post(
        f"/api/projects/{project_id}/claims/{claim_id}/evidence",
        json=body,
        headers=auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def count(client, model, *where) -> int:
    with client.app.state.sessionmaker() as db:
        return db.scalar(select(func.count(model.id)).where(*where)) or 0


def test_claim_crud_with_supporting_and_contradicting_evidence(
    client: TestClient, admin_token: str, tmp_path: Path
):
    paper = seed_paper(client, admin_token, tmp_path / "lib", "Learning Rate Warmup")
    other = seed_paper(client, admin_token, tmp_path / "lib2", "Adam Without Warmup")
    mark = highlight(client, admin_token, paper["id"], "warmup stabilizes early training", 4)
    project = new_project(client, admin_token)

    claim = new_claim(client, admin_token, project["id"], "  Warmup stabilizes training  ")
    assert claim["text"] == "Warmup stabilizes training"
    assert claim["evidence"] == []
    assert claim["author"] == "Admin"

    claim = link(
        client, admin_token, project["id"], claim["id"],
        annotation_id=mark["id"], stance="supports", note="Fig. 2",
    )
    claim = link(
        client, admin_token, project["id"], claim["id"],
        paper_id=other["id"], stance="contradicts",
    )
    supports, contradicts = claim["evidence"]
    assert supports["kind"] == "highlight"
    assert supports["stance"] == "supports"
    assert supports["quote"] == "warmup stabilizes early training"
    assert supports["page"] == 4
    assert supports["paper_id"] == paper["id"]
    assert supports["note"] == "Fig. 2"
    assert supports["openable"] is True
    assert contradicts["kind"] == "paper"
    assert contradicts["stance"] == "contradicts"
    assert contradicts["title"] == "Adam Without Warmup"

    # Linking the same highlight again updates it rather than duplicating it.
    claim = link(
        client, admin_token, project["id"], claim["id"],
        annotation_id=mark["id"], stance="contradicts",
    )
    assert len(claim["evidence"]) == 2
    assert claim["evidence"][0]["stance"] == "contradicts"

    resp = client.patch(
        f"/api/projects/{project['id']}/claims/{claim['id']}/evidence/{supports['id']}",
        json={"stance": "supports", "note": "see appendix"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["evidence"][0]["note"] == "see appendix"

    resp = client.patch(
        f"/api/projects/{project['id']}/claims/{claim['id']}",
        json={"text": "Warmup stabilizes early training"},
        headers=auth(admin_token),
    )
    assert resp.json()["text"] == "Warmup stabilizes early training"

    listed = client.get(
        f"/api/projects/{project['id']}/claims", headers=auth(admin_token)
    ).json()
    assert [c["id"] for c in listed] == [claim["id"]]

    resp = client.delete(
        f"/api/projects/{project['id']}/claims/{claim['id']}/evidence/{contradicts['id']}",
        headers=auth(admin_token),
    )
    assert resp.status_code == 204
    assert client.delete(
        f"/api/projects/{project['id']}/claims/{claim['id']}", headers=auth(admin_token)
    ).status_code == 204
    assert client.get(
        f"/api/projects/{project['id']}/claims", headers=auth(admin_token)
    ).json() == []
    assert count(client, ClaimEvidence) == 0


def test_evidence_must_name_exactly_one_target_and_text_is_required(
    client: TestClient, admin_token: str, tmp_path: Path
):
    paper = seed_paper(client, admin_token, tmp_path / "lib", "Some Paper")
    mark = highlight(client, admin_token, paper["id"], "a passage")
    project = new_project(client, admin_token)
    claim = new_claim(client, admin_token, project["id"])
    url = f"/api/projects/{project['id']}/claims/{claim['id']}/evidence"
    both = {"annotation_id": mark["id"], "paper_id": paper["id"], "stance": "supports"}
    assert client.post(url, json=both, headers=auth(admin_token)).status_code == 422
    neither = {"stance": "supports"}
    assert client.post(url, json=neither, headers=auth(admin_token)).status_code == 422
    bad = {"paper_id": paper["id"], "stance": "maybe"}
    assert client.post(url, json=bad, headers=auth(admin_token)).status_code == 422
    assert client.post(
        f"/api/projects/{project['id']}/claims", json={"text": "   "}, headers=auth(admin_token)
    ).status_code == 422


def test_viewer_reads_but_cannot_edit_and_non_member_gets_404(
    client: TestClient, admin_token: str, tmp_path: Path
):
    paper = seed_paper(client, admin_token, tmp_path / "lib", "Role Paper")
    project = new_project(client, admin_token)
    claim = new_claim(client, admin_token, project["id"])
    viewer = create_member(client, admin_token, "viewer@lab.edu")
    outsider = create_member(client, admin_token, "outsider@lab.edu")
    share_project(client, admin_token, project["id"], "viewer@lab.edu", "viewer")
    base = f"/api/projects/{project['id']}/claims"

    assert client.get(base, headers=auth(viewer)).status_code == 200
    assert client.post(base, json={"text": "x"}, headers=auth(viewer)).status_code == 403
    assert client.patch(
        f"{base}/{claim['id']}", json={"text": "x"}, headers=auth(viewer)
    ).status_code == 403
    assert client.delete(f"{base}/{claim['id']}", headers=auth(viewer)).status_code == 403
    assert client.post(
        f"{base}/{claim['id']}/evidence",
        json={"paper_id": paper["id"], "stance": "supports"},
        headers=auth(viewer),
    ).status_code == 403

    assert client.get(base, headers=auth(outsider)).status_code == 404
    assert client.post(base, json={"text": "x"}, headers=auth(outsider)).status_code == 404
    assert client.delete(f"{base}/{claim['id']}", headers=auth(outsider)).status_code == 404

    # A claim id from another project is not reachable through this one.
    other = new_project(client, admin_token, "Other")
    assert client.delete(
        f"/api/projects/{other['id']}/claims/{claim['id']}", headers=auth(admin_token)
    ).status_code == 404


def test_unreadable_evidence_is_redacted_but_its_stance_shows(
    client: TestClient, admin_token: str, tmp_path: Path
):
    """A collaborator on the project who cannot read the library sees that
    the evidence exists and which way it points, never the passage."""
    in_project = seed_paper(client, admin_token, tmp_path / "a", "Collected Paper")
    outside = seed_paper(client, admin_token, tmp_path / "b", "Private Paper")
    secret = highlight(client, admin_token, in_project["id"], "the secret passage", 9)
    project = new_project(client, admin_token)
    client.put(
        f"/api/projects/{project['id']}/papers/{in_project['id']}", headers=auth(admin_token)
    )
    claim = new_claim(client, admin_token, project["id"])
    link(client, admin_token, project["id"], claim["id"],
         annotation_id=secret["id"], stance="supports", note="key result")
    link(client, admin_token, project["id"], claim["id"],
         paper_id=outside["id"], stance="contradicts")

    editor = create_member(client, admin_token, "editor@lab.edu")
    share_project(client, admin_token, project["id"], "editor@lab.edu", "editor")
    claims = client.get(
        f"/api/projects/{project['id']}/claims", headers=auth(editor)
    ).json()
    highlight_link, paper_link = claims[0]["evidence"]

    assert highlight_link["stance"] == "supports"
    assert highlight_link["kind"] == "highlight"
    assert highlight_link["openable"] is False
    assert highlight_link["quote"] == ""
    assert highlight_link["page"] is None
    assert highlight_link["library_id"] is None
    assert highlight_link["annotation_id"] is None
    assert highlight_link["note"] == "key result"
    # The paper is in the project, where collaborators already see it.
    assert highlight_link["title"] == "Collected Paper"

    assert paper_link["stance"] == "contradicts"
    assert paper_link["openable"] is False
    assert paper_link["title"] == ""
    assert paper_link["paper_id"] is None

    # The editor cannot link evidence they cannot read.
    url = f"/api/projects/{project['id']}/claims/{claim['id']}/evidence"
    assert client.post(
        url, json={"annotation_id": secret["id"], "stance": "supports"}, headers=auth(editor)
    ).status_code == 404
    assert client.post(
        url, json={"paper_id": outside["id"], "stance": "supports"}, headers=auth(editor)
    ).status_code == 404

    brief = client.get(f"/api/projects/{project['id']}/brief", headers=auth(editor)).text
    assert "the secret passage" not in brief
    assert "Private Paper" not in brief
    assert "Contradicts: evidence in a library you cannot access" in brief


def test_brief_lists_claims_with_their_evidence(
    client: TestClient, admin_token: str, tmp_path: Path
):
    paper = seed_paper(client, admin_token, tmp_path / "lib", "Brief Paper")
    mark = highlight(client, admin_token, paper["id"], "loss drops sharply", 2)
    project = new_project(client, admin_token)
    claim = new_claim(client, admin_token, project["id"], "Loss falls with warmup")
    new_claim(client, admin_token, project["id"], "Unbacked claim")
    link(client, admin_token, project["id"], claim["id"],
         annotation_id=mark["id"], stance="supports", note="table 1")

    brief = client.get(f"/api/projects/{project['id']}/brief", headers=auth(admin_token)).text
    assert "## Claims (2)" in brief
    assert "### Loss falls with warmup" in brief
    assert "- Supports: “loss drops sharply” — Brief Paper, p. 2 — note: table 1" in brief
    assert "### Unbacked claim\n\n- No evidence linked yet." in brief
    assert brief.index("## Claims") < brief.index("## For agents")

    empty = new_project(client, admin_token, "Empty")
    assert "## Claims" not in client.get(
        f"/api/projects/{empty['id']}/brief", headers=auth(admin_token)
    ).text


def test_deleting_a_project_removes_its_claims_and_links(
    client: TestClient, admin_token: str, tmp_path: Path
):
    paper = seed_paper(client, admin_token, tmp_path / "lib", "Project Delete Paper")
    project = new_project(client, admin_token)
    claim = new_claim(client, admin_token, project["id"])
    link(client, admin_token, project["id"], claim["id"],
         paper_id=paper["id"], stance="supports")

    assert client.delete(
        f"/api/projects/{project['id']}", headers=auth(admin_token)
    ).status_code == 204
    assert count(client, ProjectClaim) == 0
    assert count(client, ClaimEvidence) == 0

    # The next project to take the reused id starts with an empty ledger.
    other = create_member(client, admin_token, "next@lab.edu")
    reused = new_project(client, other, "Fresh")
    assert reused["id"] == project["id"]
    assert client.get(
        f"/api/projects/{reused['id']}/claims", headers=auth(other)
    ).json() == []


def test_deleting_a_highlight_removes_its_evidence_links(
    client: TestClient, admin_token: str, tmp_path: Path
):
    paper = seed_paper(client, admin_token, tmp_path / "lib", "Highlight Delete Paper")
    mark = highlight(client, admin_token, paper["id"], "to be deleted")
    project = new_project(client, admin_token)
    claim = new_claim(client, admin_token, project["id"])
    link(client, admin_token, project["id"], claim["id"],
         annotation_id=mark["id"], stance="supports")

    assert client.delete(
        f"/api/annotations/{mark['id']}", headers=auth(admin_token)
    ).status_code == 204
    assert count(client, ClaimEvidence, ClaimEvidence.annotation_id == mark["id"]) == 0

    # A new highlight reusing the id must not inherit the old link.
    again = highlight(client, admin_token, paper["id"], "a different passage")
    claims = client.get(
        f"/api/projects/{project['id']}/claims", headers=auth(admin_token)
    ).json()
    assert again["id"] == mark["id"]
    assert claims[0]["evidence"] == []


def test_merging_duplicates_moves_evidence_to_the_keeper(
    client: TestClient, admin_token: str, library_dir: Path
):
    title = "Ionospheric Drift Models Under Storm Conditions"
    make_pdf(library_dir / "a.pdf", title=title, author="Rivera")
    make_pdf(library_dir / "b.pdf", title=title, author="Okonkwo")
    library_id = create_library(client, admin_token, library_dir)
    scan(client, admin_token, library_id)
    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()
    keep, merged = papers[0], papers[1]
    mark = highlight(client, admin_token, merged["id"], "storms shift the drift", 5)

    project = new_project(client, admin_token)
    one = new_claim(client, admin_token, project["id"], "Storms shift drift")
    two = new_claim(client, admin_token, project["id"], "Both versions cited")
    link(client, admin_token, project["id"], one["id"],
         annotation_id=mark["id"], stance="supports")
    link(client, admin_token, project["id"], one["id"],
         paper_id=merged["id"], stance="contradicts")
    # Claim two cites both entries; after the merge it keeps one link.
    link(client, admin_token, project["id"], two["id"],
         paper_id=keep["id"], stance="supports")
    link(client, admin_token, project["id"], two["id"],
         paper_id=merged["id"], stance="contradicts")

    resp = client.post(
        f"/api/libraries/{library_id}/duplicates/merge",
        json={"keep_id": keep["id"], "merge_ids": [merged["id"]]},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    assert count(client, ClaimEvidence, ClaimEvidence.paper_id == merged["id"]) == 0

    claims = client.get(
        f"/api/projects/{project['id']}/claims", headers=auth(admin_token)
    ).json()
    first, second = claims
    by_kind = {e["kind"]: e for e in first["evidence"]}
    # The highlight link followed its annotation to the keeper.
    assert by_kind["highlight"]["paper_id"] == keep["id"]
    assert by_kind["highlight"]["quote"] == "storms shift the drift"
    assert by_kind["paper"]["paper_id"] == keep["id"]
    assert by_kind["paper"]["stance"] == "contradicts"
    assert [(e["paper_id"], e["stance"]) for e in second["evidence"]] == [
        (keep["id"], "supports")
    ]


def test_evidence_search_hits_carry_the_highlight_id(
    client: TestClient, admin_token: str, tmp_path: Path
):
    paper = seed_paper(client, admin_token, tmp_path / "lib", "Search Paper")
    mark = highlight(client, admin_token, paper["id"], "attachable passage")
    hits = client.get(
        "/api/evidence", params={"q": "attachable"}, headers=auth(admin_token)
    ).json()
    assert hits[0]["annotation_id"] == mark["id"]
