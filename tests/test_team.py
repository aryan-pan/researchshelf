from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def _project(client, admin_token):
    project = client.post("/api/projects", json={"name": "Thesis"},
                          headers=auth(admin_token)).json()
    student = create_member(client, admin_token, "sam@lab.edu")
    viewer = create_member(client, admin_token, "vic@lab.edu")
    outsider = create_member(client, admin_token, "out@lab.edu")
    for email, role in (("sam@lab.edu", "editor"), ("vic@lab.edu", "viewer")):
        client.put(f"/api/projects/{project['id']}/members",
                   json={"email": email, "role": role}, headers=auth(admin_token))
    return project, student, viewer, outsider


def _uid(client, token):
    return client.get("/api/me", headers=auth(token)).json()["id"]


def _notes(client, token):
    return [n["title"] for n in client.get("/api/me/notifications", headers=auth(token)).json()["items"]]


def test_tasks(client: TestClient, admin_token: str, tmp_path: Path):
    project, student, viewer, outsider = _project(client, admin_token)
    pid = project["id"]
    assert client.get(f"/api/projects/{pid}/team", headers=auth(viewer)).json()["counts"] == {
        "tasks": 0, "milestones": 0, "sessions": 0, "wiki": 0, "meta": 0, "rob": 0,
        "grants": 0}
    assert client.get(f"/api/projects/{pid}/tasks", headers=auth(outsider)).status_code == 404

    folder = tmp_path / "lib"
    folder.mkdir()
    make_pdf(folder / "p.pdf", title="Private Paper")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    [paper] = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()

    viewer_id = _uid(client, viewer)
    assert client.post(f"/api/projects/{pid}/tasks", json={"title": "x"},
                       headers=auth(viewer)).status_code == 403
    assert client.post(f"/api/projects/{pid}/tasks",
                       json={"title": "x", "assignee_id": _uid(client, outsider)},
                       headers=auth(admin_token)).status_code == 422
    assert client.post(f"/api/projects/{pid}/tasks", json={"title": "x", "due": "soon"},
                       headers=auth(admin_token)).status_code == 422
    task = client.post(f"/api/projects/{pid}/tasks", json={
        "title": "Rerun the baseline", "assignee_id": viewer_id, "due": "2026-12-20",
        "paper_id": paper["id"],
    }, headers=auth(admin_token)).json()
    assert task["assignee_name"] and task["paper"]["title"] == "Private Paper"
    assert "Task for you: Rerun the baseline" in _notes(client, viewer)

    # The viewer can't read the paper's library, so its title is withheld.
    [seen] = client.get(f"/api/projects/{pid}/tasks", headers=auth(viewer)).json()
    assert seen["paper"] is None
    # The assignee may move their own task, but not edit it.
    assert client.patch(f"/api/project-tasks/{task['id']}", json={"status": "doing"},
                        headers=auth(viewer)).json()["status"] == "doing"
    assert client.patch(f"/api/project-tasks/{task['id']}", json={"title": "y"},
                        headers=auth(viewer)).status_code == 403
    assert client.patch(f"/api/project-tasks/{task['id']}", json={"status": "done", "due": ""},
                        headers=auth(student)).json()["due"] == ""
    assert client.get(f"/api/projects/{pid}/team",
                      headers=auth(student)).json()["counts"]["tasks"] == 1
    assert client.delete(f"/api/project-tasks/{task['id']}",
                         headers=auth(student)).status_code == 204


