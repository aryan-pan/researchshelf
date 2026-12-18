from pathlib import Path

from conftest import auth, make_pdf, scan
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def test_home_summary(client: TestClient, admin_token: str, tmp_path: Path):
    folder = tmp_path / "lib"
    folder.mkdir()
    for n in range(3):
        make_pdf(folder / f"p{n}.pdf", title=f"Paper {n}")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    h = auth(admin_token)
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=h).json()
    by_title = {p["title"]: p["id"] for p in papers}
    client.put(f"/api/papers/{by_title['Paper 0']}/reading-state",
               json={"status": "read", "page": 1}, headers=h)
    client.put(f"/api/papers/{by_title['Paper 1']}/reading-state",
               json={"status": "reading", "page": 2}, headers=h)

    home = client.get("/api/me/home", headers=h).json()
    assert (home["papers"], home["reading"], home["read"], home["read_this_week"]) == (3, 1, 1, 1)
    assert {p["title"] for p in home["recent"]} == set(by_title)
    assert home["recent"][0]["has_file"] is True

    # Someone outside the library sees none of it.
    other = create_member(client, admin_token, "out@lab.edu")
    empty = client.get("/api/me/home", headers=auth(other)).json()
    assert empty["papers"] == 0 and empty["recent"] == [] and empty["read"] == 0
    assert client.get("/api/me/home").status_code == 401
