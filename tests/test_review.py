import csv
import io
from pathlib import Path

from conftest import auth, refresh_inbox
from fastapi.testclient import TestClient
from test_api import create_library, create_member

from researchshelf import discovery


def _setup(client, token, tmp_path, titles):
    folder = tmp_path / "lib"
    folder.mkdir()
    library_id = create_library(client, token, folder)
    project_id = client.post(
        "/api/projects", json={"name": "Review", "keywords": "sleep"}, headers=auth(token)
    ).json()["id"]
    ids = []
    for title in titles:
        pid = client.post(
            f"/api/libraries/{library_id}/papers", json={"title": title}, headers=auth(token)
        ).json()["id"]
        assert client.put(
            f"/api/projects/{project_id}/papers/{pid}", headers=auth(token)
        ).status_code == 204
        ids.append(pid)
    return library_id, project_id, ids


def _add_member(client, admin, project_id, email, role="editor"):
    token = create_member(client, admin, email)
    assert client.put(
        f"/api/projects/{project_id}/members", json={"email": email, "role": role},
        headers=auth(admin),
    ).status_code == 200
    return token


def _vote(client, token, project_id, paper_id, decision, stage="ta", reason=""):
    resp = client.put(
        f"/api/projects/{project_id}/screening/{paper_id}",
        json={"stage": stage, "decision": decision, "reason": reason}, headers=auth(token),
    )
    assert resp.status_code == 204, resp.text


def _records(client, token, project_id, stage="ta"):
    data = client.get(
        f"/api/projects/{project_id}/screening", params={"stage": stage}, headers=auth(token)
    ).json()
    return data, {r["paper_id"]: r for r in data["records"]}


def test_domain_presets_and_sources(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    domains = client.get("/api/project-domains", headers=auth(admin_token)).json()
    bio = next(d for d in domains if d["id"] == "biomedical")
    assert "pubmed" in bio["sources"] and bio["review_first"] is True
    assert any(c["name"] == "Risk of bias" and c["kind"] == "choice" for c in bio["columns"])

    _, project_id, _ = _setup(client, admin_token, tmp_path, [])
    overview = client.get(f"/api/projects/{project_id}/review", headers=auth(admin_token)).json()
    assert overview["domain"]["id"] == "general" and overview["protocol"]["exists"] is False

    called = []
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **k: called.append("arxiv") or [])
    hit = {
        "title": "Sleep and memory in adults", "authors": ["A Smith"], "year": 2025,
        "venue": "J Sleep Res", "doi": "10.1/sleep", "arxiv_id": None, "abstract": None,
        "url": "https://pubmed.ncbi.nlm.nih.gov/1/", "source": "pubmed", "reason": "",
    }
    monkeypatch.setattr(
        discovery, "fetch_pubmed", lambda *a, **k: called.append("pubmed") or [hit]
    )
    refresh_inbox(client, admin_token, {"id": project_id})
    assert called == ["arxiv"]

    assert client.put(
        f"/api/projects/{project_id}/domain", json={"domain": "nope"}, headers=auth(admin_token)
    ).status_code == 422
    resp = client.put(
        f"/api/projects/{project_id}/domain", json={"domain": "biomedical"},
        headers=auth(admin_token),
    )
    assert resp.json()["domain"]["id"] == "biomedical"
    called.clear()
    refresh_inbox(client, admin_token, {"id": project_id})
    assert called == ["pubmed"]
    inbox = client.get(
        f"/api/projects/{project_id}/suggestions", headers=auth(admin_token)
    ).json()
    assert [s["source"] for s in inbox] == ["pubmed"]


def test_parse_pubmed_summary():
    payload = {"result": {"uids": ["123", "456"], "123": {
        "title": "A trial of things.", "authors": [{"name": "Doe J"}, {"name": "Roe R"}],
        "pubdate": "2024 Mar 3", "fulljournalname": "The Lancet",
        "articleids": [{"idtype": "pubmed", "value": "123"}, {"idtype": "doi", "value": "10.9/x"}],
    }, "456": {"error": "missing"}}}
    [item] = discovery.parse_pubmed_summary(payload)
    assert item["title"] == "A trial of things" and item["year"] == 2024
    assert item["doi"] == "10.9/x" and item["venue"] == "The Lancet"
    assert item["url"] == "https://pubmed.ncbi.nlm.nih.gov/123/"


