from pathlib import Path

from conftest import auth, make_pdf, make_text_pdf, scan, wait_job
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from test_ai import _paper
from test_api import create_library, create_member

from researchshelf import chatgpt, fts, llm, ocr, readerview
from researchshelf.settings_registry import DEFAULTS

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


def test_paragraphs_rejoin_lines():
    text = (
        "Attention lets every token look at every other to-\n"
        "ken in the sequence, which costs quadratic time in its\n"
        "length and memory too.\n"
        "\n"
        "We propose a fix.\n"
        "It is cheap."
    )
    paras = readerview.paragraphs(text)
    assert paras[0].startswith("Attention lets every token look at every other token in")
    assert paras[0].endswith("memory too.")
    assert "We propose a fix." in paras[1]


def test_text_view(client: TestClient, admin_token: str, tmp_path: Path):
    library_id, paper = _paper(client, admin_token, tmp_path)
    resp = client.get(f"/api/papers/{paper['id']}/text", headers=auth(admin_token))
    assert resp.status_code == 200
    [page] = resp.json()["pages"]
    assert page["page"] == 1 and "square root of d_k" in " ".join(page["paragraphs"])
    cached = list((Path(client.app.state.settings.data_dir) / "text").glob("paper-*.json"))
    assert len(cached) == 1
    again = client.get(f"/api/papers/{paper['id']}/text", headers=auth(admin_token)).json()
    assert again == resp.json()

    outsider = create_member(client, admin_token, "out@lab.edu")
    assert client.get(f"/api/papers/{paper['id']}/text",
                      headers=auth(outsider)).status_code == 404


