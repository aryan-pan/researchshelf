from pathlib import Path

from conftest import auth, refresh_inbox, wait_job
from fastapi.testclient import TestClient
from test_api import create_member
from test_workflow import seed_library

from researchshelf import discovery

ATOM_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2401.12345v2</id>
    <title>Efficient   Sparse
      Attention</title>
    <summary>We propose a thing.</summary>
    <published>2024-01-20T00:00:00Z</published>
    <author><name>Ada Lovelace</name></author>
    <author><name>Alan Turing</name></author>
    <arxiv:doi>10.1234/abc</arxiv:doi>
  </entry>
</feed>
"""


def make_project(client: TestClient, token: str, **overrides) -> dict:
    body = {"name": "Sparse Attention Survey", "keywords": "sparse attention", **overrides}
    resp = client.post("/api/projects", json=body, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_parse_arxiv_atom():
    items = discovery.parse_arxiv_atom(ATOM_SAMPLE)
    assert len(items) == 1
    item = items[0]
    assert item["title"] == "Efficient Sparse Attention"
    assert item["authors"] == ["Ada Lovelace", "Alan Turing"]
    assert item["arxiv_id"] == "2401.12345"
    assert item["doi"] == "10.1234/abc"
    assert item["year"] == 2024
    assert item["source"] == "arxiv"


def test_projects_are_private(client: TestClient, admin_token: str):
    project = make_project(client, admin_token)
    other_token = create_member(client, admin_token, "other@lab.edu")
    assert client.get("/api/projects", headers=auth(other_token)).json() == []
    resp = client.get(f"/api/projects/{project['id']}", headers=auth(other_token))
    assert resp.status_code == 404


def test_project_sharing_roles(client: TestClient, admin_token: str):
    project = make_project(client, admin_token)
    editor = create_member(client, admin_token, "editor@lab.edu")
    viewer = create_member(client, admin_token, "viewer@lab.edu")
    stranger = create_member(client, admin_token, "stranger@lab.edu")

    pid = project["id"]
    assert client.put(
        f"/api/projects/{pid}/members",
        json={"email": "editor@lab.edu", "role": "editor"}, headers=auth(admin_token),
    ).status_code == 200
    client.put(
        f"/api/projects/{pid}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"}, headers=auth(admin_token),
    )

    # Collaborators see the project; a stranger does not.
    assert any(p["id"] == pid for p in client.get("/api/projects", headers=auth(editor)).json())
    assert client.get("/api/projects", headers=auth(stranger)).json() == []
    assert client.get(f"/api/projects/{pid}", headers=auth(stranger)).status_code == 404

    # Editors write the brief/keywords; viewers are read-only; strangers 404.
    assert client.patch(
        f"/api/projects/{pid}", json={"keywords": "x"}, headers=auth(editor)
    ).status_code == 200
    assert client.patch(
        f"/api/projects/{pid}", json={"keywords": "y"}, headers=auth(viewer)
    ).status_code == 403
    assert client.patch(
        f"/api/projects/{pid}", json={"keywords": "z"}, headers=auth(stranger)
    ).status_code == 404

    # Managing members and deleting are owner-only.
    assert client.put(
        f"/api/projects/{pid}/members",
        json={"email": "x@lab.edu", "role": "viewer"}, headers=auth(editor),
    ).status_code == 403
    assert client.delete(f"/api/projects/{pid}", headers=auth(editor)).status_code == 403

    got = client.get(f"/api/projects/{pid}", headers=auth(editor)).json()
    assert got["my_role"] == "editor"
    assert got["shared"] is True

    members = client.get(f"/api/projects/{pid}/members", headers=auth(editor)).json()
    roles = {m["user"]["email"]: m["role"] for m in members}
    assert roles["editor@lab.edu"] == "editor"
    assert any(m["role"] == "owner" for m in members)

    viewer_id = next(m["user"]["id"] for m in members if m["user"]["email"] == "viewer@lab.edu")
    client.delete(f"/api/projects/{pid}/members/{viewer_id}", headers=auth(admin_token))
    assert client.get(f"/api/projects/{pid}", headers=auth(viewer)).status_code == 404


def test_shared_project_manuscript_access(client: TestClient, admin_token: str):
    project = make_project(client, admin_token)
    coauthor = create_member(client, admin_token, "coauthor@lab.edu")
    stranger = create_member(client, admin_token, "nope@lab.edu")
    client.put(
        f"/api/projects/{project['id']}/members",
        json={"email": "coauthor@lab.edu", "role": "editor"}, headers=auth(admin_token),
    )
    ms = client.post(
        "/api/manuscripts",
        json={"name": "Joint paper", "project_id": project["id"]}, headers=auth(admin_token),
    ).json()

    # A co-author reads, edits, and sees it listed; a stranger cannot reach it.
    assert client.get(f"/api/manuscripts/{ms['id']}", headers=auth(coauthor)).status_code == 200
    assert client.patch(
        f"/api/manuscripts/{ms['id']}",
        json={"content": "\\documentclass{article}"}, headers=auth(coauthor),
    ).status_code == 200
    assert any(m["id"] == ms["id"] for m in client.get("/api/manuscripts", headers=auth(coauthor)).json())
    assert client.get(f"/api/manuscripts/{ms['id']}", headers=auth(stranger)).status_code == 404
    # Deleting a project manuscript is owner-only.
    assert client.delete(f"/api/manuscripts/{ms['id']}", headers=auth(coauthor)).status_code == 403


def test_project_papers_roundtrip(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta"])
    project = make_project(client, admin_token)

    resp = client.put(
        f"/api/projects/{project['id']}/papers/{papers[0]['id']}", headers=auth(admin_token)
    )
    assert resp.status_code == 204
    listed = client.get(
        f"/api/projects/{project['id']}/papers", headers=auth(admin_token)
    ).json()
    assert [p["title"] for p in listed] == [papers[0]["title"]]

    client.delete(
        f"/api/projects/{project['id']}/papers/{papers[0]['id']}", headers=auth(admin_token)
    )
    assert (
        client.get(f"/api/projects/{project['id']}/papers", headers=auth(admin_token)).json()
        == []
    )


def test_suggestion_inbox_flow(client: TestClient, admin_token: str, library_dir: Path):
    papers = seed_library(client, admin_token, library_dir, ["Known Paper"])
    client.patch(
        f"/api/papers/{papers[0]['id']}",
        json={"doi": "10.5555/known"},
        headers=auth(admin_token),
    )
    project = make_project(client, admin_token)

    batch = [
        {
            "title": "Known Paper",
            "doi": "10.5555/known",
            "source": "llm",
            "reason": "Directly matches the project brief.",
        },
        {"title": "Brand New Paper", "arxiv_id": "2406.00001", "source": "llm"},
    ]
    result = client.post(
        f"/api/projects/{project['id']}/suggestions", json=batch, headers=auth(admin_token)
    ).json()
    assert result == {"added": 2, "duplicates": 0}

    # Idempotent by DOI/arXiv id.
    result = client.post(
        f"/api/projects/{project['id']}/suggestions", json=batch, headers=auth(admin_token)
    ).json()
    assert result == {"added": 0, "duplicates": 2}

    pending = client.get(
        f"/api/projects/{project['id']}/suggestions", headers=auth(admin_token)
    ).json()
    assert len(pending) == 2

    # Accepting a suggestion that matches a library paper files it into the project.
    known = next(s for s in pending if s["doi"] == "10.5555/known")
    accepted = client.post(
        f"/api/projects/{project['id']}/suggestions/{known['id']}/status",
        json={"status": "accepted"},
        headers=auth(admin_token),
    ).json()
    assert accepted["paper_id"] == papers[0]["id"]
    project_papers = client.get(
        f"/api/projects/{project['id']}/papers", headers=auth(admin_token)
    ).json()
    assert [p["id"] for p in project_papers] == [papers[0]["id"]]

    other = next(s for s in pending if s["arxiv_id"] == "2406.00001")
    client.post(
        f"/api/projects/{project['id']}/suggestions/{other['id']}/status",
        json={"status": "dismissed"},
        headers=auth(admin_token),
    )
    assert (
        client.get(
            f"/api/projects/{project['id']}/suggestions", headers=auth(admin_token)
        ).json()
        == []
    )
    assert client.get(f"/api/projects/{project['id']}", headers=auth(admin_token)).json()[
        "pending_count"
    ] == 0


def test_refresh_uses_discovery_and_dedups(
    client: TestClient, admin_token: str, monkeypatch
):
    project = make_project(client, admin_token)
    monkeypatch.setattr(
        discovery,
        "fetch_arxiv",
        lambda keywords, **kw: [
            {
                "title": "Fresh arXiv Paper",
                "authors": ["A"],
                "year": 2026,
                "venue": "arXiv",
                "doi": None,
                "arxiv_id": "2507.11111",
                "abstract": "New.",
                "url": "http://arxiv.org/abs/2507.11111v1",
                "source": "arxiv",
                "reason": "",
            }
        ],
    )
    result = refresh_inbox(client, admin_token, project)
    assert result == {"added": 1, "duplicates": 0}
    result = refresh_inbox(client, admin_token, project)
    assert result == {"added": 0, "duplicates": 1}
    assert (
        client.get(f"/api/projects/{project['id']}", headers=auth(admin_token)).json()[
            "last_refreshed_at"
        ]
        is not None
    )


def test_brief_renders_project_for_agents(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Neural ODEs"])
    client.put(
        f"/api/papers/{papers[0]['id']}/note",
        json={"content_md": "Continuous-depth models."},
        headers=auth(admin_token),
    )
    project = make_project(client, admin_token, description_md="Survey efficient attention.")
    client.put(
        f"/api/projects/{project['id']}/papers/{papers[0]['id']}", headers=auth(admin_token)
    )

    brief = client.get(
        f"/api/projects/{project['id']}/brief", headers=auth(admin_token)
    ).text
    assert "# Project: Sparse Attention Survey" in brief
    assert "Survey efficient attention." in brief
    assert "### Neural ODEs" in brief
    assert "Continuous-depth models." in brief
    assert f"/api/projects/{project['id']}/suggestions" in brief


def test_project_collaborator_cannot_reach_papers_from_libraries_they_cannot_read(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    from researchshelf import citations

    owner = create_member(client, admin_token, "pi@lab.edu")
    collaborator = create_member(client, admin_token, "visitor@lab.edu")
    (tmp_path / "private").mkdir()
    (tmp_path / "shared").mkdir()
    private = seed_library(client, owner, tmp_path / "private", ["Unpublished Results"])[0]
    shared = seed_library(client, owner, tmp_path / "shared", ["Public Background"])[0]
    assert client.post(
        f"/api/libraries/{shared['library_id']}/members",
        json={"email": "visitor@lab.edu", "role": "viewer"}, headers=auth(owner),
    ).status_code == 204
    for paper in (private, shared):
        client.patch(
            f"/api/papers/{paper['id']}", json={"doi": f"10.1/{paper['id']}"},
            headers=auth(owner),
        )
    client.put(
        f"/api/papers/{private['id']}/tags", json={"tags": ["embargoed"]}, headers=auth(owner)
    )

    project = make_project(client, owner)
    pid = project["id"]
    client.put(
        f"/api/projects/{pid}/members",
        json={"email": "visitor@lab.edu", "role": "editor"}, headers=auth(owner),
    )
    for paper in (private, shared):
        assert client.put(
            f"/api/projects/{pid}/papers/{paper['id']}", headers=auth(owner)
        ).status_code == 204

    # The project still shows the paper, without where it lives.
    listed = {
        p["title"]: p
        for p in client.get(f"/api/projects/{pid}/papers", headers=auth(collaborator)).json()
    }
    hidden, visible = listed["Unpublished Results"], listed["Public Background"]
    assert hidden["openable"] is False
    assert hidden["library_id"] is None
    assert hidden["file_path"] == ""
    assert hidden["file_size"] == 0
    assert hidden["tags"] == []
    assert visible["openable"] is True
    assert visible["library_id"] == shared["library_id"]
    assert visible["file_path"] == shared["file_path"] != ""

    # The owner sees everything as before.
    for paper in client.get(f"/api/projects/{pid}/papers", headers=auth(owner)).json():
        assert paper["openable"] is True and paper["library_id"] is not None
        assert paper["file_path"]

    # No paper endpoint opens it for the collaborator, project or not.
    for path in ("", "/file", "/export.pdf", "/attachments", "/references", "/annotations"):
        resp = client.get(f"/api/papers/{private['id']}{path}", headers=auth(collaborator))
        assert resp.status_code == 404, (path, resp.status_code)
    assert client.get(
        f"/api/papers/{shared['id']}/file", headers=auth(collaborator)
    ).status_code == 200

    # Refreshing the project's citations only touches papers the caller can
    # read (GROBID would otherwise parse the private PDF on their behalf).
    fetched: list[str] = []

    def fake_s2(doi, arxiv_id, **_):
        fetched.append(doi)
        return []

    monkeypatch.setattr(citations, "fetch_references_s2", fake_s2)
    started = client.post(
        f"/api/projects/{pid}/citations/refresh", headers=auth(collaborator)
    )
    assert started.status_code == 202, started.text
    wait_job(client, collaborator, started.json())
    assert fetched == [f"10.1/{shared['id']}"]


def _arxiv_result(arxiv_id: str) -> dict:
    return {
        "title": f"Paper {arxiv_id}", "authors": [], "year": 2026, "venue": "arXiv",
        "doi": None, "arxiv_id": arxiv_id, "abstract": None, "url": None,
        "source": "arxiv", "reason": "",
    }


def test_scheduled_discovery_refreshes_stale_projects_only(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf import inbox

    calls: list[list[str]] = []

    def fake_arxiv(keywords, **kw):
        calls.append(keywords)
        return [_arxiv_result("2601.00001")]

    monkeypatch.setattr(discovery, "fetch_arxiv", fake_arxiv)
    stale = make_project(client, admin_token, name="Stale", keywords="graphs")
    make_project(client, admin_token, name="No sources", keywords="")
    fresh = make_project(client, admin_token, name="Fresh", keywords="fresh")
    refresh_inbox(client, admin_token, fresh)
    calls.clear()

    sessionmaker = client.app.state.sessionmaker
    assert inbox.run_due_refreshes(sessionmaker) == 1
    assert calls == [["graphs"]]
    pending = client.get(
        f"/api/projects/{stale['id']}/suggestions", headers=auth(admin_token)
    ).json()
    assert [s["arxiv_id"] for s in pending] == ["2601.00001"]

    # Just refreshed: nothing is due on the next tick.
    assert inbox.run_due_refreshes(sessionmaker) == 0


def test_scheduled_discovery_respects_switches(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf import inbox

    calls: list = []
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: calls.append(a) or [])
    make_project(client, admin_token)
    sessionmaker = client.app.state.sessionmaker

    client.put(
        "/api/server-settings", json={"discovery_scheduled": "0"}, headers=auth(admin_token)
    )
    assert inbox.run_due_refreshes(sessionmaker) == 0
    client.put(
        "/api/server-settings",
        json={"discovery_scheduled": "1", "discovery_enabled": "0"},
        headers=auth(admin_token),
    )
    assert inbox.run_due_refreshes(sessionmaker) == 0
    assert calls == []


def test_refresh_is_a_job_for_editors_only(client: TestClient, admin_token: str):
    project = make_project(client, admin_token)
    client.post(
        "/api/users",
        json={"email": "v@example.com", "password": "password123", "name": "V"},
        headers=auth(admin_token),
    )
    viewer = client.post(
        "/api/auth/login", json={"email": "v@example.com", "password": "password123"}
    ).json()["token"]
    resp = client.post(f"/api/projects/{project['id']}/refresh", headers=auth(viewer))
    assert resp.status_code == 404
    job = client.post(f"/api/projects/{project['id']}/refresh", headers=auth(admin_token))
    assert job.status_code == 202
    assert job.json()["kind"] == "discovery-refresh"


def _suggest(client, token, project_id, item):
    client.post(f"/api/projects/{project_id}/suggestions", json=[item], headers=auth(token))
    pending = client.get(f"/api/projects/{project_id}/suggestions", headers=auth(token)).json()
    return next(s for s in pending if s["title"] == item["title"])


def test_accepting_a_new_paper_adds_it_to_the_chosen_library(
    client: TestClient, admin_token: str, monkeypatch
):
    """Accepting a paper that isn't on any shelf used to only mark it accepted,
    so it vanished from the inbox without landing anywhere."""
    from researchshelf import resolver

    library = client.post(
        "/api/libraries", json={"name": "Inbox catches"}, headers=auth(admin_token)
    ).json()
    project = client.post("/api/projects", json={"name": "Sparse"}, headers=auth(admin_token)).json()
    s = _suggest(client, admin_token, project["id"], {
        "title": "Sparse Attention at Scale", "arxiv_id": "2406.00002",
        "authors": ["Ada Lovelace"], "year": 2024, "abstract": "We scale it.", "source": "arxiv",
    })
    monkeypatch.setattr(resolver, "_download_pdf", lambda *a, **k: b"%PDF-1.4\n%%EOF\n")

    resp = client.post(
        f"/api/projects/{project['id']}/suggestions/{s['id']}/status",
        json={"status": "accepted", "library_id": library["id"]},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    decision = resp.json()
    assert decision["outcome"] == "added"
    assert decision["library_name"] == "Inbox catches"
    paper = client.get(f"/api/papers/{decision['paper_id']}", headers=auth(admin_token)).json()
    assert paper["library_id"] == library["id"]
    assert paper["title"] == "Sparse Attention at Scale"
    assert paper["abstract"] == "We scale it."
    in_project = client.get(f"/api/projects/{project['id']}/papers", headers=auth(admin_token))
    assert [p["id"] for p in in_project.json()] == [decision["paper_id"]]

    report = wait_job(client, admin_token, decision["pdf_job"])
    assert report["attached"] is True
    paper = client.get(f"/api/papers/{decision['paper_id']}", headers=auth(admin_token)).json()
    assert paper["file_path"].endswith(".pdf")


def test_accepting_without_an_open_access_pdf_keeps_the_entry(
    client: TestClient, admin_token: str
):
    library = client.post("/api/libraries", json={"name": "L"}, headers=auth(admin_token)).json()
    project = client.post("/api/projects", json={"name": "P"}, headers=auth(admin_token)).json()
    s = _suggest(client, admin_token, project["id"], {
        "title": "Paywalled Result", "doi": "10.5555/paywalled", "source": "openalex",
    })
    decision = client.post(
        f"/api/projects/{project['id']}/suggestions/{s['id']}/status",
        json={"status": "accepted", "library_id": library["id"]},
        headers=auth(admin_token),
    ).json()
    assert decision["outcome"] == "added"
    assert wait_job(client, admin_token, decision["pdf_job"]) == {
        "attached": False, "reason": "none_found",
    }
    assert client.get(
        f"/api/papers/{decision['paper_id']}", headers=auth(admin_token)
    ).status_code == 200


def test_accepting_into_a_library_you_cannot_edit_is_refused(
    client: TestClient, admin_token: str
):
    member = create_member(client, admin_token, "inbox@lab.edu")
    theirs = client.post("/api/libraries", json={"name": "Admin only"}, headers=auth(admin_token))
    project = client.post("/api/projects", json={"name": "Mine"}, headers=auth(member)).json()
    s = _suggest(client, member, project["id"], {"title": "Some Paper", "source": "rss"})
    resp = client.post(
        f"/api/projects/{project['id']}/suggestions/{s['id']}/status",
        json={"status": "accepted", "library_id": theirs.json()["id"]},
        headers=auth(member),
    )
    assert resp.status_code == 404
    still = client.get(f"/api/projects/{project['id']}/suggestions", headers=auth(member)).json()
    assert any(x["id"] == s["id"] for x in still), "a refused accept must not consume the suggestion"


def test_bulk_accept_and_dismiss(client: TestClient, admin_token: str, monkeypatch):
    from researchshelf import resolver

    library = client.post("/api/libraries", json={"name": "Catch"}, headers=auth(admin_token)).json()
    project = client.post("/api/projects", json={"name": "Bulk"}, headers=auth(admin_token)).json()
    items = [
        {"title": "First Bulk Paper", "arxiv_id": "2406.10001", "source": "arxiv"},
        {"title": "Second Bulk Paper", "doi": "10.5555/bulk-2", "source": "openalex"},
        {"title": "Third Bulk Paper", "source": "rss"},
        {"title": "Fourth Bulk Paper", "source": "rss"},
    ]
    client.post(f"/api/projects/{project['id']}/suggestions", json=items, headers=auth(admin_token))
    pending = client.get(
        f"/api/projects/{project['id']}/suggestions", headers=auth(admin_token)
    ).json()
    by_title = {s["title"]: s["id"] for s in pending}
    monkeypatch.setattr(resolver, "_download_pdf", lambda *a, **k: b"%PDF-1.4\n%%EOF\n")

    resp = client.post(
        f"/api/projects/{project['id']}/suggestions/bulk",
        json={
            "suggestion_ids": [by_title[t] for t in ("First Bulk Paper", "Second Bulk Paper",
                                                     "Third Bulk Paper")],
            "status": "accepted",
            "library_id": library["id"],
        },
        headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert (result["count"], result["added"], result["library_name"]) == (3, 3, "Catch")
    report = wait_job(client, admin_token, result["pdf_job"])
    # The arXiv paper gets a PDF; the DOI paper finds none (Unpaywall is stubbed out).
    assert report["attached_count"] == 1
    in_project = client.get(f"/api/projects/{project['id']}/papers", headers=auth(admin_token))
    assert len(in_project.json()) == 3

    resp = client.post(
        f"/api/projects/{project['id']}/suggestions/bulk",
        json={"suggestion_ids": [by_title["Fourth Bulk Paper"]], "status": "dismissed"},
        headers=auth(admin_token),
    )
    assert resp.json()["count"] == 1
    assert client.get(
        f"/api/projects/{project['id']}/suggestions", headers=auth(admin_token)
    ).json() == []


def test_bulk_decisions_reject_foreign_suggestions(client: TestClient, admin_token: str):
    mine = client.post("/api/projects", json={"name": "Mine"}, headers=auth(admin_token)).json()
    other = client.post("/api/projects", json={"name": "Other"}, headers=auth(admin_token)).json()
    s = _suggest(client, admin_token, other["id"], {"title": "Elsewhere", "source": "rss"})
    resp = client.post(
        f"/api/projects/{mine['id']}/suggestions/bulk",
        json={"suggestion_ids": [s["id"]], "status": "dismissed"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 404
    still = client.get(f"/api/projects/{other['id']}/suggestions", headers=auth(admin_token))
    assert [x["id"] for x in still.json()] == [s["id"]]