def test_single_screening_and_prisma(client: TestClient, admin_token: str, tmp_path: Path):
    _, project_id, (a, b, c, d) = _setup(
        client, admin_token, tmp_path, ["Alpha", "Beta", "Gamma", "Delta"]
    )
    resp = client.put(
        f"/api/projects/{project_id}/review",
        json={"question": "Does sleep help memory?", "population": "Adults",
              "exclusion_reasons": ["Wrong population", "Wrong population", " "],
              "duplicates_removed": 3},
        headers=auth(admin_token),
    )
    protocol = resp.json()["protocol"]
    assert protocol["exists"] and protocol["exclusion_reasons"] == ["Wrong population"]

    _vote(client, admin_token, project_id, a, "include")
    _vote(client, admin_token, project_id, b, "exclude", reason="Wrong population")
    _vote(client, admin_token, project_id, c, "maybe")
    _vote(client, admin_token, project_id, d, "include")
    _, by_id = _records(client, admin_token, project_id)
    assert by_id[a]["status"] == "include" and by_id[b]["final_reason"] == "Wrong population"
    assert by_id[c]["status"] == "maybe" and by_id[c]["final"] is None

    # Full text only takes what title/abstract screening included.
    resp = client.put(
        f"/api/projects/{project_id}/screening/{b}",
        json={"stage": "ft", "decision": "include"}, headers=auth(admin_token),
    )
    assert resp.status_code == 409
    _, ft = _records(client, admin_token, project_id, "ft")
    assert set(ft) == {a, d}
    _vote(client, admin_token, project_id, a, "include", "ft")
    _vote(client, admin_token, project_id, d, "exclude", "ft", reason="No usable data")

    prisma = client.get(f"/api/projects/{project_id}/prisma", headers=auth(admin_token)).json()
    assert prisma["identified"] == 7 and prisma["duplicates_removed"] == 3
    assert prisma["screened"] == 4 and prisma["screen_excluded"] == 1
    assert prisma["screen_pending"] == 1
    assert prisma["fulltext_assessed"] == 2 and prisma["fulltext_excluded"] == 1
    assert prisma["fulltext_exclusion_reasons"] == [{"reason": "No usable data", "count": 1}]
    assert prisma["included"] == 1

    # Withdrawing a vote reopens the paper.
    _vote(client, admin_token, project_id, a, None, "ft")
    _, ft = _records(client, admin_token, project_id, "ft")
    assert ft[a]["status"] == "unscreened"

    rows = list(csv.reader(io.StringIO(client.get(
        f"/api/projects/{project_id}/screening/export.csv", headers=auth(admin_token)
    ).text)))
    assert rows[0][0] == "paper_id" and len(rows) == 5


def test_dual_screening_blind_conflict_resolve(
    client: TestClient, admin_token: str, tmp_path: Path
):
    _, project_id, (a, b, c) = _setup(client, admin_token, tmp_path, ["One", "Two", "Three"])
    second = _add_member(client, admin_token, project_id, "rev2@lab.org")
    viewer = _add_member(client, admin_token, project_id, "view@lab.org", role="viewer")
    client.put(
        f"/api/projects/{project_id}/review", json={"dual_screening": True},
        headers=auth(admin_token),
    )

    _vote(client, admin_token, project_id, a, "include")
    # The second reviewer can't see the first's vote before casting theirs.
    _, seen = _records(client, second, project_id)
    assert seen[a]["status"] == "awaiting" and seen[a]["votes"] == []
    assert seen[a]["vote_count"] == 1
    _vote(client, second, project_id, a, "include")
    _, seen = _records(client, second, project_id)
    assert seen[a]["status"] == "include" and len(seen[a]["votes"]) == 2

    _vote(client, admin_token, project_id, b, "include")
    _vote(client, second, project_id, b, "exclude", reason="Off topic")
    _vote(client, admin_token, project_id, c, "exclude", reason="Off topic")
    _vote(client, second, project_id, c, "exclude", reason="Off topic")
    data, seen = _records(client, viewer, project_id)
    assert seen[b]["status"] == "conflict" and len(seen[b]["votes"]) == 2
    assert seen[c]["status"] == "exclude" and seen[c]["final_reason"] == "Off topic"
    assert data["agreement"]["pairs"] == 3
    assert data["agreement"]["percent_agreement"] == 66.7

    # Viewers can't screen or resolve.
    assert client.put(
        f"/api/projects/{project_id}/screening/{b}",
        json={"stage": "ta", "decision": "include"}, headers=auth(viewer),
    ).status_code == 403
    resp = client.put(
        f"/api/projects/{project_id}/screening/{b}/resolve",
        json={"stage": "ta", "decision": "include"}, headers=auth(admin_token),
    )
    assert resp.status_code == 204
    _, seen = _records(client, viewer, project_id)
    assert seen[b]["status"] == "include" and seen[b]["resolved"] is True
    prisma = client.get(f"/api/projects/{project_id}/prisma", headers=auth(viewer)).json()
    assert prisma["conflicts"] == {"ta": 0, "ft": 0}
    assert prisma["fulltext_assessed"] == 2

    # Strangers see nothing.
    stranger = create_member(client, admin_token, "stranger@lab.org")
    assert client.get(
        f"/api/projects/{project_id}/screening", headers=auth(stranger)
    ).status_code == 404


