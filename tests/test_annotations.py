from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def seed_paper(client: TestClient, token: str, folder: Path) -> dict:
    make_pdf(folder / "paper.pdf", title="Shared Paper")
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    return client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()[0]


def test_highlights_are_shared_group_wide(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_paper(client, admin_token, library_dir)
    mira_token = create_member(client, admin_token, "mira@lab.edu")
    client.post(
        f"/api/libraries/{paper['library_id']}/members",
        json={"email": "mira@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )

    created = client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={
            "page": 2,
            "rects": [[0.1, 0.2, 0.9, 0.23], [0.1, 0.24, 0.5, 0.27]],
            "quote": "the scaling factor matters",
            "color": "yellow",
            "comment": "Is this the same trick as in T5?",
        },
        headers=auth(admin_token),
    ).json()
    assert created["page"] == 2
    assert len(created["rects"]) == 2
    assert created["user"]["name"] == "Admin"
    assert [c["content"] for c in created["comments"]] == ["Is this the same trick as in T5?"]

    # A viewer member sees the highlight and can join the thread.
    seen = client.get(
        f"/api/papers/{paper['id']}/annotations", headers=auth(mira_token)
    ).json()
    assert len(seen) == 1
    assert seen[0]["quote"] == "the scaling factor matters"

    updated = client.post(
        f"/api/annotations/{created['id']}/comments",
        json={"content": "Yes — see section 3.2."},
        headers=auth(mira_token),
    ).json()
    assert [c["user"]["name"] for c in updated["comments"]] == ["Admin", "Member"]

    # Viewers can also create their own highlights.
    resp = client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 1, "rects": [[0, 0, 0.5, 0.05]], "quote": "abstract"},
        headers=auth(mira_token),
    )
    assert resp.status_code == 201
    assert (
        len(client.get(f"/api/papers/{paper['id']}/annotations", headers=auth(admin_token)).json())
        == 2
    )


def test_only_authors_delete_their_content(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_paper(client, admin_token, library_dir)
    mira_token = create_member(client, admin_token, "mira@lab.edu")
    client.post(
        f"/api/libraries/{paper['library_id']}/members",
        json={"email": "mira@lab.edu", "role": "editor"},
        headers=auth(admin_token),
    )
    annotation = client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 1, "rects": [[0, 0, 1, 0.1]], "quote": "q"},
        headers=auth(mira_token),
    ).json()
    updated = client.post(
        f"/api/annotations/{annotation['id']}/comments",
        json={"content": "mira's comment"},
        headers=auth(mira_token),
    ).json()
    comment_id = updated["comments"][0]["id"]

    # The admin is not the author but has admin override; a non-author,
    # non-admin cannot delete. Create a third member to check.
    sam_token = create_member(client, admin_token, "sam@lab.edu")
    client.post(
        f"/api/libraries/{paper['library_id']}/members",
        json={"email": "sam@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    assert (
        client.delete(f"/api/annotations/{annotation['id']}", headers=auth(sam_token)).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/annotations/{annotation['id']}/comments/{comment_id}",
            headers=auth(sam_token),
        ).status_code
        == 403
    )

    assert (
        client.delete(
            f"/api/annotations/{annotation['id']}/comments/{comment_id}",
            headers=auth(mira_token),
        ).status_code
        == 204
    )
    assert (
        client.delete(f"/api/annotations/{annotation['id']}", headers=auth(mira_token)).status_code
        == 204
    )
    assert (
        client.get(f"/api/papers/{paper['id']}/annotations", headers=auth(admin_token)).json()
        == []
    )


def test_non_members_cannot_see_annotations(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_paper(client, admin_token, library_dir)
    outsider = create_member(client, admin_token, "out@lab.edu")
    resp = client.get(f"/api/papers/{paper['id']}/annotations", headers=auth(outsider))
    assert resp.status_code == 404
    resp = client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 1, "rects": [[0, 0, 1, 0.1]]},
        headers=auth(outsider),
    )
    assert resp.status_code == 404


def test_annotations_appear_in_activity_feed(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_paper(client, admin_token, library_dir)
    annotation = client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 1, "rects": [[0, 0, 1, 0.1]], "quote": "key passage"},
        headers=auth(admin_token),
    ).json()
    client.post(
        f"/api/annotations/{annotation['id']}/comments",
        json={"content": "worth discussing"},
        headers=auth(admin_token),
    )
    events = client.get(
        f"/api/libraries/{paper['library_id']}/activity", headers=auth(admin_token)
    ).json()
    kinds = {e["type"] for e in events}
    assert {"added", "highlighted", "commented"} <= kinds
    highlight = next(e for e in events if e["type"] == "highlighted")
    assert highlight["user_name"] == "Admin"
    assert highlight["paper_title"] == "Shared Paper"
