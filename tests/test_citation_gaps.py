from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_member
from test_projects import make_project
from test_workflow import seed_library

FOUNDATIONAL = "Attention Is All You Need Revisited"


def seed_project(client: TestClient, token: str, folder: Path) -> tuple[dict, dict]:
    """A project holding two library papers, ready for reference rows."""
    papers = {
        p["title"]: p
        for p in seed_library(client, token, folder, ["Alpha", "Beta", "Gamma"])
    }
    project = make_project(client, token)
    for title in ("Alpha", "Beta"):
        client.put(
            f"/api/projects/{project['id']}/papers/{papers[title]['id']}",
            headers=auth(token),
        )
    return project, papers


def put_refs(client: TestClient, token: str, paper: dict, refs: list[dict]) -> None:
    resp = client.put(
        f"/api/papers/{paper['id']}/references", json=refs, headers=auth(token)
    )
    assert resp.status_code == 200, resp.text


def gaps(client: TestClient, token: str, project: dict, **params) -> list[dict]:
    resp = client.get(
        f"/api/projects/{project['id']}/gaps", params=params, headers=auth(token)
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_shared_reference_surfaces_as_one_gap(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, papers = seed_project(client, admin_token, library_dir)
    put_refs(
        client,
        admin_token,
        papers["Alpha"],
        [
            {"doi": "10.1234/foundational", "title": FOUNDATIONAL, "year": 2017},
            {"doi": "10.1234/only-alpha", "title": "A Work Only Alpha Cites"},
        ],
    )
    put_refs(
        client,
        admin_token,
        papers["Beta"],
        [{"doi": "10.1234/foundational", "title": FOUNDATIONAL}],
    )

    found = gaps(client, admin_token, project)
    assert len(found) == 1
    gap = found[0]
    assert gap["doi"] == "10.1234/foundational"
    assert gap["title"] == FOUNDATIONAL
    assert gap["year"] == 2017
    assert gap["citing_count"] == 2
    assert sorted(p["id"] for p in gap["citing_papers"]) == sorted(
        [papers["Alpha"]["id"], papers["Beta"]["id"]]
    )
    assert {p["title"] for p in gap["citing_papers"]} == {"Alpha", "Beta"}


def test_references_already_on_the_shelf_are_not_gaps(
    client: TestClient, admin_token: str, library_dir: Path
):
    """Gamma is in the library but not the project — citing it is not a gap."""
    project, papers = seed_project(client, admin_token, library_dir)
    client.patch(
        f"/api/papers/{papers['Gamma']['id']}",
        json={"doi": "10.1234/gamma"},
        headers=auth(admin_token),
    )
    for title in ("Alpha", "Beta"):
        put_refs(
            client,
            admin_token,
            papers[title],
            [
                {"doi": "10.1234/gamma", "title": "Gamma"},
                {"doi": "10.1234/missing", "title": "A Work Nobody Here Holds"},
            ],
        )

    found = gaps(client, admin_token, project)
    assert [gap["doi"] for gap in found] == ["10.1234/missing"]


def test_min_shared_filters_the_long_tail(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, papers = seed_project(client, admin_token, library_dir)
    put_refs(
        client,
        admin_token,
        papers["Alpha"],
        [
            {"doi": "10.1234/shared", "title": "A Widely Shared Reference"},
            {"doi": "10.1234/solo", "title": "A Reference With A Single Citer"},
        ],
    )
    put_refs(
        client,
        admin_token,
        papers["Beta"],
        [{"doi": "10.1234/shared", "title": "A Widely Shared Reference"}],
    )

    assert [gap["doi"] for gap in gaps(client, admin_token, project)] == ["10.1234/shared"]
    loose = gaps(client, admin_token, project, min_shared=1)
    assert [gap["doi"] for gap in loose] == ["10.1234/shared", "10.1234/solo"]
    assert [gap["citing_count"] for gap in loose] == [2, 1]
    assert gaps(client, admin_token, project, min_shared=3) == []


def test_doi_and_title_records_collapse_into_one_gap(
    client: TestClient, admin_token: str, library_dir: Path
):
    """Bibliographies differ in completeness: one paper's reference carries a
    DOI, another's is title-only. They are the same work, cited twice."""
    project, papers = seed_project(client, admin_token, library_dir)
    put_refs(
        client,
        admin_token,
        papers["Alpha"],
        [{"doi": "10.1234/foundational", "title": FOUNDATIONAL, "year": 2017}],
    )
    put_refs(
        client,
        admin_token,
        papers["Beta"],
        [{"title": FOUNDATIONAL.lower()}],
    )

    found = gaps(client, admin_token, project)
    assert len(found) == 1
    assert found[0]["citing_count"] == 2
    assert found[0]["doi"] == "10.1234/foundational"
    assert found[0]["year"] == 2017


def test_gaps_are_scoped_to_the_caller(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, papers = seed_project(client, admin_token, library_dir)
    put_refs(
        client,
        admin_token,
        papers["Alpha"],
        [{"doi": "10.1234/foundational", "title": FOUNDATIONAL}],
    )
    outsider = create_member(client, admin_token, "other@lab.edu")

    resp = client.get(f"/api/projects/{project['id']}/gaps", headers=auth(outsider))
    assert resp.status_code == 404


def test_gaps_are_empty_without_stored_references(
    client: TestClient, admin_token: str, library_dir: Path
):
    project, _ = seed_project(client, admin_token, library_dir)
    assert gaps(client, admin_token, project) == []