def test_matrix_columns_cells_and_lifecycle(
    client: TestClient, admin_token: str, tmp_path: Path
):
    library_id, project_id, (a, b) = _setup(client, admin_token, tmp_path, ["Paper A", "Paper B"])
    client.put(
        f"/api/projects/{project_id}/domain", json={"domain": "cs"}, headers=auth(admin_token)
    )
    matrix = client.post(
        f"/api/projects/{project_id}/matrix/columns/suggested", headers=auth(admin_token)
    ).json()
    names = [c["name"] for c in matrix["columns"]]
    assert names[:2] == ["Task", "Method"] and "Code available" in names
    again = client.post(
        f"/api/projects/{project_id}/matrix/columns/suggested", headers=auth(admin_token)
    ).json()
    assert len(again["columns"]) == len(names)

    col = client.post(
        f"/api/projects/{project_id}/matrix/columns",
        json={"name": "Notes", "kind": "text"}, headers=auth(admin_token),
    ).json()
    task = matrix["columns"][0]
    for paper_id, column_id, value in ((a, task["id"], "Parsing"), (b, col["id"], "Strong")):
        assert client.put(
            f"/api/projects/{project_id}/matrix/cells",
            json={"paper_id": paper_id, "column_id": column_id, "value": value},
            headers=auth(admin_token),
        ).status_code == 204
    moved = client.patch(
        f"/api/projects/{project_id}/matrix/columns/{col['id']}", json={"position": 0},
        headers=auth(admin_token),
    ).json()
    assert moved["position"] == 0

    matrix = client.get(f"/api/projects/{project_id}/matrix", headers=auth(admin_token)).json()
    assert matrix["columns"][0]["name"] == "Notes"
    rows = {r["paper_id"]: r for r in matrix["rows"]}
    assert rows[a]["cells"] == {str(task["id"]): "Parsing"}
    assert rows[a]["included"] is None

    text = client.get(f"/api/projects/{project_id}/matrix.csv", headers=auth(admin_token)).text
    header = next(csv.reader(io.StringIO(text)))
    assert header[:4] == ["Title", "Authors", "Year", "Notes"]

    # Included-only after a review is set up.
    client.put(f"/api/projects/{project_id}/review", json={}, headers=auth(admin_token))
    _vote(client, admin_token, project_id, a, "include")
    _vote(client, admin_token, project_id, a, "include", "ft")
    only = client.get(
        f"/api/projects/{project_id}/matrix", params={"included_only": True},
        headers=auth(admin_token),
    ).json()
    assert [r["paper_id"] for r in only["rows"]] == [a]

    # Merging b into a keeps a's own cell and takes b's other cell.
    resp = client.post(
        f"/api/libraries/{library_id}/duplicates/merge",
        json={"keep_id": a, "merge_ids": [b]}, headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    matrix = client.get(f"/api/projects/{project_id}/matrix", headers=auth(admin_token)).json()
    assert matrix["rows"][0]["cells"] == {str(task["id"]): "Parsing", str(col["id"]): "Strong"}

    assert client.delete(
        f"/api/projects/{project_id}/matrix/columns/{col['id']}", headers=auth(admin_token)
    ).status_code == 204
    assert client.delete(
        f"/api/projects/{project_id}", headers=auth(admin_token)
    ).status_code == 204


def test_deleting_a_paper_removes_its_screening_and_matrix_rows(
    client: TestClient, admin_token: str, tmp_path: Path
):
    from researchshelf.models import MatrixCell, ScreeningDecision, ScreeningResolution

    _, project_id, (gone, kept) = _setup(client, admin_token, tmp_path, ["Gone", "Kept"])
    _vote(client, admin_token, project_id, gone, "include")
    _vote(client, admin_token, project_id, kept, "include")
    assert client.put(
        f"/api/projects/{project_id}/screening/{gone}/resolve",
        json={"stage": "ta", "decision": "exclude"}, headers=auth(admin_token),
    ).status_code in (200, 204)
    col = client.post(
        f"/api/projects/{project_id}/matrix/columns", json={"name": "N", "kind": "text"},
        headers=auth(admin_token),
    ).json()
    client.put(
        f"/api/projects/{project_id}/matrix/cells",
        json={"paper_id": gone, "column_id": col["id"], "value": "x"}, headers=auth(admin_token),
    )
    assert client.delete(f"/api/papers/{gone}", headers=auth(admin_token)).status_code == 204
    with client.app.state.sessionmaker() as db:
        for model in (ScreeningDecision, ScreeningResolution, MatrixCell):
            assert db.query(model).filter(model.paper_id == gone).count() == 0, model.__name__
        assert db.query(ScreeningDecision).filter(ScreeningDecision.paper_id == kept).count() == 1
    data, _ = _records(client, admin_token, project_id)
    assert [r["paper_id"] for r in data["records"]] == [kept]
