from pathlib import Path

from fastapi.testclient import TestClient

from conftest import auth
from researchshelf import discovery
from test_api import create_member
from test_workflow import seed_library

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
    result = client.post(
        f"/api/projects/{project['id']}/refresh", headers=auth(admin_token)
    ).json()
    assert result == {"added": 1, "duplicates": 0}
    result = client.post(
        f"/api/projects/{project['id']}/refresh", headers=auth(admin_token)
    ).json()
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
