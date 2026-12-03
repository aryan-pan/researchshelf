from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def _library(client, token, tmp_path, n=3):
    folder = tmp_path / "lib"
    folder.mkdir()
    for i in range(n):
        make_pdf(folder / f"p{i}.pdf", title=f"Paper {i}", author="Ada Lovelace")
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    return library_id, sorted(p["id"] for p in papers)


def _paper(client, token, paper_id):
    return client.get(f"/api/papers/{paper_id}", headers=auth(token)).json()


def test_undo_and_redo_a_metadata_edit(client: TestClient, admin_token: str, tmp_path: Path):
    library_id, [pid, *_] = _library(client, admin_token, tmp_path)
    h = auth(admin_token)
    assert client.post(f"/api/libraries/{library_id}/undo", headers=h).status_code == 404
    client.patch(f"/api/papers/{pid}", json={"title": "Better Title", "year": 2021,
                                             "item_type": "book"}, headers=h)
    client.patch(f"/api/papers/{pid}", json={"venue": "Nature"}, headers=h)
    ops = client.get(f"/api/libraries/{library_id}/operations", headers=h).json()
    assert [o["summary"] for o in ops] == [
        "Edited the venue of “Better Title”",
        "Edited the title, year and type and fields of “Better Title”",
    ]
    assert ops[0]["user_name"] == "Admin" and ops[0]["can_undo"] and ops[0]["papers"] == 1

    undone = client.post(f"/api/libraries/{library_id}/undo", headers=h)
    assert undone.status_code == 200 and undone.json()["can_redo"]
    assert _paper(client, admin_token, pid)["venue"] is None
    client.post(f"/api/libraries/{library_id}/undo", headers=h)
    paper = _paper(client, admin_token, pid)
    assert paper["title"] == "Paper 0" and paper["year"] is None
    assert paper["item_type"] == "article"

    # Redo replays the most recently undone edit first.
    client.post(f"/api/libraries/{library_id}/redo", headers=h)
    paper = _paper(client, admin_token, pid)
    assert paper["title"] == "Better Title" and paper["item_type"] == "book"
    assert paper["venue"] is None
    # A new edit ends the redo chain.
    client.patch(f"/api/papers/{pid}", json={"abstract": "New."}, headers=h)
    assert client.post(f"/api/libraries/{library_id}/redo", headers=h).status_code == 404


def test_undo_refuses_when_the_field_changed_since(
    client: TestClient, admin_token: str, tmp_path: Path
):
    library_id, [pid, *_] = _library(client, admin_token, tmp_path)
    h = auth(admin_token)
    client.patch(f"/api/papers/{pid}", json={"venue": "Nature"}, headers=h)
    first = client.get(f"/api/libraries/{library_id}/operations", headers=h).json()[0]
    client.patch(f"/api/papers/{pid}", json={"venue": "Science"}, headers=h)
    resp = client.post(f"/api/operations/{first['id']}/undo", headers=h)
    assert resp.status_code == 409 and "venue" in resp.json()["detail"]
    assert _paper(client, admin_token, pid)["venue"] == "Science"


def test_tags_collections_and_batch_edit(client: TestClient, admin_token: str, tmp_path: Path):
    library_id, ids = _library(client, admin_token, tmp_path)
    h = auth(admin_token)
    client.put(f"/api/papers/{ids[0]}/tags", json={"tags": ["sleep", "keep"]}, headers=h)
    coll = client.post(f"/api/libraries/{library_id}/collections", json={"name": "Core"},
                       headers=h).json()
    client.put(f"/api/collections/{coll['id']}/papers/{ids[1]}", headers=h)

    resp = client.post(f"/api/libraries/{library_id}/papers/batch", json={
        "paper_ids": ids, "set": {"venue": "NeurIPS", "year": "2020"},
        "add_tags": ["to-read"], "remove_tags": ["SLEEP"], "add_to_collection": coll["id"],
    }, headers=h)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["changed"] == 3
    assert body["operation"]["summary"] == (
        "Set the venue to “NeurIPS”; set the year to 2020; tagged “to-read”; "
        "removed the tag “SLEEP”; added to “Core” on 3 papers")
    assert client.get(f"/api/papers/{ids[0]}/tags", headers=h).json() == ["keep", "to-read"]
    assert {p["venue"] for p in (_paper(client, admin_token, i) for i in ids)} == {"NeurIPS"}

    client.post(f"/api/libraries/{library_id}/undo", headers=h)
    assert client.get(f"/api/papers/{ids[0]}/tags", headers=h).json() == ["keep", "sleep"]
    assert {p["venue"] for p in (_paper(client, admin_token, i) for i in ids)} == {None}
    members = client.get(f"/api/libraries/{library_id}/papers",
                         params={"collection_id": coll["id"]}, headers=h).json()
    assert [p["id"] for p in members] == [ids[1]]

    # The earlier single edits undo in turn.
    client.post(f"/api/libraries/{library_id}/undo", headers=h)
    assert [p["id"] for p in client.get(f"/api/libraries/{library_id}/papers",
            params={"collection_id": coll["id"]}, headers=h).json()] == []
    client.post(f"/api/libraries/{library_id}/undo", headers=h)
    assert client.get(f"/api/papers/{ids[0]}/tags", headers=h).json() == []

    bad = client.post(f"/api/libraries/{library_id}/papers/batch",
                      json={"paper_ids": ids, "set": {"title": "x"}}, headers=h)
    assert bad.status_code == 422
    assert client.post(f"/api/libraries/{library_id}/papers/batch",
                       json={"paper_ids": ids}, headers=h).status_code == 422


def test_merge_is_history_only_and_roles_apply(
    client: TestClient, admin_token: str, tmp_path: Path
):
    library_id, ids = _library(client, admin_token, tmp_path)
    h = auth(admin_token)
    client.post(f"/api/libraries/{library_id}/duplicates/merge",
                json={"keep_id": ids[0], "merge_ids": [ids[1]]}, headers=h)
    [op] = client.get(f"/api/libraries/{library_id}/operations", headers=h).json()
    assert op["kind"] == "merge" and not op["can_undo"]
    assert op["summary"] == "Merged “Paper 1” into “Paper 0”"
    assert client.post(f"/api/operations/{op['id']}/undo", headers=h).status_code == 409

    viewer = create_member(client, admin_token, "viewer@lab.org")
    client.post(f"/api/libraries/{library_id}/members",
                json={"email": "viewer@lab.org", "role": "viewer"}, headers=h)
    assert client.get(f"/api/libraries/{library_id}/operations",
                      headers=auth(viewer)).status_code == 200
    assert client.post(f"/api/libraries/{library_id}/papers/batch",
                       json={"paper_ids": [ids[0]], "add_tags": ["x"]},
                       headers=auth(viewer)).status_code == 403
    stranger = create_member(client, admin_token, "stranger@lab.org")
    assert client.get(f"/api/libraries/{library_id}/operations",
                      headers=auth(stranger)).status_code == 404
