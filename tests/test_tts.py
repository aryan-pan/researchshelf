from pathlib import Path

from conftest import auth, make_text_pdf, scan, use_real_fetcher, wait_job
from fastapi.testclient import TestClient
from test_api import create_library

from researchshelf import tts


def test_speech_text_drops_bibliography_and_hyphenation(tmp_path, monkeypatch):
    raw = (
        "Intro line with a hyphen-\nated word across the wrap.\n"
        + "Body sentence about attention. " * 50
        + "\n References \n[1] A. Author, Some Cited Paper, 2019.\n"
    )
    monkeypatch.setattr(tts.fts, "extract_text", lambda path, *a, **kw: raw)
    text = tts.speech_text(tmp_path / "x.pdf")
    assert "hyphenated word" in text
    assert "Cited Paper" not in text
    assert "\n" not in text


def test_speech_text_keeps_early_references_mention(tmp_path, monkeypatch):
    raw = "See the References section for details.\n" + "Real content here. " * 100
    monkeypatch.setattr(tts.fts, "extract_text", lambda path, *a, **kw: raw)
    assert "Real content" in tts.speech_text(tmp_path / "x.pdf")


def test_chunk_text_respects_sentences_and_limit():
    text = "First sentence. Second sentence! Third one? " + "x" * 300
    chunks = tts.chunk_text(text, limit=40)
    assert all(len(c) <= 40 for c in chunks)
    assert chunks[0] == "First sentence. Second sentence!"
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


def seed_text_paper(client: TestClient, token: str, folder: Path) -> dict:
    make_text_pdf(
        folder / "paper.pdf", "Narrated Paper",
        "This is the spoken body of the paper. " * 30,
    )
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    return client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()[0]


def test_generate_requires_configured_provider(
    client: TestClient, admin_token: str, library_dir: Path
):
    paper = seed_text_paper(client, admin_token, library_dir)
    resp = client.post(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token))
    assert resp.status_code == 422
    assert "Settings" in resp.json()["detail"]


def test_tts_job_produces_streamable_audio(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    paper = seed_text_paper(client, admin_token, library_dir)
    client.put(
        "/api/server-settings",
        json={"tts_provider": "openai", "openai_api_key": "sk-test"},
        headers=auth(admin_token),
    )
    monkeypatch.setattr(
        tts, "_openai_chunk", lambda text, voice, key, **kw: b"FAKEMP3|"
    )

    job = client.post(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token))
    assert job.status_code == 202, job.text
    report = wait_job(client, admin_token, job.json())
    assert report["provider"] == "openai"
    assert report["chunks"] >= 1

    info = client.get(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token)).json()
    assert info["provider"] == "openai"
    assert info["voice"] == "alloy"
    assert info["media_type"] == "audio/mpeg"
    assert info["file_size"] == report["chunks"] * len(b"FAKEMP3|")

    # The narrated text is available for the reader's click-to-jump mapping.
    transcript = client.get(
        f"/api/papers/{paper['id']}/audio/transcript", headers=auth(admin_token)
    )
    assert transcript.status_code == 200
    assert "spoken body of the paper" in transcript.text

    # <audio> can't send headers: the token rides as a query parameter.
    resp = client.get(f"/api/papers/{paper['id']}/audio/file?token={admin_token}")
    assert resp.status_code == 200
    assert resp.content == b"FAKEMP3|" * report["chunks"]

    # Seeking works via range requests.
    resp = client.get(
        f"/api/papers/{paper['id']}/audio/file?token={admin_token}",
        headers={"Range": "bytes=0-3"},
    )
    assert resp.status_code == 206
    assert resp.content == b"FAKE"

    # No token, no audio.
    assert client.get(f"/api/papers/{paper['id']}/audio/file").status_code == 401
    assert (
        client.get(f"/api/papers/{paper['id']}/audio/file?token=wrong").status_code == 401
    )

    # Regenerating replaces in place; deleting removes file and row.
    job = client.post(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token))
    wait_job(client, admin_token, job.json())
    assert (
        client.delete(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token)).status_code
        == 204
    )
    assert (
        client.get(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token)).json() is None
    )
    assert (
        client.get(f"/api/papers/{paper['id']}/audio/file?token={admin_token}").status_code
        == 404
    )
    assert (
        client.get(
            f"/api/papers/{paper['id']}/audio/transcript", headers=auth(admin_token)
        ).status_code
        == 404
    )


def test_tts_job_fails_cleanly_without_text(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    import pytest
    from test_uploads import pdf_bytes

    library_id = create_library(client, admin_token, library_dir)
    upload = client.post(
        f"/api/libraries/{library_id}/upload",
        files=[("files", ("blank.pdf", pdf_bytes("Blank"), "application/pdf"))],
        headers=auth(admin_token),
    ).json()
    paper = upload["added"][0]
    client.put(
        "/api/server-settings",
        json={"tts_provider": "openai", "openai_api_key": "sk-test"},
        headers=auth(admin_token),
    )
    job = client.post(f"/api/papers/{paper['id']}/audio", headers=auth(admin_token))
    with pytest.raises(AssertionError, match="No readable text"):
        wait_job(client, admin_token, job.json())


def test_own_speech_server_gets_the_text(client: TestClient, admin_token: str, monkeypatch):
    conf = {"tts_provider": "server"}
    assert tts.readiness(conf)[0] is False
    conf = {**conf, "tts_server_url": "http://gpu-box:8880/v1", "tts_server_model": "big-voice"}
    assert tts.readiness(conf) == (True, "")
    calls = []

    def post(url, headers, json, timeout):
        calls.append((url, headers, json))

        class Resp:
            content = b"MP3"

            def raise_for_status(self):
                pass

        return Resp()

    monkeypatch.setattr(tts.httpx, "post", post)
    use_real_fetcher(monkeypatch, tts, "_openai_chunk")
    assert tts.synthesize(["One.", "Two."], conf) == (b"MP3MP3", "mp3")
    url, headers, body = calls[0]
    assert url == "http://gpu-box:8880/v1/audio/speech" and headers == {}
    assert body == {"voice": "alloy", "input": "One.", "response_format": "mp3",
                    "model": "big-voice"}

    saved = client.put("/api/server-settings", json={
        "tts_provider": "server", "tts_server_url": "http://gpu-box:8880/v1",
    }, headers=auth(admin_token))
    assert saved.status_code == 200, saved.text


def test_kokoro_tries_the_gpu_the_admin_allows():
    nvidia = ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
    mac = ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    assert tts.kokoro_providers("", nvidia) == ["CUDAExecutionProvider", "CPUExecutionProvider"]
    assert tts.kokoro_providers("", mac) == ["CPUExecutionProvider"]
    assert tts.kokoro_providers("gpu", mac) == ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    assert tts.kokoro_providers("cpu", nvidia) == ["CPUExecutionProvider"]
