from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_library
from test_synthesis import _project

from researchshelf import dedupe

PUBMED = """TY  - JOUR
TI  - Cognitive behavioural therapy for insomnia in older adults: a randomised trial
AU  - Morin, Charles M.
PY  - 2021
DO  - 10.1/cbti
ER  -
TY  - JOUR
TI  - Sleep restriction therapy and daytime functioning
AU  - Spielman, Arthur
PY  - 2019
ER  -
TY  - JOUR
TI  - Sleep restriction therapy and daytime functioning
AU  - Spielman, Arthur
PY  - 2019
ER  -
"""

EMBASE = """TY  - JOUR
TI  - Cognitive behavioral therapy for insomnia in older adults: a randomized trial
AU  - Morin, C.
PY  - 2021
ER  -
TY  - JOUR
TI  - Digital CBT-I delivered by smartphone app for shift workers
AU  - Espie, Colin
PY  - 2023
ER  -
TY  - JOUR
TI  - Sleep restriction therapy and daytime functioning
AU  - Spielman, Arthur
PY  - 2019
ER  -
"""


def test_fuzzy_index():
    index = dedupe.FuzzyIndex()
    index.add(1, "Cognitive behavioural therapy for insomnia in older adults", 2021,
              ["Morin, Charles"], "10.1/a")
    hit = index.match("Cognitive behavioral therapy for insomnia in older adults.", 2022,
                      ["Charles Morin"], None)
    assert hit[0] == 1 and hit[1] > 0.9 and "a year apart" in hit[2]
    # Different DOIs, a different first author, or years far apart: not the same work.
    assert index.match("Cognitive behavioral therapy for insomnia in older adults", 2021,
                       ["Morin"], "10.1/b") is None
    assert index.match("Cognitive behavioral therapy for insomnia in older adults", 2021,
                       ["Smith"], None) is None
    assert index.match("Cognitive behavioral therapy for insomnia in older adults", 2015,
                       ["Morin"], None) is None
    assert index.match("Cognitive therapy", 2021, [], None) is None


def test_search_log_import_and_prisma(client: TestClient, admin_token: str, tmp_path: Path):
    project, student, viewer, outsider = _project(client, admin_token)
    pid = project["id"]
    folder = tmp_path / "review"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    client.post(f"/api/libraries/{library_id}/members",
                json={"email": "sam@lab.edu", "role": "editor"}, headers=auth(admin_token))
    url = f"/api/projects/{pid}/searches"

    def run(text, name, source, token=student):
        response = client.post(f"{url}/import", headers=auth(token), files={
            "file": (name, text.encode(), "application/x-research-info-systems")}, data={
            "library_id": str(library_id), "source": source, "platform": "Ovid",
            "query": "insomnia AND (CBT* OR cognitive)", "searched_on": "2026-11-30"})
        return response

    assert run(PUBMED, "p.ris", "PubMed", token=viewer).status_code == 403
    assert run(PUBMED, "p.ris", "PubMed", token=outsider).status_code == 404
    assert run("not a reference file", "x.txt", "PubMed").status_code == 422
    report = wait_job(client, student, run(PUBMED, "pubmed.ris", "MEDLINE").json())
    assert (report["records"], report["imported"], report["duplicates"]) == (3, 2, 1)
    report = wait_job(client, student, run(EMBASE, "embase.ris", "Embase").json())
    # One exact duplicate, one probable duplicate held back, one new record.
    assert (report["records"], report["imported"], report["duplicates"], report["held"]) == (
        3, 1, 1, 1)

    # The viewer can't open the library, so the matching paper is withheld.
    assert client.get(f"/api/projects/{pid}/duplicate-candidates",
                      headers=auth(viewer)).json()[0]["match"] is None
    candidates = client.get(f"/api/projects/{pid}/duplicate-candidates",
                            headers=auth(student)).json()
    assert len(candidates) == 1
    held = candidates[0]
    assert held["record"]["title"].startswith("Cognitive behavioral")
    assert held["match"]["title"].startswith("Cognitive behavioural") and held["search"] == "Embase"
    assert "same first author" in held["reasons"]
    assert client.put(f"/api/projects/{pid}/duplicate-candidates/{held['id']}",
                      json={"decision": "duplicate"}, headers=auth(viewer)).status_code == 403
    client.put(f"/api/projects/{pid}/duplicate-candidates/{held['id']}",
               json={"decision": "duplicate"}, headers=auth(student))
    assert client.put(f"/api/projects/{pid}/duplicate-candidates/{held['id']}",
                      json={"decision": "keep"}, headers=auth(student)).status_code == 404

    log = client.get(url, headers=auth(viewer)).json()["searches"]
    assert [(s["source"], s["records"], s["duplicates"], s["imported"], s["pending"])
            for s in log] == [("MEDLINE", 3, 1, 2, 0), ("Embase", 3, 2, 1, 0)]
    manual = client.post(url, json={"kind": "other", "source": "Citation searching",
                                    "records": 4}, headers=auth(student)).json()
    prisma = client.get(f"/api/projects/{pid}/prisma", headers=auth(viewer)).json()
    assert prisma["screened"] == 3 and prisma["duplicates_removed"] == 3
    assert prisma["identified"] == 6 and prisma["from_other_sources"] == 4
    assert [s["source"] for s in prisma["sources"]] == ["MEDLINE", "Embase",
                                                        "Citation searching"]
    assert "reviewed by hand" in prisma["dedupe_method"]
    csv = client.get(f"{url}.csv", headers=auth(viewer)).text
    assert "insomnia AND (CBT* OR cognitive)" in csv and "deduplication" in csv

    patched = client.patch(f"{url}/{manual['id']}", json={"records": 5},
                           headers=auth(student)).json()
    assert patched["records"] == 5
    assert client.delete(f"{url}/{manual['id']}", headers=auth(viewer)).status_code == 403
    assert client.delete(f"{url}/{manual['id']}", headers=auth(student)).status_code == 204

    # Keeping a probable duplicate files it as its own record.
    third = """TY  - JOUR
TI  - Digital CBT-I delivered by a smartphone app for shift workers
AU  - Espie, C.
PY  - 2023
ER  -
"""
    wait_job(client, student, run(third, "scopus.ris", "Scopus").json())
    held = client.get(f"/api/projects/{pid}/duplicate-candidates",
                      headers=auth(student)).json()[0]
    client.put(f"/api/projects/{pid}/duplicate-candidates/{held['id']}",
               json={"decision": "keep"}, headers=auth(student))
    assert client.get(f"/api/projects/{pid}/prisma", headers=auth(viewer)).json()[
        "screened"] == 4

    client.delete(f"/api/projects/{pid}", headers=auth(admin_token))
    from researchshelf.models import ReviewDuplicateCandidate, ReviewSearch
    db = client.app.state.sessionmaker()
    try:
        assert db.query(ReviewSearch).count() == 0
        assert db.query(ReviewDuplicateCandidate).count() == 0
    finally:
        db.close()


