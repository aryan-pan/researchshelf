from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_member
from test_projects import make_project
from test_workflow import seed_library


def seed(
    client: TestClient, token: str, folder: Path, titles: list[str], years: dict | None = None
) -> tuple[dict, dict]:
    """A project holding one library paper per title, each with a DOI
    derived from its title so references can point at it."""
    years = years or {}
    papers = {p["title"]: p for p in seed_library(client, token, folder, titles)}
    project = make_project(client, token)
    for title, paper in papers.items():
        client.patch(
            f"/api/papers/{paper['id']}",
            json={"doi": doi(title), "year": years.get(title)},
            headers=auth(token),
        )
        assert client.put(
            f"/api/projects/{project['id']}/papers/{paper['id']}", headers=auth(token)
        ).status_code == 204
    return project, papers


def doi(title: str) -> str:
    return f"10.1234/{title.lower()}"


def cite(client: TestClient, token: str, papers: dict, citer: str, cited: list[str]) -> None:
    resp = client.put(
        f"/api/papers/{papers[citer]['id']}/references",
        json=[{"doi": doi(t), "title": t} for t in cited],
        headers=auth(token),
    )
    assert resp.status_code == 200, resp.text


def order(client: TestClient, token: str, project: dict) -> dict:
    resp = client.get(f"/api/projects/{project['id']}/reading-order", headers=auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def titles(items: list[dict]) -> list[str]:
    return [item["title"] for item in items]


def test_most_cited_paper_comes_first(client: TestClient, admin_token: str, library_dir: Path):
    project, papers = seed(
        client, admin_token, library_dir, ["Found", "Mid", "Bravo", "Charlie", "Delta"]
    )
    cite(client, admin_token, papers, "Bravo", ["Found", "Mid"])
    cite(client, admin_token, papers, "Charlie", ["Found"])
    cite(client, admin_token, papers, "Delta", ["Found"])

    result = order(client, admin_token, project)
    assert result["basis"] == "citations"
    assert result["link_count"] == 4
    queue = result["queue"]
    assert titles(queue)[:2] == ["Found", "Mid"]
    assert queue[0]["cited_by"] == 3
    assert queue[0]["reason"] == "Cited by 3 of this project's papers"
    assert queue[1]["reason"] == "Cited by “Bravo” in this project"
    bravo = next(item for item in queue if item["title"] == "Bravo")
    assert bravo["builds_on"] == sorted([papers["Found"]["id"], papers["Mid"]["id"]])
    assert bravo["reason"] == "Builds on 2 papers above"
    assert result["continue_reading"] == [] and result["read"] == []


def test_prerequisites_come_before_the_papers_citing_them(
    client: TestClient, admin_token: str, library_dir: Path
):
    """Core is the most cited, and it builds on Base: Base is pulled up
    ahead of Other even though Other is cited more often than Base."""
    project, papers = seed(
        client, admin_token, library_dir,
        ["Base", "Core", "Other", "Xray", "Yankee", "Zulu"],
    )
    cite(client, admin_token, papers, "Core", ["Base"])
    cite(client, admin_token, papers, "Xray", ["Core", "Other"])
    cite(client, admin_token, papers, "Yankee", ["Core", "Other"])
    cite(client, admin_token, papers, "Zulu", ["Core"])

    queue = order(client, admin_token, project)["queue"]
    names = titles(queue)
    assert names[:3] == ["Base", "Core", "Other"]
    assert queue[0]["reason"].startswith("Groundwork for “Core”, which 3 of this")
    assert "builds on “Base” above" in queue[1]["reason"]
    # Every paper sits after everything it cites.
    position = {item["id"]: i for i, item in enumerate(queue)}
    for item in queue:
        assert all(position[prereq] < position[item["id"]] for prereq in item["builds_on"])
    assert set(names[3:]) == {"Xray", "Yankee", "Zulu"}


def test_citation_loop_is_read_together(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, papers = seed(client, admin_token, library_dir, ["Papa", "Quebec", "Romeo"])
    cite(client, admin_token, papers, "Papa", ["Quebec"])
    cite(client, admin_token, papers, "Quebec", ["Papa"])
    cite(client, admin_token, papers, "Romeo", ["Papa"])

    queue = order(client, admin_token, project)["queue"]
    assert titles(queue) == ["Papa", "Quebec", "Romeo"]
    assert "cites and is cited by “Quebec”: read them together" in queue[0]["reason"]
    assert "read them together" in queue[1]["reason"]


def test_read_and_in_progress_papers_leave_the_queue(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, papers = seed(
        client, admin_token, library_dir, ["Found", "Mid", "Bravo", "Charlie"]
    )
    cite(client, admin_token, papers, "Bravo", ["Found", "Mid"])
    cite(client, admin_token, papers, "Charlie", ["Found"])
    for title, state in (("Found", {"status": "read"}), ("Mid", {"status": "reading", "page": 4})):
        assert client.put(
            f"/api/papers/{papers[title]['id']}/reading-state",
            json=state, headers=auth(admin_token),
        ).status_code == 200

    result = order(client, admin_token, project)
    assert titles(result["read"]) == ["Found"]
    assert result["read"][0]["reason"] == "Cited by 2 of this project's papers"
    assert titles(result["continue_reading"]) == ["Mid"]
    assert result["continue_reading"][0]["reason"] == "In progress — you're on page 4"
    assert result["continue_reading"][0]["reading_page"] == 4
    assert sorted(titles(result["queue"])) == ["Bravo", "Charlie"]
    assert all(item["reading_status"] == "unread" for item in result["queue"])

    # Reading state is the caller's own: another member still sees all four queued.
    member = create_member(client, admin_token, "colleague@lab.edu")
    client.put(
        f"/api/projects/{project['id']}/members",
        json={"email": "colleague@lab.edu", "role": "viewer"}, headers=auth(admin_token),
    )
    theirs = order(client, member, project)
    assert len(theirs["queue"]) == 4 and theirs["read"] == []


def test_without_references_falls_back_to_oldest_first(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, _ = seed(
        client, admin_token, library_dir, ["Newer", "Older", "Undated"],
        years={"Newer": 2021, "Older": 2015},
    )
    result = order(client, admin_token, project)
    assert result["basis"] == "year"
    assert result["papers_with_references"] == 0
    assert result["suggest_fetch"] is True
    assert "Fetching citations" in result["note"]
    assert titles(result["queue"]) == ["Older", "Newer", "Undated"]
    assert result["queue"][0]["reason"] == (
        "Published 2015: oldest first until citations are fetched"
    )
    assert result["queue"][2]["reason"] == "No year on record, so it follows the dated papers"


def test_partial_references_still_suggest_fetching(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, papers = seed(client, admin_token, library_dir, ["Found", "Bravo", "Charlie"])
    cite(client, admin_token, papers, "Bravo", ["Found"])
    result = order(client, admin_token, project)
    assert result["basis"] == "citations"
    assert result["papers_with_references"] == 1
    assert result["suggest_fetch"] is True
    assert result["note"].startswith("2 of 3 papers have no reference list yet")


def test_empty_project(client: TestClient, admin_token: str):
    project = make_project(client, admin_token)
    result = order(client, admin_token, project)
    assert result["queue"] == [] and result["note"] is None
    assert result["suggest_fetch"] is False


def test_access_non_members_404_and_unreadable_papers_redacted(
    client: TestClient, admin_token: str, tmp_path: Path
):
    owner = create_member(client, admin_token, "pi@lab.edu")
    collaborator = create_member(client, admin_token, "visitor@lab.edu")
    outsider = create_member(client, admin_token, "outsider@lab.edu")
    (tmp_path / "private").mkdir()
    (tmp_path / "shared").mkdir()
    private = seed_library(client, owner, tmp_path / "private", ["Unpublished Results"])[0]
    shared = seed_library(client, owner, tmp_path / "shared", ["Public Background"])[0]
    client.post(
        f"/api/libraries/{shared['library_id']}/members",
        json={"email": "visitor@lab.edu", "role": "viewer"}, headers=auth(owner),
    )
    project = make_project(client, owner)
    for paper in (private, shared):
        client.patch(
            f"/api/papers/{paper['id']}", json={"doi": doi(paper["title"])}, headers=auth(owner)
        )
        client.put(f"/api/projects/{project['id']}/papers/{paper['id']}", headers=auth(owner))
    client.put(
        f"/api/papers/{shared['id']}/references",
        json=[{"doi": doi("Unpublished Results")}], headers=auth(owner),
    )
    client.put(
        f"/api/projects/{project['id']}/members",
        json={"email": "visitor@lab.edu", "role": "viewer"}, headers=auth(owner),
    )

    assert client.get(
        f"/api/projects/{project['id']}/reading-order", headers=auth(outsider)
    ).status_code == 404
    assert client.get(
        "/api/projects/99999/reading-order", headers=auth(owner)
    ).status_code == 404

    queue = order(client, collaborator, project)["queue"]
    assert titles(queue) == ["Unpublished Results", "Public Background"]
    hidden, visible = queue
    assert hidden["openable"] is False
    assert hidden["library_id"] is None
    assert hidden["has_file"] is False
    assert hidden["cited_by"] == 1
    assert visible["openable"] is True
    assert visible["library_id"] == shared["library_id"]
    assert visible["has_file"] is True

    for item in order(client, owner, project)["queue"]:
        assert item["openable"] is True and item["has_file"] is True
