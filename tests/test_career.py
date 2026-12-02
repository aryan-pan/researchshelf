from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_library
from test_team import _project, _uid

from researchshelf import career, funding, orcid

NIH = {"results": [{
    "appl_id": 11, "project_num": "R01MH1", "project_title": "CBT for insomnia in teens",
    "principal_investigators": [{"full_name": "Ada Byron"}],
    "organization": {"org_name": "State University"}, "award_amount": 450000,
    "fiscal_year": 2025, "project_start_date": "2024-04-01T00:00:00",
    "project_end_date": "2029-03-31T00:00:00", "activity_code": "R01",
    "abstract_text": "Sleep " * 200, "agency_ic_admin": {"abbreviation": "NIMH"},
}, {
    "appl_id": 12, "project_num": "I01", "project_title": "Insomnia in veterans",
    "agency_ic_admin": {"abbreviation": "VA"},
}]}
NSF = {"response": {"award": [{
    "id": "2400001", "title": "Sleep and learning", "awardeeName": "Tech U",
    "piFirstName": "Alan", "piLastName": "Turing", "fundsObligatedAmt": "300000",
    "startDate": "09/01/2024", "expDate": "08/31/2027", "fundProgramName": "Cog Neuro",
}, {"id": "2400002", "title": "CBT for insomnia in teens"}]}}


def test_funding_parsers():
    nih = funding.parse_nih(NIH)
    assert nih[0]["funder"] == "NIH NIMH" and nih[1]["funder"] == "VA"
    assert nih[0]["url"] == "https://reporter.nih.gov/project-details/11"
    assert nih[0]["start"] == "2024-04-01" and nih[0]["abstract"].endswith("…")
    nsf = funding.parse_nsf(NSF)
    assert nsf[0]["start"] == "2024-09-01" and nsf[0]["amount"] == 300000
    assert nsf[0]["investigators"] == ["Alan Turing"] and nsf[0]["year"] == 2024


def test_grants_and_funding(client: TestClient, admin_token: str, monkeypatch):
    project, student, viewer, outsider = _project(client, admin_token)
    pid = project["id"]
    body = {"title": "R01 renewal", "funder": "NIH", "amount": 1200000, "status": "drafting",
            "deadline": "2027-02-05", "lead_id": _uid(client, student)}
    assert client.post(f"/api/projects/{pid}/grants", json=body,
                       headers=auth(viewer)).status_code == 403
    assert client.post(f"/api/projects/{pid}/grants", json={**body, "deadline": "Feb 5"},
                       headers=auth(student)).status_code == 422
    assert client.post(f"/api/projects/{pid}/grants", json={**body, "lead_id": _uid(
        client, outsider)}, headers=auth(student)).status_code == 422
    grant = client.post(f"/api/projects/{pid}/grants", json=body, headers=auth(student)).json()
    assert grant["lead_name"] == "Member"
    client.post(f"/api/projects/{pid}/grants", json={"title": "Seed", "amount": 50000,
                "status": "awarded"}, headers=auth(student))
    resp = client.patch(f"/api/grants/{grant['id']}", json={"status": "submitted"},
                        headers=auth(student))
    assert resp.json()["status"] == "submitted" and resp.json()["deadline"] == "2027-02-05"
    listed = client.get(f"/api/projects/{pid}/grants", headers=auth(viewer)).json()
    assert [g["title"] for g in listed["grants"]] == ["R01 renewal", "Seed"]
    assert listed["summary"] == {"USD": {"pending": 1200000.0, "awarded": 50000.0}}
    assert client.get(f"/api/projects/{pid}/team", headers=auth(viewer)).json()[
        "counts"]["grants"] == 2
    assert client.get(f"/api/projects/{pid}/grants", headers=auth(outsider)).status_code == 404

    monkeypatch.setattr(funding, "_post_nih", lambda body, timeout: NIH)
    calls = []

    def nsf(params, timeout):
        calls.append(params["keyword"])
        return NSF if not params["keyword"].startswith('"') else {"response": {"award": []}}

    monkeypatch.setattr(funding, "_get_nsf", nsf)
    found = client.get(f"/api/projects/{pid}/funding?q=insomnia teens", headers=auth(viewer))
    titles = [r["title"] for r in found.json()]
    assert titles == ["CBT for insomnia in teens", "Sleep and learning", "Insomnia in veterans"]
    assert calls == ['"insomnia teens"', "insomnia teens"]
    client.put("/api/server-settings", json={"funding_search_enabled": False},
               headers=auth(admin_token))
    assert client.get(f"/api/projects/{pid}/funding?q=sleep",
                      headers=auth(viewer)).status_code == 403

    client.delete(f"/api/grants/{grant['id']}", headers=auth(student))
    client.delete(f"/api/projects/{pid}", headers=auth(admin_token))
    assert client.get(f"/api/grants/{grant['id']}", headers=auth(admin_token)).status_code in (
        404, 405)