def test_deleting_the_matched_paper_unlinks_held_candidates(
    client: TestClient, admin_token: str, tmp_path: Path
):
    """The held record stays in the search log (its PRISMA count doesn't
    change); it just no longer points at a paper that's gone."""
    project, student, *_ = _project(client, admin_token)
    pid = project["id"]
    folder = tmp_path / "review"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    client.post(f"/api/libraries/{library_id}/members",
                json={"email": "sam@lab.edu", "role": "editor"}, headers=auth(admin_token))
    for text, source in ((PUBMED, "MEDLINE"), (EMBASE, "Embase")):
        wait_job(client, student, client.post(
            f"/api/projects/{pid}/searches/import", headers=auth(student),
            files={"file": ("s.ris", text.encode(), "application/x-research-info-systems")},
            data={"library_id": str(library_id), "source": source, "platform": "Ovid",
                  "query": "q", "searched_on": "2026-11-30"}).json())
    [held] = client.get(f"/api/projects/{pid}/duplicate-candidates", headers=auth(student)).json()
    matched = held["match"]["paper_id"]
    assert client.delete(f"/api/papers/{matched}", headers=auth(admin_token)).status_code == 204
    [after] = client.get(f"/api/projects/{pid}/duplicate-candidates", headers=auth(student)).json()
    assert after["id"] == held["id"] and after["match"] is None


def test_keeping_a_held_record_needs_the_library(
    client: TestClient, admin_token: str, tmp_path: Path
):
    project, student, *_ = _project(client, admin_token)
    pid = project["id"]
    folder = tmp_path / "review"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    for text, source in ((PUBMED, "MEDLINE"), (EMBASE, "Embase")):
        wait_job(client, admin_token, client.post(
            f"/api/projects/{pid}/searches/import", headers=auth(admin_token),
            files={"file": ("s.ris", text.encode(), "application/x-research-info-systems")},
            data={"library_id": str(library_id), "source": source}).json())
    papers = f"/api/libraries/{library_id}/papers"
    before = len(client.get(papers, headers=auth(admin_token)).json())

    # An editor of the project who isn't in the library can't add to it.
    [held] = client.get(f"/api/projects/{pid}/duplicate-candidates", headers=auth(student)).json()
    decide = f"/api/projects/{pid}/duplicate-candidates/{held['id']}"
    assert client.put(decide, json={"decision": "keep"}, headers=auth(student)).status_code == 403
    assert len(client.get(papers, headers=auth(admin_token)).json()) == before
    assert client.put(decide, json={"decision": "keep"},
                      headers=auth(admin_token)).status_code == 200
    assert len(client.get(papers, headers=auth(admin_token)).json()) == before + 1
