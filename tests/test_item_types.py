import json
import sqlite3
from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_library
from test_zotero_import import build_zotero_dir

from researchshelf import resolver


def _library(client, token, tmp_path) -> int:
    folder = tmp_path / "lib"
    folder.mkdir()
    return create_library(client, token, folder)


def _create(client, token, library_id, **body):
    resp = client.post(
        f"/api/libraries/{library_id}/papers", json=body, headers=auth(token)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_item_type_listing(client: TestClient, admin_token: str):
    types = client.get("/api/item-types", headers=auth(admin_token)).json()
    ids = [t["id"] for t in types]
    for wanted in ("article", "book", "chapter", "thesis", "dataset", "software",
                   "webpage", "talk"):
        assert wanted in ids
    book = next(t for t in types if t["id"] == "book")
    assert {"publisher", "isbn", "edition"} <= {f["key"] for f in book["fields"]}


def test_create_patch_and_filter(client: TestClient, admin_token: str, tmp_path: Path):
    library_id = _library(client, admin_token, tmp_path)
    article = _create(client, admin_token, library_id, title="Plain Article", year=2020)
    assert article["item_type"] == "article" and article["details"] == {}

    book = _create(
        client, admin_token, library_id, title="Deep Learning", authors=["Ian Goodfellow"],
        year=2016, venue="Adaptive Computation", item_type="book",
        details={"publisher": "MIT Press", "isbn": "9780262035613", "bogus": "x"},
    )
    assert book["item_type"] == "book"
    assert book["details"] == {"publisher": "MIT Press", "isbn": "9780262035613"}

    bad = client.post(
        f"/api/libraries/{library_id}/papers",
        json={"title": "X", "item_type": "spaceship"}, headers=auth(admin_token),
    )
    assert bad.status_code == 422

    patched = client.patch(
        f"/api/papers/{article['id']}",
        json={"item_type": "dataset", "details": {"version": "2.1", "url": "https://x.org"}},
        headers=auth(admin_token),
    ).json()
    assert patched["item_type"] == "dataset"
    assert patched["details"] == {"version": "2.1", "url": "https://x.org"}
    cleared = client.patch(
        f"/api/papers/{article['id']}", json={"details": {"url": ""}},
        headers=auth(admin_token),
    ).json()
    assert cleared["details"] == {"version": "2.1"}

    def listed(kind):
        return {
            p["title"] for p in client.get(
                f"/api/libraries/{library_id}/papers", params={"item_type": kind},
                headers=auth(admin_token),
            ).json()
        }

    _create(client, admin_token, library_id, title="Untyped Article")
    assert listed("book") == {"Deep Learning"}
    assert listed("dataset") == {"Plain Article"}
    assert listed("article") == {"Untyped Article"}
    full = client.get(f"/api/papers/{book['id']}", headers=auth(admin_token)).json()
    assert full["details"]["publisher"] == "MIT Press"


def test_exports_follow_type(client: TestClient, admin_token: str, tmp_path: Path):
    library_id = _library(client, admin_token, tmp_path)
    plain = _create(client, admin_token, library_id, title="Attention Is All You Need",
                    authors=["Ashish Vaswani"], year=2017, venue="NeurIPS")
    _create(client, admin_token, library_id, title="Deep Learning",
            authors=["Ian Goodfellow"], year=2016, item_type="book",
            details={"publisher": "MIT Press", "place": "Cambridge, MA"})
    _create(client, admin_token, library_id, title="A Study of Things",
            authors=["Ada Lovelace"], year=2019, venue="University of Somewhere",
            item_type="thesis", details={"thesis_type": "Master's thesis"})
    _create(client, admin_token, library_id, title="ImageNet Dataset",
            authors=["Jia Deng"], year=2009, item_type="dataset",
            details={"version": "1.0", "url": "https://image-net.org"})

    bib = client.get(
        f"/api/libraries/{library_id}/export.bib", headers=auth(admin_token)
    ).text
    assert "@article{vaswani2017attention," in bib and "journal = {NeurIPS}" in bib
    assert "@book{goodfellow2016deep," in bib
    assert "publisher = {MIT Press}" in bib and "address = {Cambridge, MA}" in bib
    assert "@mastersthesis{lovelace2019study," in bib
    assert "school = {University of Somewhere}" in bib
    assert "@misc{deng2009imagenet," in bib and "note = {Dataset}" in bib

    single = client.get(
        f"/api/papers/{plain['id']}/export.bib", headers=auth(admin_token)
    ).text
    assert single.startswith("@article{vaswani2017attention,")

    csl = json.loads(client.get(
        f"/api/libraries/{library_id}/export.csl.json", headers=auth(admin_token)
    ).text)
    by_title = {item["title"]: item for item in csl}
    assert by_title["Deep Learning"]["type"] == "book"
    assert by_title["Deep Learning"]["publisher"] == "MIT Press"
    assert by_title["ImageNet Dataset"]["type"] == "dataset"
    assert by_title["ImageNet Dataset"]["URL"] == "https://image-net.org"
    assert by_title["Attention Is All You Need"]["type"] == "article-journal"

    ris = client.get(
        f"/api/libraries/{library_id}/export.ris", headers=auth(admin_token)
    ).text
    assert "TY  - BOOK" in ris and "TY  - THES" in ris and "TY  - DATA" in ris


def test_reference_import_keeps_types(client: TestClient, admin_token: str, tmp_path: Path):
    library_id = _library(client, admin_token, tmp_path)
    bib = r"""
@book{knuth1997,
  title = {The Art of Computer Programming},
  author = {Donald E. Knuth},
  year = {1997},
  publisher = {Addison-Wesley},
  edition = {3},
  isbn = {0201896834},
}
@incollection{doe2010,
  title = {A Chapter on Things},
  author = {Jane Doe},
  booktitle = {Handbook of Things},
  editor = {Alan Smith and Grace Hopper},
  pages = {10--20},
  year = {2010},
}
@phdthesis{roe2015,
  title = {Thinking Machines},
  author = {Richard Roe},
  school = {MIT},
  year = {2015},
}
"""
    resp = client.post(
        f"/api/libraries/{library_id}/import/references",
        files={"file": ("refs.bib", bib.encode(), "text/plain")},
        headers=auth(admin_token),
    )
    assert resp.status_code == 202, resp.text
    assert wait_job(client, admin_token, resp.json())["added"] == 3
    papers = {
        p["title"]: p for p in client.get(
            f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
        ).json()
    }
    knuth = papers["The Art of Computer Programming"]
    assert knuth["item_type"] == "book"
    assert knuth["details"]["publisher"] == "Addison-Wesley"
    assert knuth["details"]["isbn"] == "0201896834"
    assert knuth["venue"] is None
    chapter = papers["A Chapter on Things"]
    assert chapter["item_type"] == "chapter"
    assert chapter["venue"] == "Handbook of Things"
    assert chapter["details"]["editors"] == "Alan Smith; Grace Hopper"
    thesis = papers["Thinking Machines"]
    assert thesis["item_type"] == "thesis" and thesis["venue"] == "MIT"
    assert thesis["details"]["thesis_type"] == "PhD thesis"


def test_zotero_items_without_pdf(client: TestClient, admin_token: str, tmp_path: Path):
    zotero_dir = build_zotero_dir(tmp_path)
    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    conn.execute("INSERT INTO itemTypes VALUES (4, 'book')")
    conn.execute("INSERT INTO items VALUES (5, 4, 'BOOK5555')")
    conn.execute("INSERT INTO fields VALUES (7, 'publisher')")
    conn.execute("INSERT INTO fields VALUES (8, 'ISBN')")
    conn.executemany("INSERT INTO itemDataValues VALUES (?, ?)",
                     [(20, "Pattern Recognition"), (21, "Springer"), (22, "9780387310732")])
    conn.executemany("INSERT INTO itemData VALUES (?, ?, ?)",
                     [(5, 1, 20), (5, 7, 21), (5, 8, 22)])
    conn.commit()
    conn.close()
    library_id = _library(client, admin_token, tmp_path)

    def run():
        resp = client.post(
            f"/api/libraries/{library_id}/import/zotero",
            json={"zotero_dir": str(zotero_dir)}, headers=auth(admin_token),
        )
        return wait_job(client, admin_token, resp.json())

    report = run()
    assert report["imported"] == 1 and report["imported_without_pdf"] == 2
    papers = {
        p["title"]: p for p in client.get(
            f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
        ).json()
    }
    assert set(papers) == {
        "Scaling Laws for Neural Language Models", "Ghost Paper Without PDF",
        "Pattern Recognition",
    }
    book = papers["Pattern Recognition"]
    assert book["item_type"] == "book" and book["file_path"] == ""
    assert book["details"] == {"publisher": "Springer", "isbn": "9780387310732"}
    assert papers["Scaling Laws for Neural Language Models"]["item_type"] == "article"

    again = run()
    assert again["imported"] == 0 and again["imported_without_pdf"] == 0
    assert again["duplicates"] == 3


def test_resolve_sets_type_from_crossref(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    library_id = _library(client, admin_token, tmp_path)
    monkeypatch.setattr(resolver, "crossref_work", lambda doi, timeout, enabled=True: {
        "type": "book-chapter", "title": ["On Chapters"], "author": [{"family": "Roe"}],
        "issued": {"date-parts": [[2012]]}, "container-title": ["Big Handbook"],
        "publisher": "Springer", "page": "1-9",
    })
    resp = client.post(
        f"/api/libraries/{library_id}/resolve",
        json={"query": "10.1000/chapter", "allow_fileless": True},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    paper = resp.json()
    assert paper["item_type"] == "chapter"
    assert paper["venue"] == "Big Handbook"
    assert paper["details"] == {"publisher": "Springer", "pages": "1-9"}


def test_deleting_a_paper_removes_its_details(client: TestClient, admin_token: str, tmp_path: Path):
    """SQLite reuses row ids: details left behind would attach to the next paper."""
    from researchshelf.models import PaperDetail

    library_id = _library(client, admin_token, tmp_path)
    book = _create(
        client, admin_token, library_id, title="A Book", item_type="book",
        details={"publisher": "Press"},
    )
    assert client.delete(f"/api/papers/{book['id']}", headers=auth(admin_token)).status_code == 204
    with client.app.state.sessionmaker() as db:
        assert db.query(PaperDetail).filter(PaperDetail.paper_id == book["id"]).count() == 0
    fresh = _create(client, admin_token, library_id, title="Next Paper")
    assert fresh["item_type"] == "article" and fresh["details"] == {}


# ---------------------------------------------------------------- ISBNs (#58)


def _isbn_error(resp) -> str:
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail[0]["loc"][-1] == "isbn"
    return detail[0]["msg"]


def test_typed_isbns_are_validated_and_normalized(
    client: TestClient, admin_token: str, tmp_path: Path
):
    library_id = _library(client, admin_token, tmp_path)
    for typed, stored in (
        ("978-0-306-40615-7", "9780306406157"),   # ISBN-13 with hyphens
        ("0 306 40615 2", "0306406152"),          # ISBN-10 with spaces
        ("0-8044-2957-x", "080442957X"),          # ISBN-10 ending in a lowercase x
    ):
        book = _create(client, admin_token, library_id, title=f"Book {typed}",
                       item_type="book", details={"isbn": typed})
        assert book["details"]["isbn"] == stored
        again = client.get(f"/api/papers/{book['id']}", headers=auth(admin_token)).json()
        assert again["details"]["isbn"] == stored

    for typed, says in (
        ("9780306406158", "check digit"),
        ("0306406153", "check digit"),
        ("9771234567898", "978 or 979"),
        ("12345", "10 digits"),
        ("97803064061X7", "10 digits"),
    ):
        resp = client.post(
            f"/api/libraries/{library_id}/papers",
            json={"title": "Typo", "item_type": "book", "details": {"isbn": typed}},
            headers=auth(admin_token),
        )
        assert says in _isbn_error(resp)
    titles = [p["title"] for p in client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()]
    assert "Typo" not in titles


def test_isbn_edits_keep_partial_update_semantics(
    client: TestClient, admin_token: str, tmp_path: Path
):
    from test_api import create_member

    library_id = _library(client, admin_token, tmp_path)
    book = _create(client, admin_token, library_id, title="Original Title", item_type="book",
                   details={"isbn": "9780306406157", "publisher": "Plenum"})

    def patch(body, token=admin_token):
        return client.patch(f"/api/papers/{book['id']}", json=body, headers=auth(token))

    # An invalid ISBN saves nothing from the same request.
    resp = patch({"title": "Changed Title", "details": {"isbn": "9780306406158",
                                                         "publisher": "Elsewhere"}})
    _isbn_error(resp)
    current = client.get(f"/api/papers/{book['id']}", headers=auth(admin_token)).json()
    assert current["title"] == "Original Title"
    assert current["details"] == {"isbn": "9780306406157", "publisher": "Plenum"}

    # Omitted: unchanged. Replaced: normalized. Empty: cleared.
    assert patch({"details": {"publisher": "Plenum Press"}}).json()["details"]["isbn"] == (
        "9780306406157"
    )
    assert patch({"details": {"isbn": "0-306-40615-2"}}).json()["details"]["isbn"] == "0306406152"
    assert "isbn" not in patch({"details": {"isbn": ""}}).json()["details"]

    # Library permissions are unchanged: a viewer can't edit, valid ISBN or not.
    viewer = create_member(client, admin_token, "isbn-viewer@lab.edu")
    client.post(f"/api/libraries/{library_id}/members",
                json={"email": "isbn-viewer@lab.edu", "role": "viewer"}, headers=auth(admin_token))
    assert patch({"details": {"isbn": "9780306406157"}}, token=viewer).status_code == 403


def test_imported_isbns_are_kept_and_survive_unrelated_edits(
    client: TestClient, admin_token: str, tmp_path: Path
):
    """Imports keep what the source said (Zotero and publishers can list
    several ISBNs). Validation only applies to a value a person changes."""
    library_id = _library(client, admin_token, tmp_path)
    bib = rb"""
@book{legacy2001,
  title = {Two Printings},
  author = {Some Author},
  year = {2001},
  isbn = {9780306406157 0306406152},
}
"""
    resp = client.post(
        f"/api/libraries/{library_id}/import/references",
        files={"file": ("refs.bib", bib, "text/plain")}, headers=auth(admin_token),
    )
    assert wait_job(client, admin_token, resp.json())["added"] == 1
    paper = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()[0]
    legacy = paper["details"]["isbn"]
    assert legacy == "9780306406157 0306406152"

    # The paper page sends every field back on save; an untouched ISBN passes.
    resp = client.patch(
        f"/api/papers/{paper['id']}",
        json={"title": "Two Printings, Revised", "details": {**paper["details"]}},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["details"]["isbn"] == legacy
    # Changing it means typing one valid ISBN.
    resp = client.patch(f"/api/papers/{paper['id']}", json={"details": {"isbn": legacy + "1"}},
                        headers=auth(admin_token))
    _isbn_error(resp)


def test_exports_keep_the_isbn(client: TestClient, admin_token: str, tmp_path: Path):
    library_id = _library(client, admin_token, tmp_path)
    _create(client, admin_token, library_id, title="Exported Book", authors=["A Writer"],
            year=2000, item_type="book", details={"isbn": "978-0-306-40615-7"})
    bib = client.get(f"/api/libraries/{library_id}/export.bib", headers=auth(admin_token)).text
    assert "isbn = {9780306406157}" in bib
    csl = json.loads(client.get(
        f"/api/libraries/{library_id}/export.csl.json", headers=auth(admin_token)).text)
    assert csl[0]["ISBN"] == "9780306406157"
    ris = client.get(f"/api/libraries/{library_id}/export.ris", headers=auth(admin_token)).text
    assert "SN  - 9780306406157" in ris