def test_calendar_feed(client: TestClient, admin_token: str):
    project, student, viewer, outsider = _project(client, admin_token)
    pid = project["id"]
    sam = _uid(client, student)
    client.post(f"/api/projects/{pid}/milestones", json={"title": "Proposal, defence",
                "due": "2027-03-01"}, headers=auth(admin_token))
    client.post(f"/api/projects/{pid}/tasks", json={"title": "Read Smith", "due": "2027-01-10",
                "assignee_id": sam}, headers=auth(admin_token))
    client.post(f"/api/projects/{pid}/tasks", json={"title": "Not mine", "due": "2027-01-11"},
                headers=auth(admin_token))
    client.post(f"/api/projects/{pid}/grants", json={"title": "Fellowship", "funder": "NSF",
                "deadline": "2027-02-05"}, headers=auth(admin_token))
    client.post(f"/api/projects/{pid}/grants", json={"title": "Old", "status": "declined",
                "deadline": "2026-01-01"}, headers=auth(admin_token))

    assert client.get("/api/me/calendar", headers=auth(student)).json()["active"] is False
    url = client.post("/api/me/calendar", headers=auth(student)).json()["url"]
    path = url[url.index("/api/calendar/"):]
    feed = client.get(path)
    assert feed.status_code == 200 and feed.headers["content-type"].startswith("text/calendar")
    text = feed.text
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert "SUMMARY:◆ Proposal\\, defence (Thesis)" in text
    assert "DTSTART;VALUE=DATE:20270301" in text and "DTEND;VALUE=DATE:20270302" in text
    assert "Read Smith" in text and "Not mine" not in text
    assert "Grant deadline: Fellowship — NSF" in text and "Old" not in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    assert client.get("/api/me/calendar", headers=auth(student)).json()["last_fetched_at"]

    client.post("/api/me/calendar", headers=auth(student))
    assert client.get(path).status_code == 404
    url = client.post("/api/me/calendar", headers=auth(student)).json()["url"]
    client.delete("/api/me/calendar", headers=auth(student))
    assert client.get(url[url.index("/api/calendar/"):]).status_code == 404
    assert client.get(path, headers=auth(student)).status_code == 404


def test_ics_folding():
    long = "x" * 50 + "é" * 40
    out = career.ics([{"uid": "a", "day": "2027-01-01", "summary": long}], "h")
    lines = out.split("\r\n")
    assert all(len(line.encode()) <= 75 for line in lines)
    summary = "".join(line[1:] if line.startswith(" ") else line for line in lines
                      if line.startswith(("SUMMARY", " ")))
    assert summary == "SUMMARY:" + long


WORKS = {"group": [
    {"work-summary": [{
        "title": {"title": {"value": "Sleep spindles and memory"}},
        "external-ids": {"external-id": [
            {"external-id-type": "doi", "external-id-value": "10.1/ABC",
             "external-id-relationship": "self"},
            {"external-id-type": "issn", "external-id-value": "1234-5678",
             "external-id-relationship": "part-of"}]},
        "type": "journal-article", "publication-date": {"year": {"value": "2021"}},
        "journal-title": {"value": "Sleep"}}]},
    {"work-summary": [{
        "title": {"title": {"value": "A thesis on naps"}}, "type": "dissertation-thesis",
        "publication-date": {"year": {"value": "2019"}}}]},
    {"work-summary": []},
]}
PERSON = {"name": {"given-names": {"value": "Ada"}, "family-name": {"value": "Lovelace"}}}


def test_orcid_parse_and_normalize():
    assert orcid.normalize("https://orcid.org/0000-0002-1825-0097") == "0000-0002-1825-0097"
    assert orcid.normalize("0000-0002-1825-0098") is None
    assert orcid.normalize("0000-0002-1694-233x") == "0000-0002-1694-233X"
    entries = orcid.parse_works(WORKS)
    assert [e.title for e in entries] == ["Sleep spindles and memory", "A thesis on naps"]
    assert entries[0].doi == "10.1/abc" and entries[0].venue == "Sleep"
    assert entries[1].typed()[0] == "thesis"
    assert orcid.person_name(PERSON) == "Ada Lovelace"


def test_orcid_import_and_cv(client: TestClient, admin_token: str, tmp_path: Path,
                            monkeypatch):
    folder = tmp_path / "mine"
    folder.mkdir()
    library_id = create_library(client, admin_token, folder)
    h = auth(admin_token)
    assert client.get("/api/me/orcid", headers=h).json()["orcid"] == ""
    assert client.put("/api/me/orcid", json={"orcid": "0000-0002-1825-0098",
                      "library_id": library_id}, headers=h).status_code == 422
    assert client.post("/api/me/orcid/import", headers=h).status_code == 422
    saved = client.put("/api/me/orcid", json={"orcid": "orcid.org/0000-0002-1825-0097",
                       "library_id": library_id}, headers=h).json()
    assert saved["orcid"] == "0000-0002-1825-0097" and saved["count"] == 0

    monkeypatch.setattr(orcid, "_get_json",
                        lambda path, timeout: WORKS if path.endswith("works") else PERSON)
    job = client.post("/api/me/orcid/import", headers=h)
    report = wait_job(client, admin_token, job.json())
    assert report == {"ok": True, "total": 2, "added": 2, "duplicates": 0, "skipped": 0}
    again = wait_job(client, admin_token, client.post("/api/me/orcid/import", headers=h).json())
    assert again["added"] == 0 and again["duplicates"] == 2
    info = client.get("/api/me/orcid", headers=h).json()
    assert info["count"] == 2 and info["name"] == "Ada Lovelace" and info["imported_at"]

    cv = client.get("/api/me/cv.md?style=apa", headers=h).text
    assert cv.startswith("# Publications — Ada Lovelace")
    assert cv.index("## 2021") < cv.index("## 2019") and "Sleep spindles and memory" in cv
    bib = client.get("/api/me/cv.bib", headers=h).text
    assert "10.1/abc" in bib and "@phdthesis" in bib

    monkeypatch.setattr(orcid, "_get_json", lambda path, timeout: None)
    failed = wait_job(client, admin_token, client.post("/api/me/orcid/import", headers=h).json())
    assert failed["ok"] is False
    client.put("/api/server-settings", json={"orcid_enabled": False}, headers=h)
    assert client.post("/api/me/orcid/import", headers=h).status_code == 403
    client.delete("/api/me/orcid", headers=h)
    assert client.get("/api/me/orcid", headers=h).json()["count"] == 0
