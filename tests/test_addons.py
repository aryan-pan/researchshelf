import hashlib
import io
import json
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_member

from researchshelf import addons, ocr, tts


def _setup_item(client: TestClient, token: str, key: str) -> dict:
    items = client.get("/api/setup-status", headers=auth(token)).json()["items"]
    return next(item for item in items if item["key"] == key)


def _fake_package(target: Path, module: str, source: str) -> None:
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{module}.py").write_text(source, encoding="utf-8")


@pytest.fixture(autouse=True)
def forget_installed_packages():
    """Packages a test installs must not outlive it."""
    path, modules = list(sys.path), set(sys.modules)
    yield
    sys.path[:] = path
    for name in set(sys.modules) - modules:
        sys.modules.pop(name, None)


KOKORO_ONNX = '''
import numpy as np
class Kokoro:
    @classmethod
    def from_session(cls, session, voices):
        assert session == ("session", "cpu") and open(voices, "rb").read() == b"voices"
        return cls()
    def create(self, text, voice, speed, lang):
        assert lang == "en-us"
        return np.zeros(2400, dtype=np.float32), 24000
'''


def test_kokoro_installs_narrates_and_is_switched_on(
    client: TestClient, admin_token: str, monkeypatch
):
    item = _setup_item(client, admin_token, "tts")
    assert item["install"] == "kokoro" and "500 MB" in item["install_note"]

    payloads = {"kokoro-v1.0.onnx": b"model", "voices-v1.0.bin": b"voices"}
    monkeypatch.setattr(addons, "ADDONS", {**addons.ADDONS, "kokoro": addons.Addon(
        "kokoro", "Kokoro narration", "about 500 MB",
        packages=("kokoro-onnx==0",), modules=("kokoro_onnx",),
        files=tuple((name, f"https://example.test/{name}", hashlib.sha256(data).hexdigest())
                    for name, data in payloads.items()),
    )})
    installs = []
    monkeypatch.setattr(addons, "nvidia_gpu", lambda: True)

    def pip(packages, target):
        installs.append(packages)
        _fake_package(target, "kokoro_onnx", KOKORO_ONNX)

    monkeypatch.setattr(addons, "_pip", pip)

    def fetch(url, dest, progress=None):
        data = payloads[url.rsplit("/", 1)[-1]]
        dest.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(addons, "_fetch", fetch)
    job = client.post("/api/admin/addons/kokoro", headers=auth(admin_token))
    assert job.status_code == 202, job.text
    assert wait_job(client, admin_token, job.json()) == {"installed": True}

    assert tts.kokoro_engine() == "onnx"
    assert installs == [("kokoro-onnx==0",), addons.GPU_RUNTIME]
    conf = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert conf["tts_provider"] == "kokoro"
    item = _setup_item(client, admin_token, "tts")
    assert item["ready"] is True and item["install"] is None

    monkeypatch.setattr(tts.importlib.util, "find_spec",
                        lambda name: None if name in ("kokoro", "lameenc") else object())
    monkeypatch.setattr(tts, "_kokoro_session", lambda model, device: ("session", device))
    content, ext = tts.synthesize(
        ["Hello there."], {"tts_provider": "kokoro", "tts_kokoro_device": "cpu"}
    )
    assert ext == "wav"
    with wave.open(io.BytesIO(content)) as wav:
        assert wav.getframerate() == 24000 and wav.getnframes() == 2400


def test_a_bad_download_installs_nothing(client: TestClient, admin_token: str, monkeypatch):
    monkeypatch.setattr(
        addons, "_pip", lambda packages, target: _fake_package(target, "kokoro_onnx", "")
    )

    def fetch(url, dest, progress=None):
        dest.write_bytes(b"something else")
        return "0" * 64

    monkeypatch.setattr(addons, "_fetch", fetch)
    job = client.post("/api/admin/addons/kokoro", headers=auth(admin_token)).json()
    report = wait_job(client, admin_token, job)
    assert report["installed"] is False and "checksum" in report["error"]
    assert tts.kokoro_engine() is None
    assert not list(addons.files_dir("kokoro").glob("*"))
    assert client.get("/api/server-settings",
                      headers=auth(admin_token)).json()["tts_provider"] == ""


