import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from test_api import create_library, create_member
from test_workflow import seed_library


def make_collection(client: TestClient, token: str, library_id: int, name: str) -> int:
    resp = client.post(
        f"/api/libraries/{library_id}/collections", json={"name": name}, headers=auth(token)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def mint(client: TestClient, token: str, **body) -> dict:
    resp = client.post("/api/shares", json=body, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_library_share_is_anonymous_read_only(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta"])
    library_id = papers[0]["library_id"]
    share = mint(client, admin_token, scope="library", target_id=library_id)

    assert share["path"] == f"/s/{share['token']}"
    assert share["allow_downloads"] is False  # off unless asked for
    assert share["paper_count"] == 2

    # No Authorization header anywhere below — this is what a visitor sends.
    view = client.get(f"/api/public/shares/{share['token']}")
    assert view.status_code == 200, view.text
    body = view.json()
    assert body["kind"] == "library"
    assert body["title"] == "Lab Library"
    assert sorted(p["title"] for p in body["papers"]) == ["Alpha", "Beta"]

    # Only bibliographic fields cross the boundary.
    assert set(body["papers"][0]) == {
        "id", "title", "authors", "year", "venue", "doi", "arxiv_id", "abstract",
        "has_file",
    }

    # The owner can see the link was opened.
    listed = client.get(
        "/api/shares",
        params={"scope": "library", "target_id": library_id},
        headers=auth(admin_token),
    ).json()
    assert [s["view_count"] for s in listed] == [1]
    assert listed[0]["last_viewed_at"] is not None
    assert "token" not in listed[0] and "token_hash" not in listed[0]


def test_share_pdf_download_is_opt_in(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    paper_id = papers[0]["id"]

    private = mint(client, admin_token, scope="library", target_id=library_id)
    assert (
        client.get(
            f"/api/public/shares/{private['token']}/papers/{paper_id}/file"
        ).status_code
        == 404
    )

    open_share = mint(
        client, admin_token, scope="library", target_id=library_id, allow_downloads=True
    )
    resp = client.get(f"/api/public/shares/{open_share['token']}/papers/{paper_id}/file")
    assert resp.status_code == 200
    assert resp.content.startswith(b"%PDF")


def test_collection_and_project_shares_expose_only_their_scope(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta", "Gamma"])
    library_id = papers[0]["library_id"]
    alpha = next(p for p in papers if p["title"] == "Alpha")
    beta = next(p for p in papers if p["title"] == "Beta")

    collection_id = make_collection(client, admin_token, library_id, "Reading list")
    client.put(
        f"/api/collections/{collection_id}/papers/{alpha['id']}", headers=auth(admin_token)
    )
    collection_share = mint(
        client, admin_token, scope="collection", target_id=collection_id
    )
    view = client.get(f"/api/public/shares/{collection_share['token']}").json()
    assert [p["title"] for p in view["papers"]] == ["Alpha"]
    assert view["title"] == "Reading list"

    project_id = client.post(
        "/api/projects", json={"name": "Thesis"}, headers=auth(admin_token)
    ).json()["id"]
    client.put(
        f"/api/projects/{project_id}/papers/{beta['id']}", headers=auth(admin_token)
    )
    project_share = mint(client, admin_token, scope="project", target_id=project_id)
    view = client.get(f"/api/public/shares/{project_share['token']}").json()
    assert [p["title"] for p in view["papers"]] == ["Beta"]

    # A paper outside the collection's scope is not downloadable through it,
    # even with downloads on.
    open_collection = mint(
        client,
        admin_token,
        scope="collection",
        target_id=collection_id,
        allow_downloads=True,
    )
    token = open_collection["token"]
    assert (
        client.get(f"/api/public/shares/{token}/papers/{alpha['id']}/file").status_code
        == 200
    )
    assert (
        client.get(f"/api/public/shares/{token}/papers/{beta['id']}/file").status_code
        == 404
    )


def test_share_token_reaches_nothing_but_its_share(
    client: TestClient, admin_token: str, tmp_path: Path
):
    """A share token is not a session: it cannot stand in for a bearer token,
    cannot read another library, and cannot write anything."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    for folder, title in ((first, "Shared"), (second, "Private")):
        folder.mkdir()
        make_pdf(folder / "p.pdf", title=title, author="Doe")
    shared_id = create_library(client, admin_token, first)
    scan(client, admin_token, shared_id)
    other_id = create_library(client, admin_token, second)
    scan(client, admin_token, other_id)
    other_paper = client.get(
        f"/api/libraries/{other_id}/papers", headers=auth(admin_token)
    ).json()[0]["id"]

    share = mint(
        client, admin_token, scope="library", target_id=shared_id, allow_downloads=True
    )
    token = share["token"]

    # The other library is invisible, by token path and as a bearer token.
    assert (
        client.get(f"/api/public/shares/{token}/papers/{other_paper}/file").status_code
        == 404
    )
    for path in (
        f"/api/libraries/{other_id}",
        f"/api/libraries/{shared_id}",
        f"/api/papers/{other_paper}",
        f"/api/papers/{other_paper}/note",
        f"/api/papers/{other_paper}/annotations",
        "/api/libraries",
        "/api/me",
        "/api/me/prefs",
        "/api/users",
        "/api/server-settings",
        "/api/server-info",
        "/api/keys",
        "/api/jobs",
        "/api/projects",
        "/api/manuscripts",
        "/api/manuscripts/citekeys",
        "/api/shares?scope=library&target_id=1",
    ):
        assert client.get(path, headers=auth(token)).status_code == 401, path

    # Nothing under the public prefix writes.
    assert client.post(f"/api/public/shares/{token}", json={}).status_code == 405
    assert client.delete(f"/api/public/shares/{token}").status_code == 405
    assert (
        client.patch(
            f"/api/papers/{other_paper}", json={"title": "hacked"}, headers=auth(token)
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/libraries/{shared_id}/collections",
            json={"name": "nope"},
            headers=auth(token),
        ).status_code
        == 401
    )


def test_share_never_carries_private_user_content(
    client: TestClient, admin_token: str, library_dir: Path
):
    """Notes, highlights, comments, reading states, tags, and member names
    belong to people who never opted into the share."""
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    paper_id = papers[0]["id"]

    client.put(
        f"/api/papers/{paper_id}/note",
        json={"content_md": "SECRET-NOTE reviewer 2 was wrong"},
        headers=auth(admin_token),
    )
    annotation = client.post(
        f"/api/papers/{paper_id}/annotations",
        json={"page": 1, "rects": [[0.1, 0.1, 0.2, 0.2]], "quote": "SECRET-HIGHLIGHT"},
        headers=auth(admin_token),
    ).json()
    client.post(
        f"/api/annotations/{annotation['id']}/comments",
        json={"content": "SECRET-COMMENT"},
        headers=auth(admin_token),
    )
    client.put(
        f"/api/papers/{paper_id}/tags",
        json={"tags": ["SECRET-TAG"]},
        headers=auth(admin_token),
    )
    client.put(
        f"/api/papers/{paper_id}/reading-state",
        json={"status": "reading", "page": 4},
        headers=auth(admin_token),
    )

    share = mint(client, admin_token, scope="library", target_id=library_id)
    body = client.get(f"/api/public/shares/{share['token']}").text
    for secret in ("SECRET-NOTE", "SECRET-HIGHLIGHT", "SECRET-COMMENT", "SECRET-TAG"):
        assert secret not in body, secret
    for leak in ("admin@lab.edu", "file_path", "file_sha256", "library_id", "reading"):
        assert leak not in body, leak

    # The annotated-PDF export is a members-only route; a share can't reach it.
    assert (
        client.get(
            f"/api/papers/{paper_id}/export.pdf", headers=auth(share["token"])
        ).status_code
        == 401
    )


def test_revoked_and_expired_shares_stop_working(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]

    share = mint(client, admin_token, scope="library", target_id=library_id)
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 200
    assert (
        client.delete(f"/api/shares/{share['id']}", headers=auth(admin_token)).status_code
        == 204
    )
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 404
    assert client.get("/api/public/shares/not-a-real-token").status_code == 404

    expiring = mint(
        client, admin_token, scope="library", target_id=library_id, expires_in_days=7
    )
    assert client.get(f"/api/public/shares/{expiring['token']}").status_code == 200
    assert expiring["expires_at"] is not None

    # Wind the expiry back past now: the link dies without being deleted.
    from researchshelf.models import Share

    session = client.app.state.sessionmaker()
    row = session.get(Share, expiring["id"])
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    session.commit()
    session.close()
    assert client.get(f"/api/public/shares/{expiring['token']}").status_code == 404


def test_share_dies_with_its_creators_ownership(
    client: TestClient, admin_token: str, library_dir: Path
):
    """A link is only as alive as the ownership that minted it — so a
    deleted target (whose row id SQLite may later reuse for someone else's)
    cannot silently revive an old link."""
    papers = seed_library(client, admin_token, library_dir, ["Alpha", "Beta"])
    library_id = papers[0]["library_id"]
    collection_id = make_collection(client, admin_token, library_id, "Temporary")
    client.put(
        f"/api/collections/{collection_id}/papers/{papers[0]['id']}",
        headers=auth(admin_token),
    )
    share = mint(client, admin_token, scope="collection", target_id=collection_id)
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 200

    client.delete(f"/api/collections/{collection_id}", headers=auth(admin_token))
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 404

    # Demoting the minter kills their library links too.
    owner_token = create_member(client, admin_token, "owner@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "owner@lab.edu", "role": "owner"},
        headers=auth(admin_token),
    )
    theirs = mint(client, owner_token, scope="library", target_id=library_id)
    assert client.get(f"/api/public/shares/{theirs['token']}").status_code == 200
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "owner@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    assert client.get(f"/api/public/shares/{theirs['token']}").status_code == 404


def test_only_owners_can_mint_or_revoke_shares(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    library_id = papers[0]["library_id"]
    viewer_token = create_member(client, admin_token, "viewer@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    outsider_token = create_member(client, admin_token, "outsider@lab.edu")

    resp = client.post(
        "/api/shares",
        json={"scope": "library", "target_id": library_id},
        headers=auth(viewer_token),
    )
    assert resp.status_code == 403

    # A non-member gets 404, so a share link never confirms a library exists.
    resp = client.post(
        "/api/shares",
        json={"scope": "library", "target_id": library_id},
        headers=auth(outsider_token),
    )
    assert resp.status_code == 404
    assert (
        client.get(
            "/api/shares",
            params={"scope": "library", "target_id": library_id},
            headers=auth(outsider_token),
        ).status_code
        == 404
    )

    share = mint(client, admin_token, scope="library", target_id=library_id)
    assert (
        client.delete(
            f"/api/shares/{share['id']}", headers=auth(outsider_token)
        ).status_code
        == 404
    )
    assert client.get(f"/api/public/shares/{share['token']}").status_code == 200

    # Another user's project is not shareable either.
    project_id = client.post(
        "/api/projects", json={"name": "Mine"}, headers=auth(admin_token)
    ).json()["id"]
    assert (
        client.post(
            "/api/shares",
            json={"scope": "project", "target_id": project_id},
            headers=auth(outsider_token),
        ).status_code
        == 404
    )


def keys_by_title(bib: str) -> dict[str, str]:
    """title → citekey, parsed out of a BibTeX document."""
    entries = {}
    for block in bib.split("@article{")[1:]:
        key = block.split(",", 1)[0].strip()
        title = re.search(r"title = \{(.*?)\}", block).group(1)
        entries[title] = key
    return entries


def test_scoped_bibtex_keeps_library_wide_citekeys(
    client: TestClient, admin_token: str, library_dir: Path
):
    """Invariant 6: narrowing an export must not shift a citekey. The
    colliding titles all resolve to doe2024learning + suffixes, so a naive
    scoped export would hand the wrong suffix to a subset."""
    titles = [
        "Learning Alpha Systems",
        "Learning Beta Systems",
        "Learning Gamma Systems",
        "Learning Delta Systems",
    ]
    for i, title in enumerate(titles):
        make_pdf(library_dir / f"paper{i}.pdf", title=title, author="Jane Doe")
    library_id = create_library(client, admin_token, library_dir)
    scan(client, admin_token, library_id)
    papers = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()

    library_bib = client.get(
        f"/api/libraries/{library_id}/export.bib", headers=auth(admin_token)
    ).text
    library_keys = keys_by_title(library_bib)
    assert len(set(library_keys.values())) == 4  # collisions really did suffix

    # A collection holding the two *later* papers — the ones whose keys
    # depend on entries the collection does not contain.
    collection_id = make_collection(client, admin_token, library_id, "Subset")
    subset = [p for p in papers if p["title"].split()[1] in ("Gamma", "Delta")]
    for paper in subset:
        client.put(
            f"/api/collections/{collection_id}/papers/{paper['id']}",
            headers=auth(admin_token),
        )

    collection_bib = client.get(
        f"/api/collections/{collection_id}/export.bib", headers=auth(admin_token)
    ).text
    collection_keys = keys_by_title(collection_bib)
    assert len(collection_keys) == 2
    for title, key in collection_keys.items():
        assert key == library_keys[title], title

    # Same guarantee for a project's papers and for a share's export.
    project_id = client.post(
        "/api/projects", json={"name": "Thesis"}, headers=auth(admin_token)
    ).json()["id"]
    client.put(
        f"/api/projects/{project_id}/papers/{subset[0]['id']}", headers=auth(admin_token)
    )
    project_keys = keys_by_title(
        client.get(f"/api/projects/{project_id}/export.bib", headers=auth(admin_token)).text
    )
    assert project_keys == {subset[0]["title"]: library_keys[subset[0]["title"]]}

    share = mint(client, admin_token, scope="collection", target_id=collection_id)
    share_keys = keys_by_title(
        client.get(f"/api/public/shares/{share['token']}/export.bib").text
    )
    assert share_keys == collection_keys

    # And the citekeys the manuscript editor shows stay in agreement.
    citekeys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    for title, key in library_keys.items():
        paper_id = next(p["id"] for p in papers if p["title"] == title)
        assert citekeys[str(paper_id)] == key
