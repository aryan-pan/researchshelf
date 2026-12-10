from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_library, create_member

from researchshelf import citestyles, manuscript_history
from researchshelf.models import Paper


def _papers(client, token, folder):
    folder.mkdir()
    library_id = create_library(client, token, folder)
    for body in (
        {"title": "Attention Is All You Need", "authors": ["Ashish Vaswani", "Noam Shazeer",
         "Niki Parmar"], "year": 2017, "venue": "NeurIPS", "doi": "10.5555/attention"},
        {"title": "BERT: Pre-training of Deep Bidirectional Transformers",
         "authors": ["Jacob Devlin", "Ming-Wei Chang"], "year": 2019, "venue": "NAACL"},
    ):
        resp = client.post(f"/api/libraries/{library_id}/papers", json=body, headers=auth(token))
        assert resp.status_code in (200, 201), resp.text
    return library_id


def _rich(client, token, **extra):
    resp = client.post(
        "/api/manuscripts", json={"name": "Draft", "mode": "rich", **extra}, headers=auth(token)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_style_formatters():
    paper = Paper(title="Attention Is All You Need.", authors=["Ashish Vaswani", "Noam Shazeer",
                  "Niki Parmar"], year=2017, venue="NeurIPS", doi="10.5555/x")
    apa = citestyles.STYLES["apa"]
    assert apa.in_text(paper) == "Vaswani et al., 2017"
    assert apa.entry(paper, 0) == (
        "Vaswani, A., Shazeer, N., & Parmar, N. (2017). Attention Is All You Need. "
        "NeurIPS. https://doi.org/10.5555/x"
    )
    assert citestyles.STYLES["ieee"].entry(paper, 3).startswith(
        "[3] A. Vaswani, N. Shazeer, and N. Parmar, “Attention Is All You Need,” NeurIPS, 2017"
    )
    assert citestyles.STYLES["vancouver"].entry(paper, 1).startswith(
        "1. Vaswani A, Shazeer N, Parmar N. Attention Is All You Need. NeurIPS. 2017."
    )
    assert citestyles.STYLES["chicago"].in_text(paper) == "Vaswani et al. 2017"
    assert citestyles._split("van der Berg, Jan") == ("van der Berg", ["Jan"])
    assert citestyles._split("Ludwig van Beethoven") == ("van Beethoven", ["Ludwig"])


def test_manuscript_citation_styles(client: TestClient, admin_token: str, tmp_path: Path):
    _papers(client, admin_token, tmp_path / "lib")
    ms = _rich(client, admin_token)
    client.patch(f"/api/manuscripts/{ms}", json={
        "content": "BERT [@devlin2019bert] built on [@vaswani2017attention; @devlin2019bert]."
    }, headers=auth(admin_token))

    default = client.get(f"/api/manuscripts/{ms}/citations", headers=auth(admin_token)).json()
    assert default["style"] == "author-year" and default["numeric"] is False
    assert default["labels"]["vaswani2017attention"] == "Vaswani et al., 2017"

    styles = client.get("/api/citation-styles", headers=auth(admin_token)).json()
    assert {"apa", "ieee", "vancouver", "chicago", "harvard"} <= {s["key"] for s in styles}
    assert client.put(f"/api/manuscripts/{ms}/style", json={"style": "mla9"},
                      headers=auth(admin_token)).status_code == 422
    ieee = client.put(f"/api/manuscripts/{ms}/style", json={"style": "ieee"},
                      headers=auth(admin_token)).json()
    # Numbered by first citation.
    assert ieee["labels"] == {"devlin2019bert": "1", "vaswani2017attention": "2"}
    assert (ieee["open"], ieee["close"]) == ("[", "]")
    latex = client.get(f"/api/manuscripts/{ms}/latex", headers=auth(admin_token)).text
    assert "\\usepackage[numbers]{natbib}" in latex and "\\bibliographystyle{ieeetr}" in latex

    # A manuscript started in a biomedical project defaults to Vancouver.
    project = client.post("/api/projects", json={"name": "Trials"}, headers=auth(admin_token))
    pid = project.json()["id"]
    client.put(f"/api/projects/{pid}/domain", json={"domain": "biomedical"},
               headers=auth(admin_token))
    bound = _rich(client, admin_token, project_id=pid)
    assert client.get(f"/api/manuscripts/{bound}/citations",
                      headers=auth(admin_token)).json()["style"] == "vancouver"


def test_version_history(client: TestClient, admin_token: str):
    ms = _rich(client, admin_token)
    original = client.get(f"/api/manuscripts/{ms}", headers=auth(admin_token)).json()["content"]
    for text in ("one", "one two", "one two three"):
        client.patch(f"/api/manuscripts/{ms}", json={"content": text}, headers=auth(admin_token))
    versions = client.get(f"/api/manuscripts/{ms}/versions", headers=auth(admin_token)).json()
    # The text before the first edit, then one session of edits.
    assert len(versions) == 2
    assert versions[0]["words"] == 3
    first = client.get(f"/api/manuscripts/{ms}/versions/{versions[1]['id']}",
                       headers=auth(admin_token)).json()
    assert first["content"] == original

    named = client.post(f"/api/manuscripts/{ms}/versions", json={"label": "Sent to Ana"},
                        headers=auth(admin_token)).json()
    assert named["kind"] == "named"
    client.patch(f"/api/manuscripts/{ms}", json={"content": "rewritten"},
                 headers=auth(admin_token))
    restored = client.post(f"/api/manuscripts/{ms}/versions/{named['id']}/restore",
                           headers=auth(admin_token))
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/manuscripts/{ms}",
                      headers=auth(admin_token)).json()["content"] == "one two three"
    labels = [v["label"] for v in client.get(f"/api/manuscripts/{ms}/versions",
                                             headers=auth(admin_token)).json()]
    assert any(label.startswith("Before restoring") for label in labels)
    assert any(label.startswith("Restored from") for label in labels)

    # Pruning keeps only the newest automatic versions; named ones stay.
    client.put("/api/server-settings", json={"manuscript_version_gap_minutes": 1,
               "manuscript_versions_kept": 10}, headers=auth(admin_token))
    sessionmaker = client.app.state.sessionmaker
    with sessionmaker() as db:
        from researchshelf.models import Manuscript, ManuscriptVersion

        manuscript = db.get(Manuscript, ms)
        for n in range(15):
            manuscript.content = f"draft {n}"
            db.add(ManuscriptVersion(manuscript_id=ms, author_id=None, kind="auto",
                                     content=manuscript.content))
            db.flush()
            manuscript_history.prune(db, ms)
        db.commit()
        kinds = [v.kind for v in db.query(ManuscriptVersion).filter_by(manuscript_id=ms)]
    assert kinds.count("auto") == 10 and kinds.count("named") >= 2


