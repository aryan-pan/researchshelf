import hashlib
import io
import tarfile

from conftest import auth, wait_job
from fastapi.testclient import TestClient

from researchshelf import latex, texinstall


def _archive(program: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("tectonic")
        info.size = len(program)
        tar.addfile(info, io.BytesIO(program))
    return buffer.getvalue()


def _offer(monkeypatch, archive: bytes, sha256: str | None = None):
    monkeypatch.setattr(texinstall, "_platform", lambda: ("linux", "x86_64"))
    digest = sha256 or hashlib.sha256(archive).hexdigest()
    monkeypatch.setitem(texinstall._BUILDS, ("linux", "x86_64"), ("x86_64-test", digest))
    asked = []
    monkeypatch.setattr(texinstall, "_download", lambda url: asked.append(url) or archive)
    return asked


def test_admin_installs_tectonic_and_compiles_find_it(
    client: TestClient, admin_token: str, monkeypatch
):
    monkeypatch.setattr(latex.shutil, "which", {"bwrap": "/usr/bin/bwrap"}.get)
    asked = _offer(monkeypatch, _archive(b"#!/bin/sh\n"))
    ms = client.post("/api/manuscripts", json={"name": "Draft"}, headers=auth(admin_token)).json()
    assert ms["engine"] is None and ms["engine_installable"] is True

    job = client.post("/api/admin/latex-engine", headers=auth(admin_token))
    assert job.status_code == 202, job.text
    assert wait_job(client, admin_token, job.json()) == {
        "installed": True, "version": texinstall.VERSION,
    }
    assert asked == [
        "https://github.com/tectonic-typesetting/tectonic/releases/download/"
        f"tectonic%40{texinstall.VERSION}/tectonic-{texinstall.VERSION}-x86_64-test.tar.gz"
    ]
    assert latex.tectonic_binary() == texinstall.installed()
    detail = client.get(f"/api/manuscripts/{ms['id']}", headers=auth(admin_token)).json()
    assert detail["engine"] == "tectonic" and detail["engine_installable"] is False


def test_a_wrong_checksum_installs_nothing(client: TestClient, admin_token: str, monkeypatch):
    _offer(monkeypatch, _archive(b"tampered"), sha256="0" * 64)
    job = client.post("/api/admin/latex-engine", headers=auth(admin_token)).json()
    report = wait_job(client, admin_token, job)
    assert report["installed"] is False and "checksum" in report["error"]
    assert texinstall.installed() is None


def test_only_admins_install(client: TestClient, admin_token: str):
    from test_api import create_member

    member = create_member(client, admin_token, "ed@example.com")
    assert client.post("/api/admin/latex-engine", headers=auth(member)).status_code == 403