def test_text_view_is_not_cut_at_the_search_index_size(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    folder = tmp_path / "long"
    folder.mkdir()
    writer = PdfWriter()
    for n, body in enumerate(("The first chapter sets the scene.", "The last chapter concludes.")):
        make_text_pdf(tmp_path / f"part{n}.pdf", "A Long Thesis", body)
        writer.append(tmp_path / f"part{n}.pdf")
    writer.write(folder / "thesis.pdf")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    [paper] = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()

    monkeypatch.setattr(fts, "MAX_CHARS", 20)
    pages = client.get(f"/api/papers/{paper['id']}/text", headers=auth(admin_token)).json()["pages"]
    assert [p["page"] for p in pages] == [1, 2]
    assert "The last chapter concludes." in " ".join(pages[1]["paragraphs"])


def test_text_view_follows_ocr(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(ocr, "_ocr_pdf_text", lambda pdf_path, **_: "Recognized scanned text. " * 10)
    monkeypatch.setattr(ocr, "ocr_available", lambda: (True, ""))
    folder = tmp_path / "scans"
    folder.mkdir()
    make_pdf(folder / "scanned.pdf", title="Scanned Paper")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    [paper] = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    url = f"/api/papers/{paper['id']}/text"
    assert client.get(url, headers=auth(admin_token)).json()["pages"] == []

    wait_job(client, admin_token,
             client.post(f"/api/papers/{paper['id']}/ocr", headers=auth(admin_token)).json())
    [page] = client.get(url, headers=auth(admin_token)).json()["pages"]
    assert page["page"] is None and "Recognized scanned text." in page["paragraphs"][0]

    client.delete(f"/api/papers/{paper['id']}/ocr", headers=auth(admin_token))
    assert client.get(url, headers=auth(admin_token)).json()["pages"] == []


def test_transcribe_area(client: TestClient, admin_token: str, tmp_path: Path, monkeypatch):
    _, paper = _paper(client, admin_token, tmp_path)
    url = f"/api/papers/{paper['id']}/transcribe"

    def post(target="latex", data=PNG):
        return client.post(url, files={"file": ("a.png", data, "image/png")},
                           data={"target": target}, headers=auth(admin_token))

    resp = post()
    assert resp.status_code == 422 and "off" in resp.json()["detail"]

    client.put("/api/server-settings",
               json={"llm_provider": "anthropic", "llm_api_key": "sk-ant-test"},
               headers=auth(admin_token))
    assert post(data=b"GIF89a").status_code == 422
    assert post(target="svg").status_code == 422

    seen = []

    def fake(chat, params, timeout):
        seen.append(params)
        system = params["system"]
        text = "```latex\n\\frac{QK^\\top}{\\sqrt{d_k}}\n```" if "LaTeX" in system else "NO_TABLE"
        return {"text": text, "stop_reason": "end_turn"}

    monkeypatch.setattr(llm, "_anthropic_message", fake)
    report = wait_job(client, admin_token, post().json())
    assert report == {"ok": True, "error": "", "target": "latex",
                      "text": "\\frac{QK^\\top}{\\sqrt{d_k}}"}
    image, prompt = seen[0]["messages"][0]["content"]
    assert image["type"] == "image" and image["source"]["media_type"] == "image/png"
    assert prompt["type"] == "text"

    report = wait_job(client, admin_token, post("csv").json())
    assert report["ok"] is False and "no table" in report["error"]


def test_explain_area(client: TestClient, admin_token: str, tmp_path: Path, monkeypatch):
    _, paper = _paper(client, admin_token, tmp_path)
    url = f"/api/papers/{paper['id']}/explain-area"

    def post(mode="explain", data=PNG, token=admin_token):
        return client.post(url, files={"file": ("a.png", data, "image/png")},
                           data={"mode": mode, "page": "1"}, headers=auth(token))

    assert post().status_code == 422
    client.put("/api/server-settings",
               json={"llm_provider": "anthropic", "llm_api_key": "sk-ant-test"},
               headers=auth(admin_token))
    assert post(mode="translate").status_code == 422
    assert post(data=b"GIF89a").status_code == 422
    outsider = create_member(client, admin_token, "out@lab.edu")
    assert post(token=outsider).status_code == 404

    seen = []

    def fake(chat, params, timeout):
        seen.append(params)
        return {"text": "Attention weights fall off with distance.", "stop_reason": "end_turn"}

    monkeypatch.setattr(llm, "_anthropic_message", fake)
    report = wait_job(client, admin_token, post().json())
    assert report["ok"] and report["answer"] == "Attention weights fall off with distance."
    assert report["model"]
    image, prompt = seen[0]["messages"][0]["content"]
    assert image["type"] == "image" and image["source"]["media_type"] == "image/png"
    # The page's own text goes along, for the caption and the discussion.
    assert "square root of d_k" in prompt["text"] and "how to read it" in prompt["text"]

    wait_job(client, admin_token, post("simplify").json())
    assert "new to the field" in seen[1]["messages"][0]["content"][1]["text"]


def test_images_reach_openai_and_ollama(monkeypatch):
    sent = []

    def fake(url, payload, headers, timeout):
        sent.append(payload)
        if "/api/chat" in url:
            return {"message": {"content": "x^2"}}
        return {"choices": [{"message": {"content": "x^2"}}]}

    monkeypatch.setattr(llm, "_post_json", fake)
    for provider in ("ollama", "openai"):
        conf = {**DEFAULTS, "llm_provider": provider, "llm_api_key": "k", "llm_model": "m"}
        assert readerview.transcribe_area(conf, PNG, "latex") == "x^2"
    ollama_user = sent[0]["messages"][1]
    assert ollama_user["images"] and isinstance(ollama_user["content"], str)
    openai_user = sent[1]["messages"][1]
    assert openai_user["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_images_reach_a_chatgpt_plan(monkeypatch):
    sent = []

    def fake(token, payload, timeout):
        sent.append(payload)
        return [{"type": "response.output_text.delta", "delta": "a,b\n1,2"},
                {"type": "response.completed", "response": {}}]

    monkeypatch.setattr(chatgpt, "_stream", fake)
    assert chatgpt.respond("tok", "gpt-5", "sys", "Read it", 30, image=PNG) == "a,b\n1,2"
    text, image = sent[0]["input"][0]["content"]
    assert text == {"type": "input_text", "text": "Read it"}
    assert image["type"] == "input_image" and image["image_url"].startswith("data:image/png;base64,")


def test_deleting_a_paper_removes_its_cached_text(
    client: TestClient, admin_token: str, tmp_path: Path
):
    """The cache is keyed by paper id; a reused id must never show it."""
    _, paper = _paper(client, admin_token, tmp_path)
    client.get(f"/api/papers/{paper['id']}/text", headers=auth(admin_token))
    text_dir = Path(client.app.state.settings.data_dir) / "text"
    assert list(text_dir.glob(f"paper-{paper['id']}-*.json"))
    assert client.delete(f"/api/papers/{paper['id']}", headers=auth(admin_token)).status_code == 204
    assert not list(text_dir.glob(f"paper-{paper['id']}-*.json"))
