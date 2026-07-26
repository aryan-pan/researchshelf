import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from conftest import auth, make_pdf, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member


def test_watch_config_get_set_disable(client: TestClient, admin_token: str, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)

    assert client.get(
        f"/api/libraries/{library_id}/watch", headers=auth(admin_token)
    ).json() is None

    configured = client.put(
        f"/api/libraries/{library_id}/watch",
        json={"enabled": True, "interval_minutes": 5},
        headers=auth(admin_token),
    )
    assert configured.status_code == 200, configured.text
    body = configured.json()
    assert body["enabled"] is True
    assert body["interval_minutes"] == 5
    assert body["last_scanned_at"] is None

    fetched = client.get(f"/api/libraries/{library_id}/watch", headers=auth(admin_token)).json()
    assert fetched["interval_minutes"] == 5

    # Re-PUT updates the same row rather than creating a second one.
    updated = client.put(
        f"/api/libraries/{library_id}/watch",
        json={"enabled": False, "interval_minutes": 30},
        headers=auth(admin_token),
    ).json()
    assert updated["id"] == body["id"]
    assert updated["enabled"] is False
    assert updated["interval_minutes"] == 30

    client.delete(f"/api/libraries/{library_id}/watch", headers=auth(admin_token))
    assert client.get(
        f"/api/libraries/{library_id}/watch", headers=auth(admin_token)
    ).json() is None


def test_watch_requires_owner(client: TestClient, admin_token: str, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)
    editor_token = create_member(client, admin_token, "editor@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "editor@lab.edu", "role": "editor"},
        headers=auth(admin_token),
    )
    resp = client.put(
        f"/api/libraries/{library_id}/watch",
        json={"enabled": True, "interval_minutes": 5},
        headers=auth(editor_token),
    )
    assert resp.status_code == 403


def test_watch_run_now_scans_and_records_last_run(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    client.put(
        f"/api/libraries/{library_id}/watch",
        json={"enabled": True, "interval_minutes": 60},
        headers=auth(admin_token),
    )

    make_pdf(library_dir / "paper.pdf", title="Watched Paper")
    job = client.post(f"/api/libraries/{library_id}/watch/run", headers=auth(admin_token))
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["added"] == 1

    info = client.get(f"/api/libraries/{library_id}/watch", headers=auth(admin_token)).json()
    assert info["last_scanned_at"] is not None

    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    assert len(papers) == 1

    # A second run is idempotent — the same file doesn't duplicate.
    job = client.post(f"/api/libraries/{library_id}/watch/run", headers=auth(admin_token))
    report = wait_job(client, admin_token, job.json())
    assert report["added"] == 0
    assert report["skipped"] == 1


def test_watch_run_now_without_config_is_404(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    resp = client.post(f"/api/libraries/{library_id}/watch/run", headers=auth(admin_token))
    assert resp.status_code == 404


def test_run_due_watches_respects_interval_and_ingests_new_files(
    client: TestClient, admin_token: str, library_dir: Path
):
    from researchshelf import watch as watch_module
    from researchshelf.config import Settings

    library_id = create_library(client, admin_token, library_dir)
    client.put(
        f"/api/libraries/{library_id}/watch",
        json={"enabled": True, "interval_minutes": 30},
        headers=auth(admin_token),
    )
    make_pdf(library_dir / "one.pdf", title="One")

    settings = Settings(data_dir=client.app.state.settings.data_dir, crossref_enabled=False)
    ran = watch_module.run_due_watches(client.app.state.sessionmaker, settings)
    assert ran == 1
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    assert len(papers) == 1

    # Nothing due right after a run — the interval hasn't elapsed.
    assert watch_module.run_due_watches(client.app.state.sessionmaker, settings) == 0

    # A disabled watch never runs, even with an elapsed interval.
    from researchshelf.models import LibraryWatch

    db = client.app.state.sessionmaker()
    try:
        watch_row = db.query(LibraryWatch).filter_by(library_id=library_id).one()
        watch_row.enabled = False
        watch_row.last_scanned_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    finally:
        db.close()
    assert watch_module.run_due_watches(client.app.state.sessionmaker, settings) == 0


def test_watch_scheduler_failure_records_error_not_raises(
    client: TestClient, admin_token: str, library_dir: Path
):
    import shutil

    from researchshelf import watch as watch_module
    from researchshelf.config import Settings
    from researchshelf.models import Library, LibraryWatch

    library_id = create_library(client, admin_token, library_dir)
    client.put(
        f"/api/libraries/{library_id}/watch",
        json={"enabled": True, "interval_minutes": 5},
        headers=auth(admin_token),
    )
    shutil.rmtree(library_dir)

    db = client.app.state.sessionmaker()
    try:
        watch_row = db.query(LibraryWatch).filter_by(library_id=library_id).one()
        library = db.get(Library, library_id)
        settings = Settings(data_dir=client.app.state.settings.data_dir, crossref_enabled=False)
        report = watch_module.run_watch(db, watch_row, library, settings)
        assert "error" in report
        db.refresh(watch_row)
        assert watch_row.last_scanned_at is not None
        assert json.loads(watch_row.last_report) == report
    finally:
        db.close()
