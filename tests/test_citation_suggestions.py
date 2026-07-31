from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_library
from test_uploads import pdf_bytes

from researchshelf.suggest import cited_citekeys, salient_terms

PASSAGE = (
    "Sudden storm onset drives ion drift in the polar cap, and the "
    "\\textbf{ion drift} response lags the storm onset by minutes."
)


def add_paper(
    client: TestClient,
    token: str,
    library_id: int,
    title: str,
    abstract: str = "",
    **fields,
) -> dict:
    upload = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", (f"{title[:20]}.pdf", pdf_bytes(title), "application/pdf"))],
        headers=auth(token),
    ).json()
    paper = upload["added"][0]
    body = {"title": title, "abstract": abstract, **fields}
    return client.patch(
        f"/api/papers/{paper['id']}", json=body, headers=auth(token)
    ).json()


def shelf(client: TestClient, token: str, folder: Path) -> tuple[int, dict]:
    library_id = create_library(client, token, folder)
    papers = {
        "drift": add_paper(
            client,
            token,
            library_id,
            "Ion Drift During Storm Onset",
            "Convection in the polar cap after a sudden storm onset.",
            doi="10.1/drift",
        ),
        "trees": add_paper(
            client,
            token,
            library_id,
            "Canopy Structure of Temperate Forests",
            "Leaf area index across deciduous woodland plots.",
            doi="10.1/trees",
        ),
    }
    return library_id, papers


def make_manuscript(client: TestClient, token: str, content: str = "") -> dict:
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Draft"}, headers=auth(token)
    ).json()
    if content:
        client.patch(
            f"/api/manuscripts/{manuscript['id']}",
            json={"content": content},
            headers=auth(token),
        )
    return manuscript


def suggest(client: TestClient, token: str, manuscript_id: int, text: str) -> dict:
    resp = client.post(
        f"/api/manuscripts/{manuscript_id}/suggest-citations",
        json={"text": text, "limit": 5},
        headers=auth(token),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_salient_terms_drop_markup_and_filler():
    terms = salient_terms(
        "As \\cite{smith2020} showed, the results of this study of "
        "\\emph{ion drift} indicate $\\alpha = 1$ ion drift onset."
    )
    assert "ion drift" in terms
    assert "ion" in terms and "drift" in terms
    for noise in ("results", "study", "showed", "smith2020", "emph", "alpha"):
        assert noise not in terms


def test_cited_citekeys_reads_both_editors():
    assert cited_citekeys("text \\citep[see][]{a2020, b2021} and \\cite{c2022}") == {
        "a2020",
        "b2021",
        "c2022",
    }
    assert cited_citekeys("Rich text cites [@a2020; @b2021] inline.") == {
        "a2020",
        "b2021",
    }


def test_topical_match_surfaces_with_a_reason(
    client: TestClient, admin_token: str, library_dir: Path
):
    _, papers = shelf(client, admin_token, library_dir)
    manuscript = make_manuscript(client, admin_token)

    result = suggest(client, admin_token, manuscript["id"], PASSAGE)
    assert result["excluded"] == 0
    assert "ion drift" in result["terms"]
    ids = [s["paper_id"] for s in result["suggestions"]]
    assert ids[0] == papers["drift"]["id"]
    assert papers["trees"]["id"] not in ids

    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    top = result["suggestions"][0]
    assert top["citekey"] == keys[str(papers["drift"]["id"])]
    assert "ion drift" in top["reason"]
    assert all(s["reason"].strip() for s in result["suggestions"])


def test_inserted_citekey_matches_the_generated_bibliography(
    client: TestClient, admin_token: str, library_dir: Path
):
    shelf(client, admin_token, library_dir)
    manuscript = make_manuscript(client, admin_token)
    top = suggest(client, admin_token, manuscript["id"], PASSAGE)["suggestions"][0]
    bib = client.get("/api/manuscripts/bibliography.bib", headers=auth(admin_token)).text
    assert f"{{{top['citekey']}," in bib


def test_already_cited_papers_are_never_suggested(
    client: TestClient, admin_token: str, library_dir: Path
):
    _, papers = shelf(client, admin_token, library_dir)
    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    key = keys[str(papers["drift"]["id"])]
    manuscript = make_manuscript(client, admin_token, f"Earlier work \\cite{{{key}}}.")

    result = suggest(client, admin_token, manuscript["id"], PASSAGE)
    assert result["excluded"] == 1
    assert papers["drift"]["id"] not in [s["paper_id"] for s in result["suggestions"]]


def test_cocitation_signal_fires_from_current_references(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id, papers = shelf(client, admin_token, library_dir)
    hidden = add_paper(
        client,
        admin_token,
        library_id,
        "Substorm Injection Boundaries",
        "A geometry unrelated to the passage's wording.",
        doi="10.1/substorm",
    )
    client.put(
        f"/api/papers/{papers['drift']['id']}/references",
        json=[{"doi": "10.1/substorm", "title": "Substorm Injection Boundaries"}],
        headers=auth(admin_token),
    )
    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    manuscript = make_manuscript(
        client,
        admin_token,
        f"Earlier work \\cite{{{keys[str(papers['drift']['id'])]}}}.",
    )

    result = suggest(client, admin_token, manuscript["id"], PASSAGE)
    match = next(s for s in result["suggestions"] if s["paper_id"] == hidden["id"])
    assert match["reason"].startswith("Cited by 1 of your current reference")


def test_engagement_explains_a_paper_the_writer_worked_on(
    client: TestClient, admin_token: str, library_dir: Path
):
    _, papers = shelf(client, admin_token, library_dir)
    client.post(
        f"/api/papers/{papers['trees']['id']}/annotations",
        json={"page": 1, "rects": [[0.1, 0.1, 0.3, 0.2]], "quote": "canopy"},
        headers=auth(admin_token),
    )
    manuscript = make_manuscript(client, admin_token)

    result = suggest(client, admin_token, manuscript["id"], PASSAGE)
    trees = next(s for s in result["suggestions"] if s["paper_id"] == papers["trees"]["id"])
    assert "highlighted" in trees["reason"]
    # Engagement never outranks a paper the passage is actually about.
    assert result["suggestions"][0]["paper_id"] == papers["drift"]["id"]


def test_suggestions_need_manuscript_access(
    client: TestClient, admin_token: str, library_dir: Path
):
    shelf(client, admin_token, library_dir)
    manuscript = make_manuscript(client, admin_token)
    client.post(
        "/api/users",
        json={"email": "other@lab.edu", "name": "Other", "password": "secret123"},
        headers=auth(admin_token),
    )
    token = client.post(
        "/api/auth/login", json={"email": "other@lab.edu", "password": "secret123"}
    ).json()["token"]
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/suggest-citations",
        json={"text": PASSAGE},
        headers=auth(token),
    )
    assert resp.status_code == 404
