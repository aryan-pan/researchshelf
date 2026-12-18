from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_member


def test_project_tools(client: TestClient, admin_token: str):
    h = auth(admin_token)
    pid = client.post("/api/projects", json={"name": "Thesis"}, headers=h).json()["id"]
    url = f"/api/projects/{pid}/tools"

    # A new project starts small.
    tools = client.get(url, headers=h).json()
    assert tools["enabled"] == ["graph", "write"] and tools["in_use"] == []
    assert [t["id"] for t in tools["templates"]] == [
        "basic", "literature", "systematic", "everything"]
    assert {t["id"] for t in tools["tools"]} >= {"review", "matrix", "meta", "rob"}

    # Fields that run systematic reviews start with those tools.
    client.put(f"/api/projects/{pid}/domain", json={"domain": "biomedical"}, headers=h)
    assert client.get(url, headers=h).json()["enabled"] == ["graph", "write", "matrix", "review"]

    saved = client.put(url, json={"enabled": ["notebook", "graph", "nonsense"]}, headers=h).json()
    assert saved["enabled"] == ["graph", "notebook"]
    assert client.put(url, json={"enabled": []}, headers=h).json()["enabled"] == []

    # A tool that holds something stays visible though switched off.
    client.post(f"/api/projects/{pid}/meta-analyses", json={"name": "Sleep"}, headers=h)
    client.post("/api/notebook", json={"title": "Day 1", "body_md": "x", "project_id": pid},
                headers=h)
    assert client.get(url, headers=h).json()["in_use"] == ["notebook", "meta"]

    viewer = create_member(client, admin_token, "vic@lab.edu")
    outsider = create_member(client, admin_token, "out@lab.edu")
    client.put(f"/api/projects/{pid}/members", json={"email": "vic@lab.edu", "role": "viewer"},
               headers=h)
    assert client.get(url, headers=auth(viewer)).status_code == 200
    assert client.put(url, json={"enabled": ["graph"]}, headers=auth(viewer)).status_code == 403
    assert client.get(url, headers=auth(outsider)).status_code == 404

    assert client.delete(f"/api/projects/{pid}", headers=h).status_code == 204
    from researchshelf.models import ProjectTools
    with client.app.state.sessionmaker() as db:
        assert db.query(ProjectTools).count() == 0
