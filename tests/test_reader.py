from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_ai import _paper
from test_api import create_member

from researchshelf import chatgpt, llm, readerview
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