def test_ocr_installs_and_reads_pages(client: TestClient, admin_token: str, monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    assert _setup_item(client, admin_token, "ocr")["install"] == "ocr"

    def pip(packages, target):
        _fake_package(target, "onnxruntime", "")
        _fake_package(target, "rapidocr", (
            "class _Out:\n    txts = ('A scanned line', 'and another')\n"
            "class RapidOCR:\n    def __call__(self, image):\n        return _Out()\n"
        ))
        _fake_package(target, "pypdfium2", (
            "class _Page:\n    def render(self, scale):\n        return self\n"
            "    def to_numpy(self):\n        return 'pixels'\n"
            "class PdfDocument(list):\n    def __init__(self, path):\n"
            "        super().__init__([_Page(), _Page(), _Page()])\n"
            "    def close(self):\n        pass\n"
        ))

    monkeypatch.setattr(addons, "_pip", pip)
    job = client.post("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert wait_job(client, admin_token, job) == {"installed": True}
    assert ocr.engine() == "rapidocr"
    assert ocr.ocr_available() == (True, "")
    text = ocr._ocr_pdf_text(Path("scan.pdf"), max_pages=2)
    assert text.count("A scanned line") == 2
    assert _setup_item(client, admin_token, "ocr")["ready"] is True


def test_grobid_starts_in_docker_and_is_configured(
    client: TestClient, admin_token: str, monkeypatch
):
    monkeypatch.setattr(addons, "docker_available", lambda: False)
    assert _setup_item(client, admin_token, "grobid")["install"] is None
    assert client.post("/api/admin/addons/grobid", headers=auth(admin_token)).status_code == 404

    monkeypatch.setattr(addons, "docker_available", lambda: True)
    assert _setup_item(client, admin_token, "grobid")["install"] == "grobid"
    calls = []

    def docker(args, timeout=1800):
        calls.append(args)
        return subprocess.CompletedProcess(args, 1 if args[0] == "start" else 0, "", "")

    monkeypatch.setattr(addons, "_docker", docker)
    job = client.post("/api/admin/addons/grobid", headers=auth(admin_token)).json()
    assert wait_job(client, admin_token, job) == {"installed": True}
    assert calls[0] == ["start", addons.GROBID_CONTAINER]
    assert calls[1][:2] == ["run", "-d"] and "127.0.0.1:8070:8070" in calls[1]
    conf = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert conf["grobid_url"] == addons.GROBID_URL


def test_only_admins_install_and_unknown_names_are_refused(client: TestClient, admin_token: str):
    member = create_member(client, admin_token, "ed@example.com")
    assert client.post("/api/admin/addons/kokoro", headers=auth(member)).status_code == 403
    assert client.post("/api/admin/addons/nope", headers=auth(admin_token)).status_code == 404


def test_listening_position_follows_the_member(client: TestClient, admin_token: str):
    library = client.post("/api/libraries", json={"name": "L"}, headers=auth(admin_token)).json()
    paper = client.post(f"/api/libraries/{library['id']}/papers", json={"title": "Heard"},
                        headers=auth(admin_token)).json()
    url = f"/api/papers/{paper['id']}/audio/position"
    assert client.get(url, headers=auth(admin_token)).json()["seconds"] == 0
    assert client.put(url, json={"seconds": 754.5}, headers=auth(admin_token)).status_code == 200
    assert client.get(url, headers=auth(admin_token)).json()["seconds"] == 754.5

    member = create_member(client, admin_token, "ed@example.com")
    assert client.get(url, headers=auth(member)).status_code == 404
    assert client.delete(f"/api/papers/{paper['id']}", headers=auth(admin_token)).status_code == 204


def test_chatterbox_installs_into_its_own_environment_and_narrates(
    client: TestClient, admin_token: str, monkeypatch
):
    monkeypatch.setattr(addons, "gpu", lambda: None)
    keys = [i["key"] for i in client.get("/api/setup-status",
                                         headers=auth(admin_token)).json()["items"]]
    assert "voices" not in keys
    monkeypatch.setattr(addons, "gpu", lambda: "apple")
    assert _setup_item(client, admin_token, "voices")["install"] == "chatterbox"

    made, installs, runs = [], [], []

    def make_venv(path):
        made.append(path)
        python = addons.venv_python("chatterbox")
        python.parent.mkdir(parents=True)
        python.write_text("")

    def run(cmd, env, timeout):
        runs.append(cmd[2:])
        assert cmd[0] == str(addons.venv_python("chatterbox"))
        assert cmd[1].endswith("chatterbox_runner.py") and Path(cmd[1]).is_file()
        assert env["HF_HOME"].endswith("models")
        if cmd[2] == "speak":
            assert len(json.loads(Path(cmd[4]).read_text())) == 2
            with wave.open(cmd[5], "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(24000)
                out.writeframes(b"\x00\x00" * 1200)
        return subprocess.CompletedProcess(cmd, 0, 'piece 1/2\n{"device": "mps"}\n', "")

    monkeypatch.setattr(addons, "_make_venv", make_venv)
    monkeypatch.setattr(addons, "_pip_venv", lambda python, packages: installs.append(packages))
    monkeypatch.setattr(addons, "_run", run)

    job = client.post("/api/admin/addons/chatterbox", headers=auth(admin_token)).json()
    assert wait_job(client, admin_token, job) == {"installed": True}
    assert len(made) == 1 and installs == [addons.ADDONS["chatterbox"].venv_packages]
    assert runs == [["prepare", "chatterbox"]]
    conf = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert conf["tts_provider"] == "chatterbox"
    assert _setup_item(client, admin_token, "voices")["ready"] is True
    assert _setup_item(client, admin_token, "tts")["ready"] is True

    monkeypatch.setattr(tts.importlib.util, "find_spec", lambda name: None)
    content, ext = tts.synthesize(["One.", "Two."], {"tts_provider": "chatterbox_turbo"})
    assert ext == "wav" and runs[-1][:2] == ["speak", "chatterbox_turbo"]
    with wave.open(io.BytesIO(content)) as wav:
        assert wav.getnframes() == 1200


def test_a_model_that_fails_says_why(client: TestClient, admin_token: str, monkeypatch):
    def make_venv(path):
        python = addons.venv_python("chatterbox")
        python.parent.mkdir(parents=True)
        python.write_text("")

    monkeypatch.setattr(addons, "_make_venv", make_venv)
    monkeypatch.setattr(addons, "_pip_venv", lambda python, packages: None)
    monkeypatch.setattr(addons, "_run", lambda cmd, env, timeout: subprocess.CompletedProcess(
        cmd, 1, '{"error": "ConnectionError: no route to huggingface.co"}\n', ""))
    job = client.post("/api/admin/addons/chatterbox", headers=auth(admin_token)).json()
    report = wait_job(client, admin_token, job)
    assert report["installed"] is False and "huggingface.co" in report["error"]
    assert tts.readiness({"tts_provider": "chatterbox"}) == (False, tts.MODEL_MISSING)


def test_a_second_click_follows_the_running_install(
    client: TestClient, admin_token: str, monkeypatch
):
    import threading

    release, entered, pips = threading.Event(), threading.Event(), []

    def pip(packages, target):
        pips.append(packages)
        entered.set()
        release.wait(10)
        _fake_package(target, "onnxruntime", "")
        _fake_package(target, "rapidocr", "")
        _fake_package(target, "pypdfium2", "")

    monkeypatch.setattr(addons, "_pip", pip)
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    first = client.post("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert entered.wait(10)
    again = client.post("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert again["id"] == first["id"]
    state = client.get("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert state["installing"] is True and state["step"] == "Installing packages"
    assert state["job_id"] == first["id"] and state["installed"] is False
    assert _setup_item(client, admin_token, "ocr")["installing"] is True

    release.set()
    assert wait_job(client, admin_token, first) == {"installed": True}
    assert len(pips) == 1
    state = client.get("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert state == {"installed": True, "installing": False, "job_id": first["id"],
                     "step": "", "percent": None, "error": ""}


def test_a_failed_install_is_remembered_and_can_be_retried(
    client: TestClient, admin_token: str, monkeypatch
):
    def pip(packages, target):
        raise addons.InstallError("Installing the packages failed: no network")

    monkeypatch.setattr(addons, "_pip", pip)
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    job = client.post("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert wait_job(client, admin_token, job)["installed"] is False
    state = client.get("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert state["installing"] is False and "no network" in state["error"]
    retry = client.post("/api/admin/addons/ocr", headers=auth(admin_token)).json()
    assert retry["id"] != job["id"]
    wait_job(client, admin_token, retry)
