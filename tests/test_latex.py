from pathlib import Path

import pytest
from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_gaps import seed

from researchshelf.latex import detect_engine

needs_engine = pytest.mark.skipif(
    detect_engine() is None, reason="no LaTeX engine installed"
)


def test_manuscript_crud_and_citekeys(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed(client, admin_token, library_dir)
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Attention Survey"}, headers=auth(admin_token)
    ).json()
    assert "\\bibliography{references}" in manuscript["content"]
    assert manuscript["has_pdf"] is False

    keys = client.get("/api/manuscripts/citekeys", headers=auth(admin_token)).json()
    assert "vaswani2017attention" in keys.values()
    bib = client.get("/api/manuscripts/bibliography.bib", headers=auth(admin_token)).text
    assert "@article{vaswani2017attention," in bib

    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"name": "Renamed", "content": "x"},
        headers=auth(admin_token),
    )
    listed = client.get("/api/manuscripts", headers=auth(admin_token)).json()
    assert [m["name"] for m in listed] == ["Renamed"]
    client.delete(f"/api/manuscripts/{manuscript['id']}", headers=auth(admin_token))
    assert client.get("/api/manuscripts", headers=auth(admin_token)).json() == []


def test_compile_without_engine_is_friendly(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf.routers import manuscripts as router_module

    manuscript = client.post(
        "/api/manuscripts", json={"name": "M"}, headers=auth(admin_token)
    ).json()
    monkeypatch.setattr(router_module, "detect_engine", lambda: None)
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    )
    assert resp.status_code == 422
    assert "tectonic" in resp.json()["detail"]


@needs_engine
def test_real_compile_with_citation(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed(client, admin_token, library_dir)
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Cited"}, headers=auth(admin_token)
    ).json()
    content = manuscript["content"].replace(
        "\\section{Introduction}",
        "\\section{Introduction}\nTransformers~\\cite{vaswani2017attention} changed everything.",
    )
    client.patch(
        f"/api/manuscripts/{manuscript['id']}", json={"content": content},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    )
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json(), timeout=120)
    assert report["ok"] is True, report["log_tail"]

    pdf = client.get(f"/api/manuscripts/{manuscript['id']}/pdf", headers=auth(admin_token))
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")
    detail = client.get(
        f"/api/manuscripts/{manuscript['id']}", headers=auth(admin_token)
    ).json()
    assert detail["has_pdf"] is True
    assert detail["compiled_at"] is not None


def test_project_file_crud_and_guards(client: TestClient, admin_token: str):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Files"}, headers=auth(admin_token)
    ).json()
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/files",
        files=[("files", ("../evil.sty", b"\\evil", "text/plain")),
               ("files", ("fig one.png", b"pngbytes", "image/png"))],
        headers=auth(admin_token),
    )
    assert resp.status_code == 200
    names = [f["name"] for f in resp.json()]
    assert names == ["evil.sty", "fig one.png"]  # traversal stripped

    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/files",
        files=[("files", ("main.tex", b"x", "text/plain"))],
        headers=auth(admin_token),
    )
    assert resp.status_code == 422

    # Rename: happy path, main.tex guard, and collision.
    renamed = client.patch(
        f"/api/manuscripts/{manuscript['id']}/files/evil.sty",
        json={"new_name": "styles.sty"},
        headers=auth(admin_token),
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "styles.sty"

    blocked = client.patch(
        f"/api/manuscripts/{manuscript['id']}/files/styles.sty",
        json={"new_name": "main.tex"},
        headers=auth(admin_token),
    )
    assert blocked.status_code == 422

    collision = client.patch(
        f"/api/manuscripts/{manuscript['id']}/files/styles.sty",
        json={"new_name": "fig one.png"},
        headers=auth(admin_token),
    )
    assert collision.status_code == 409

    client.delete(
        f"/api/manuscripts/{manuscript['id']}/files/styles.sty", headers=auth(admin_token)
    )
    remaining = client.get(
        f"/api/manuscripts/{manuscript['id']}/files", headers=auth(admin_token)
    ).json()
    assert [f["name"] for f in remaining] == ["fig one.png"]


@needs_engine
def test_compile_uses_uploaded_sty_and_custom_bib(
    client: TestClient, admin_token: str
):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Extended"}, headers=auth(admin_token)
    ).json()
    client.post(
        f"/api/manuscripts/{manuscript['id']}/files",
        files=[
            ("files", ("shelfstyle.sty", b"\\newcommand{\\shelfword}{extensions work}",
                       "text/plain")),
            ("files", ("references.bib",
                       b"@article{custombib2026, title={Custom Bib Entry}, "
                       b"author={A. Author}, year={2026}}", "text/plain")),
        ],
        headers=auth(admin_token),
    )
    content = (
        "\\documentclass{article}\\usepackage{shelfstyle}\\usepackage{natbib}"
        "\\begin{document}\\shelfword~\\cite{custombib2026}"
        "\\bibliographystyle{plainnat}\\bibliography{references}\\end{document}"
    )
    client.patch(
        f"/api/manuscripts/{manuscript['id']}", json={"content": content},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    ).json()
    report = wait_job(client, admin_token, job, timeout=120)
    assert report["ok"] is True, report["log_tail"]
    assert report["missing_files"] == []


@needs_engine
def test_missing_package_is_reported(client: TestClient, admin_token: str):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Missing"}, headers=auth(admin_token)
    ).json()
    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"content": "\\documentclass{article}\\usepackage{definitelynotreal}"
                         "\\begin{document}x\\end{document}"},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    ).json()
    report = wait_job(client, admin_token, job, timeout=120)
    assert report["ok"] is False
    assert "definitelynotreal.sty" in report["missing_files"]


@needs_engine
def test_broken_tex_reports_log_not_failure(client: TestClient, admin_token: str):
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Broken"}, headers=auth(admin_token)
    ).json()
    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"content": "\\documentclass{article}\\begin{document}\\undefinedmacro\\end{document}"},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token)
    ).json()
    report = wait_job(client, admin_token, job, timeout=120)
    assert report["ok"] is False
    assert "undefinedmacro" in report["log_tail"].lower()
    log = client.get(
        f"/api/manuscripts/{manuscript['id']}/log", headers=auth(admin_token)
    )
    assert log.status_code == 200
