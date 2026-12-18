from pathlib import Path

from conftest import auth
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def test_default_library(client: TestClient, admin_token: str, tmp_path: Path):
    member = create_member(client, admin_token, "ada@lab.edu")
    h = auth(member)
    assert client.get("/api/libraries", headers=h).json() == []

    # Someone with no library gets one, in a folder the server manages.
    made = client.post("/api/libraries/default", headers=h).json()
    assert made["name"] == "My papers" and made["my_role"] == "owner"
    data_dir = Path(client.app.state.settings.data_dir)
    assert Path(made["folder_path"]).is_relative_to(data_dir / "libraries")
    assert client.post("/api/libraries/default", headers=h).json()["id"] == made["id"]
    assert len(client.get("/api/libraries", headers=h).json()) == 1

    # A library they can only read isn't where their papers go.
    folder = tmp_path / "lab"
    folder.mkdir()
    lab = create_library(client, admin_token, folder)
    reader = create_member(client, admin_token, "ben@lab.edu")
    client.post(f"/api/libraries/{lab}/members", json={"email": "ben@lab.edu", "role": "viewer"},
                headers=auth(admin_token))
    own = client.post("/api/libraries/default", headers=auth(reader)).json()
    assert own["id"] != lab and own["my_role"] == "owner"

    # One they can add to is used as it is.
    assert client.post("/api/libraries/default", headers=auth(admin_token)).json()["id"] == lab
    assert client.post("/api/libraries/default").status_code == 401