def test_milestones_sign_off(client: TestClient, admin_token: str):
    project, student, viewer, _ = _project(client, admin_token)
    pid = project["id"]
    student_id = _uid(client, student)
    m = client.post(f"/api/projects/{pid}/milestones", json={
        "title": "Chapter 2 draft", "due": "2027-01-15", "owner_id": student_id,
    }, headers=auth(student)).json()
    assert m["status"] == "planned" and m["owner_name"]

    # The owner submits; project owners are asked to sign off.
    assert client.post(f"/api/project-milestones/{m['id']}/submit",
                       headers=auth(viewer)).status_code == 403
    assert client.post(f"/api/project-milestones/{m['id']}/submit",
                       headers=auth(student)).json()["status"] == "submitted"
    assert "Ready for sign-off: Chapter 2 draft" in _notes(client, admin_token)
    [listed] = client.get(f"/api/projects/{pid}/milestones", headers=auth(student)).json()
    assert listed["can_decide"] is False
    assert client.post(f"/api/project-milestones/{m['id']}/decision", json={"approve": True},
                       headers=auth(student)).status_code == 403
    assert client.post(f"/api/project-milestones/{m['id']}/decision", json={"approve": False},
                       headers=auth(admin_token)).status_code == 422
    sent_back = client.post(f"/api/project-milestones/{m['id']}/decision",
                            json={"approve": False, "feedback": "Tighten section 2.3"},
                            headers=auth(admin_token)).json()
    assert sent_back["status"] == "changes" and sent_back["decided_by_name"]
    assert "Changes requested: Chapter 2 draft" in _notes(client, student)

    # A named reviewer decides instead of the owners.
    viewer_id = _uid(client, viewer)
    client.patch(f"/api/project-milestones/{m['id']}", json={"reviewer_id": viewer_id},
                 headers=auth(admin_token))
    client.post(f"/api/project-milestones/{m['id']}/submit", headers=auth(student))
    assert "Ready for sign-off: Chapter 2 draft" in _notes(client, viewer)
    done = client.post(f"/api/project-milestones/{m['id']}/decision", json={"approve": True},
                       headers=auth(viewer)).json()
    assert done["status"] == "approved" and "Signed off: Chapter 2 draft" in _notes(client, student)


def test_reading_group_and_wiki(client: TestClient, admin_token: str):
    project, student, viewer, outsider = _project(client, admin_token)
    pid = project["id"]
    session = client.post(f"/api/projects/{pid}/sessions", json={
        "starts_at": "2026-12-10T15:00:00+01:00", "title": "Attention, revisited",
        "place": "Room 4 / video link", "presenter_id": _uid(client, student),
    }, headers=auth(admin_token)).json()
    assert session["starts_at"].startswith("2026-12-10T14:00")
    assert "Reading group: Attention, revisited" in _notes(client, viewer)
    going = client.put(f"/api/reading-sessions/{session['id']}/rsvp", json={"answer": "going"},
                       headers=auth(viewer)).json()
    assert going["my_answer"] == "going" and len(going["going"]) == 1
    assert client.put(f"/api/reading-sessions/{session['id']}/rsvp", json={"answer": "going"},
                      headers=auth(outsider)).status_code == 404
    assert client.patch(f"/api/reading-sessions/{session['id']}",
                        json={"takeaways": "Scaling matters."},
                        headers=auth(student)).json()["takeaways"] == "Scaling matters."

    page = client.post(f"/api/projects/{pid}/wiki", json={
        "title": "Start here", "body_md": "Read [the paper](/papers/1) first.", "pinned": True,
    }, headers=auth(admin_token)).json()
    assert page["slug"] == "start-here"
    again = client.post(f"/api/projects/{pid}/wiki", json={"title": "Start here"},
                        headers=auth(student)).json()
    assert again["slug"] == "start-here-2"
    assert client.put(f"/api/projects/{pid}/wiki/start-here", json={"title": "x"},
                      headers=auth(viewer)).status_code == 403
    client.put(f"/api/projects/{pid}/wiki/start-here",
               json={"title": "Start here", "body_md": "New text"}, headers=auth(student))
    history = client.get(f"/api/projects/{pid}/wiki/start-here/history",
                         headers=auth(viewer)).json()
    assert [h["body_md"] for h in history] == ["Read [the paper](/papers/1) first."]
    pages = client.get(f"/api/projects/{pid}/wiki", headers=auth(viewer)).json()
    assert pages[0]["slug"] == "start-here" and pages[0]["pinned"]
    counts = client.get(f"/api/projects/{pid}/team", headers=auth(viewer)).json()["counts"]
    assert counts == {"tasks": 0, "milestones": 0, "sessions": 1, "wiki": 2, "meta": 0, "rob": 0,
                      "grants": 0}

    # Deleting the project takes the team tools with it.
    assert client.delete(f"/api/projects/{pid}", headers=auth(admin_token)).status_code == 204
    other = client.post("/api/projects", json={"name": "Next"}, headers=auth(admin_token)).json()
    assert client.get(f"/api/projects/{other['id']}/team",
                      headers=auth(admin_token)).json()["counts"]["wiki"] == 0