def test_review_comments(client: TestClient, admin_token: str):
    project = client.post("/api/projects", json={"name": "Paper"}, headers=auth(admin_token))
    pid = project.json()["id"]
    reviewer = create_member(client, admin_token, "rev@lab.org")
    client.put(f"/api/projects/{pid}/members", json={"email": "rev@lab.org", "role": "viewer"},
               headers=auth(admin_token))
    stranger = create_member(client, admin_token, "nope@lab.org")
    ms = _rich(client, admin_token, project_id=pid)

    threads = client.post(f"/api/manuscripts/{ms}/comments",
                          json={"body": "Cite the 2019 study here", "quote": "Prior work"},
                          headers=auth(reviewer))
    assert threads.status_code == 201, threads.text
    [thread] = threads.json()
    assert thread["quote"] == "Prior work" and thread["can_resolve"] is True
    assert client.get(f"/api/manuscripts/{ms}/comments",
                      headers=auth(stranger)).status_code == 404

    bell = client.get("/api/me/notifications", headers=auth(admin_token)).json()
    assert any(n["kind"] == "manuscript" for n in bell["items"])

    replied = client.post(f"/api/manuscripts/{ms}/comments",
                          json={"body": "Done", "parent_id": thread["id"]},
                          headers=auth(admin_token)).json()
    assert [r["body"] for r in replied[0]["replies"]] == ["Done"]
    resolved = client.patch(f"/api/manuscripts/{ms}/comments/{thread['id']}",
                            json={"resolved": True}, headers=auth(admin_token)).json()
    assert resolved[0]["resolved_at"] and resolved[0]["resolved_by_name"]
    # Only the commenter edits their words; a reply reopens a thread.
    reply_id = replied[0]["replies"][0]["id"]
    assert client.patch(f"/api/manuscripts/{ms}/comments/{reply_id}", json={"body": "x"},
                        headers=auth(reviewer)).status_code == 403
    reopened = client.post(f"/api/manuscripts/{ms}/comments",
                           json={"body": "One more thing", "parent_id": reply_id},
                           headers=auth(reviewer)).json()
    assert reopened[0]["resolved_at"] is None and len(reopened[0]["replies"]) == 2
    gone = client.delete(f"/api/manuscripts/{ms}/comments/{thread['id']}",
                         headers=auth(admin_token)).json()
    assert gone == []


