from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def seed_library(client: TestClient, token: str, folder: Path, title: str) -> dict:
    make_pdf(folder / f"{title.lower().replace(' ', '-')}.pdf", title=title)
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    return papers[0]


def highlight(client: TestClient, token: str, paper_id: int, quote: str, page: int) -> dict:
    resp = client.post(
        f"/api/papers/{paper_id}/annotations",
        json={"page": page, "rects": [[0.1, 0.2, 0.9, 0.24]], "quote": quote},
        headers=auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_highlight_is_findable_with_its_citekey_and_page(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_library(client, admin_token, library_dir, "Attention Scaling")
    highlight(client, admin_token, paper["id"], "the scaling factor matters", 7)

    hits = client.get(
        "/api/evidence", params={"q": "scaling factor"}, headers=auth(admin_token)
    ).json()
    assert len(hits) == 1
    hit = hits[0]
    assert hit["kind"] == "highlight"
    assert hit["passage"] == "the scaling factor matters"
    assert hit["page"] == 7
    assert hit["paper_id"] == paper["id"]
    assert hit["title"] == paper["title"]

    # The citekey must be the one the generated bibliography uses, or an
    # inserted \cite would not resolve against references.bib.
    citekeys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    assert hit["citekey"] == citekeys[str(paper["id"])]
    bib = client.get("/api/manuscripts/bibliography.bib", headers=auth(admin_token)).text
    assert f"{{{hit['citekey']}," in bib


def test_notes_are_searchable_too(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_library(client, admin_token, library_dir, "Retrieval Methods")
    client.put(
        f"/api/papers/{paper['id']}/note",
        json={"content_md": "Their ablation shows retrieval helps most on long tails."},
        headers=auth(admin_token),
    )

    hits = client.get(
        "/api/evidence", params={"q": "long tails"}, headers=auth(admin_token)
    ).json()
    assert [h["kind"] for h in hits] == ["note"]
    assert "long tails" in hits[0]["passage"]
    assert hits[0]["page"] is None
    assert hits[0]["paper_id"] == paper["id"]


def test_evidence_never_leaks_across_libraries_you_cannot_access(
    client: TestClient, admin_token: str, tmp_path: Path
):
    """The security case: another user's highlight, on a paper in a library
    the caller is not a member of, must never surface — not even though both
    highlights match the same query."""
    mine = seed_library(client, admin_token, tmp_path / "mine", "Shared Corpus")
    theirs = seed_library(client, admin_token, tmp_path / "theirs", "Private Corpus")

    mira_token = create_member(client, admin_token, "mira@lab.edu")
    client.post(
        f"/api/libraries/{mine['library_id']}/members",
        json={"email": "mira@lab.edu", "role": "editor"},
        headers=auth(admin_token),
    )

    highlight(client, mira_token, mine["id"], "sparse attention is enough", 3)
    highlight(client, admin_token, theirs["id"], "sparse attention is enough", 4)
    client.put(
        f"/api/papers/{theirs['id']}/note",
        json={"content_md": "sparse attention is enough for our setting"},
        headers=auth(admin_token),
    )

    hits = client.get(
        "/api/evidence", params={"q": "sparse attention"}, headers=auth(mira_token)
    ).json()
    assert [h["paper_id"] for h in hits] == [mine["id"]]
    assert all(h["title"] != "Private Corpus" for h in hits)

    # Mira is not a member, so the library itself stays invisible as well.
    resp = client.get(
        f"/api/libraries/{theirs['library_id']}/papers", headers=auth(mira_token)
    )
    assert resp.status_code == 404


def test_evidence_is_your_own_reading_not_the_teams(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_library(client, admin_token, library_dir, "Group Reading")
    mira_token = create_member(client, admin_token, "mira@lab.edu")
    client.post(
        f"/api/libraries/{paper['library_id']}/members",
        json={"email": "mira@lab.edu", "role": "editor"},
        headers=auth(admin_token),
    )
    highlight(client, mira_token, paper["id"], "curriculum order barely matters", 2)

    admin_hits = client.get(
        "/api/evidence", params={"q": "curriculum order"}, headers=auth(admin_token)
    ).json()
    assert admin_hits == []

    mira_hits = client.get(
        "/api/evidence", params={"q": "curriculum order"}, headers=auth(mira_token)
    ).json()
    assert len(mira_hits) == 1
    assert mira_hits[0]["passage"] == "curriculum order barely matters"


def test_short_queries_and_wildcards_return_nothing(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_library(client, admin_token, library_dir, "Wildcards")
    highlight(client, admin_token, paper["id"], "a measured claim", 1)

    assert client.get("/api/evidence", params={"q": "a"}, headers=auth(admin_token)).json() == []
    # % is a literal here, not "match everything".
    assert (
        client.get("/api/evidence", params={"q": "%%"}, headers=auth(admin_token)).json()
        == []
    )
    assert client.get("/api/evidence", params={"q": "measured"}, headers=auth(admin_token)).json()