def test_deleting_a_paper_keeps_tasks_and_sessions_unlinked(
    client: TestClient, admin_token: str, tmp_path: Path
):
    project, *_ = _project(client, admin_token)
    pid = project["id"]
    folder = tmp_path / "lib"
    folder.mkdir()
    make_pdf(folder / "p.pdf", title="Discussed Paper")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    [paper] = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    task = client.post(f"/api/projects/{pid}/tasks", json={
        "title": "Summarize it", "paper_id": paper["id"]}, headers=auth(admin_token)).json()
    assert task["paper"]["title"] == "Discussed Paper"

    assert client.delete(f"/api/papers/{paper['id']}", headers=auth(admin_token)).status_code == 204
    [kept] = client.get(f"/api/projects/{pid}/tasks", headers=auth(admin_token)).json()
    assert kept["title"] == "Summarize it" and kept["paper"] is None


def test_nobody_signs_off_their_own_milestone(client: TestClient, admin_token: str):
    project, student, *_ = _project(client, admin_token)
    pid = project["id"]
    student_id = _uid(client, student)
    # Naming yourself as your own reviewer is refused, on create and on edit.
    assert client.post(f"/api/projects/{pid}/milestones", json={
        "title": "Proposal", "reviewer_id": student_id}, headers=auth(student)).status_code == 422
    m = client.post(f"/api/projects/{pid}/milestones", json={"title": "Proposal"},
                    headers=auth(student)).json()
    assert m["owner_id"] == student_id
    assert client.patch(f"/api/project-milestones/{m['id']}", json={"reviewer_id": student_id},
                        headers=auth(student)).status_code == 422
    # A project owner who owns the milestone can't decide it either.
    mine = client.post(f"/api/projects/{pid}/milestones", json={"title": "Grant report"},
                       headers=auth(admin_token)).json()
    client.post(f"/api/project-milestones/{mine['id']}/submit", headers=auth(admin_token))
    assert client.post(f"/api/project-milestones/{mine['id']}/decision", json={"approve": True},
                       headers=auth(admin_token)).status_code == 403


def test_session_notification_does_not_name_a_paper_members_cannot_open(
    client: TestClient, admin_token: str, tmp_path: Path
):
    project, _, viewer, _ = _project(client, admin_token)
    pid = project["id"]
    folder = tmp_path / "lib"
    folder.mkdir()
    make_pdf(folder / "p.pdf", title="Unpublished Private Result")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    [paper] = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    client.post(f"/api/projects/{pid}/sessions", json={
        "starts_at": "2026-12-10T15:00:00Z", "paper_id": paper["id"]}, headers=auth(admin_token))
    notes = _notes(client, viewer)
    assert any(n.startswith("Reading group:") for n in notes)
    assert not any("Unpublished Private Result" in n for n in notes)


def test_a_solo_project_owner_signs_off_their_own_milestone(client: TestClient, admin_token: str):
    project = client.post("/api/projects", json={"name": "Solo thesis"},
                          headers=auth(admin_token)).json()
    m = client.post(f"/api/projects/{project['id']}/milestones", json={"title": "Chapter 1"},
                    headers=auth(admin_token)).json()
    client.post(f"/api/project-milestones/{m['id']}/submit", headers=auth(admin_token))
    [listed] = client.get(f"/api/projects/{project['id']}/milestones",
                          headers=auth(admin_token)).json()
    assert listed["can_decide"] is True
    done = client.post(f"/api/project-milestones/{m['id']}/decision", json={"approve": True},
                       headers=auth(admin_token))
    assert done.status_code == 200 and done.json()["status"] == "approved"