def test_submissions_and_reviewer_points(client: TestClient, admin_token: str):
    ms = _rich(client, admin_token)
    client.patch(f"/api/manuscripts/{ms}", json={"content": "Version one."},
                 headers=auth(admin_token))
    subs = client.post(f"/api/manuscripts/{ms}/submissions",
                       json={"venue": "Nature Methods", "status": "submitted",
                             "submitted_on": "2026-10-01", "reference": "NMETH-123"},
                       headers=auth(admin_token))
    assert subs.status_code == 201, subs.text
    [sub] = subs.json()
    assert sub["status_label"] == "Submitted" and sub["submitted_on"] == "2026-10-01"
    assert sub["version_label"] == "Submitted to Nature Methods"
    sent_version = sub["version_id"]

    client.patch(f"/api/manuscripts/{ms}", json={"content": "Version two."},
                 headers=auth(admin_token))
    [sub] = client.patch(f"/api/manuscripts/{ms}/submissions/{sub['id']}",
                         json={"status": "revision", "status_on": "2026-11-15",
                               "status_note": "Major revisions"},
                         headers=auth(admin_token)).json()
    assert sub["decision_on"] == "2026-11-15"
    assert [e["status"] for e in sub["events"]] == ["submitted", "revision"]

    review = ("1. The sample is small.\n2. Please compare with BERT.\n"
              "   It is the obvious baseline.\n3. Typos in section 2.")
    points = client.post(f"/api/manuscripts/{ms}/submissions/{sub['id']}/points",
                         json={"comment": review, "reviewer": "Reviewer 2", "split": True},
                         headers=auth(admin_token)).json()
    assert [p["comment"] for p in points] == [
        "The sample is small.", "Please compare with BERT.\n   It is the obvious baseline.",
        "Typos in section 2.",
    ]
    point = client.patch(
        f"/api/manuscripts/{ms}/submissions/{sub['id']}/points/{points[1]['id']}",
        json={"response": "Added a BERT baseline (Table 3)."}, headers=auth(admin_token),
    ).json()
    assert point["status"] == "addressed"
    letter = client.get(f"/api/manuscripts/{ms}/submissions/{sub['id']}/response.md",
                        headers=auth(admin_token)).text
    assert "## Reviewer 2" in letter and "> Please compare with BERT." in letter
    assert "**Response.** Added a BERT baseline (Table 3)." in letter
    assert "_Response pending._" in letter

    # The sent version can't be deleted while the submission points at it.
    assert client.delete(f"/api/manuscripts/{ms}/versions/{sent_version}",
                         headers=auth(admin_token)).status_code == 409
    sent = client.get(f"/api/manuscripts/{ms}/versions/{sent_version}",
                      headers=auth(admin_token)).json()
    assert sent["content"] == "Version one." and sent["submitted_to"] == "Nature Methods"

    # Deleting the manuscript takes everything with it.
    assert client.delete(f"/api/manuscripts/{ms}",
                         headers=auth(admin_token)).status_code == 204
    with client.app.state.sessionmaker() as db:
        from researchshelf.models import ManuscriptVersion, ReviewerPoint

        assert db.query(ManuscriptVersion).count() == 0
        assert db.query(ReviewerPoint).count() == 0


def test_split_points_paragraphs():
    assert manuscript_history.split_points("First issue.\n\nSecond issue\ncontinued.") == [
        "First issue.", "Second issue\ncontinued.",
    ]
