from pathlib import Path

import pytest
from conftest import auth, make_pdf, make_text_pdf, wait_job
from fastapi.testclient import TestClient
from test_api import create_library

from researchshelf import ocr

needs_ocr = pytest.mark.skipif(
    not ocr.ocr_available()[0], reason="tesseract/poppler (or the ocr extra) not installed"
)


def test_ocr_unavailable_is_a_friendly_422_not_a_crash(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    monkeypatch.setattr(ocr, "ocr_available", lambda: (False, "install tesseract, please"))
    library_id = create_library(client, admin_token, library_dir)
    make_pdf(library_dir / "scanned.pdf", title="Scanned Paper")
    from conftest import scan

    scan(client, admin_token, library_id)
    paper_id = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]["id"]

    resp = client.post(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token))
    assert resp.status_code == 422
    assert "install tesseract" in resp.json()["detail"]

    status = client.get(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token)).json()
    assert status["available"] is False
    assert status["reason"] == "install tesseract, please"
    assert status["ocr"] is None


def test_ocr_status_reflects_extractable_text(
    client: TestClient, admin_token: str, library_dir: Path
):
    from conftest import scan

    library_id = create_library(client, admin_token, library_dir)
    make_text_pdf(library_dir / "digital.pdf", "Born Digital", "This paper has real text. " * 20)
    scan(client, admin_token, library_id)
    paper_id = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]["id"]

    status = client.get(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token)).json()
    assert status["has_text"] is True
    assert status["ocr"] is None


def test_ocr_no_pdf_is_422(client: TestClient, admin_token: str, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)
    paper = client.post(
        f"/api/libraries/{library_id}/papers",
        json={"title": "Fileless"},
        headers=auth(admin_token),
    ).json()
    resp = client.post(f"/api/papers/{paper['id']}/ocr", headers=auth(admin_token))
    assert resp.status_code == 422


def test_run_ocr_stores_text_indexes_and_cleans_up(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    """Exercises the OCR pipeline (storage, FTS indexing, deletion) without
    needing tesseract installed, by stubbing the actual recognition call."""
    from conftest import scan

    monkeypatch.setattr(ocr, "_ocr_pdf_text", lambda pdf_path, **_: "Recognized scanned text " * 10)
    monkeypatch.setattr(ocr, "ocr_available", lambda: (True, ""))

    library_id = create_library(client, admin_token, library_dir)
    make_pdf(library_dir / "scanned.pdf", title="Scanned Paper")
    scan(client, admin_token, library_id)
    paper_id = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]["id"]

    before = client.get(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token)).json()
    assert before["has_text"] is False

    job = client.post(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token))
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["char_count"] > 0

    data_dir = client.app.state.settings.data_dir
    sidecar = data_dir / "ocr" / f"paper-{paper_id}.txt"
    assert sidecar.is_file()
    assert "Recognized scanned text" in sidecar.read_text()

    after = client.get(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token)).json()
    assert after["has_text"] is True
    assert after["ocr"]["char_count"] == report["char_count"]

    hits = client.get(
        f"/api/libraries/{library_id}/papers?q=Recognized", headers=auth(admin_token)
    ).json()
    assert any(p["id"] == paper_id for p in hits)

    client.delete(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token))
    assert not sidecar.is_file()
    status = client.get(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token)).json()
    assert status["ocr"] is None
    assert status["has_text"] is False


def test_run_ocr_no_readable_text_fails_the_job_with_a_clear_message(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    from conftest import scan

    monkeypatch.setattr(ocr, "_ocr_pdf_text", lambda pdf_path, **_: "")
    monkeypatch.setattr(ocr, "ocr_available", lambda: (True, ""))

    library_id = create_library(client, admin_token, library_dir)
    make_pdf(library_dir / "blank.pdf", title="Blank Scan")
    scan(client, admin_token, library_id)
    paper_id = client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)
    ).json()[0]["id"]

    job = client.post(f"/api/papers/{paper_id}/ocr", headers=auth(admin_token)).json()
    current = None
    import time

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        current = client.get(f"/api/jobs/{job['id']}", headers=auth(admin_token)).json()
        if current["status"] != "running":
            break
        time.sleep(0.05)
    assert current["status"] == "failed"
    assert "no readable text" in current["error"]


def test_library_ocr_job_processes_only_textless_papers(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    from conftest import scan

    monkeypatch.setattr(ocr, "_ocr_pdf_text", lambda pdf_path, **_: "Recognized text " * 10)
    monkeypatch.setattr(ocr, "ocr_available", lambda: (True, ""))

    library_id = create_library(client, admin_token, library_dir)
    make_text_pdf(library_dir / "digital.pdf", "Digital", "Real extractable text here. " * 20)
    make_pdf(library_dir / "scan1.pdf", title="Scan One")
    make_pdf(library_dir / "scan2.pdf", title="Scan Two")
    scan(client, admin_token, library_id)

    job = client.post(f"/api/libraries/{library_id}/ocr", headers=auth(admin_token))
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["processed"] == 2
    assert report["skipped"] == 1
    assert report["errors"] == []


def test_library_ocr_unavailable_is_422_not_a_crash(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    monkeypatch.setattr(ocr, "ocr_available", lambda: (False, "no ocr for you"))
    library_id = create_library(client, admin_token, library_dir)
    resp = client.post(f"/api/libraries/{library_id}/ocr", headers=auth(admin_token))
    assert resp.status_code == 422
    assert resp.json()["detail"] == "no ocr for you"


@needs_ocr
def test_ocr_availability_check_runs_for_real():
    available, reason = ocr.ocr_available()
    assert available is True
    assert reason == ""
