import base64
import json
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from conftest import auth, make_text_pdf, scan, wait_job
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from test_api import create_library, create_member

from researchshelf import chatgpt, llm
from researchshelf.models import AiConnection


def _paper(client, token, tmp_path):
    folder = tmp_path / "lib"
    folder.mkdir()
    make_text_pdf(folder / "attn.pdf", "Attention Models",
                  "Scaled dot-product attention divides by the square root of d_k so the "
                  "softmax keeps useful gradients when the key dimension is large.")
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    [paper] = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    return library_id, paper


def _explain(client, token, paper_id, **body):
    resp = client.post(f"/api/papers/{paper_id}/explain",
                       json={"text": "divides by the square root of d_k", "page": 1, **body},
                       headers=auth(token))
    assert resp.status_code == 202, resp.text
    return wait_job(client, token, resp.json())


def test_claude_server_provider(client: TestClient, admin_token: str, tmp_path: Path,
                                monkeypatch):
    _, paper = _paper(client, admin_token, tmp_path)
    client.put("/api/server-settings", json={"llm_provider": "anthropic"},
               headers=auth(admin_token))
    status = client.get("/api/me/ai", headers=auth(admin_token)).json()
    assert status["ready"] is False and "API key" in status["reason"]

    client.put("/api/server-settings", json={"llm_api_key": "sk-ant-test-key",
                                             "llm_effort": "low"},
               headers=auth(admin_token))
    status = client.get("/api/me/ai", headers=auth(admin_token)).json()
    assert status["ready"] and status["model"] == "claude-opus-5-5"
    assert status["provider_label"] == "Claude" and status["remote"] is True
    assert status["endpoint_host"] == "api.anthropic.com" and status["own"] is False

    calls = []

    def fake(chat, params, timeout):
        calls.append((chat, params))
        return {"text": "It keeps the logits from growing with d_k.", "stop_reason": "end_turn"}

    monkeypatch.setattr(llm, "_anthropic_message", fake)
    report = _explain(client, admin_token, paper["id"], mode="define")
    assert report["ok"] and "logits" in report["answer"] and report["provider"] == "Claude"
    chat, params = calls[0]
    assert chat.api_key == "sk-ant-test-key" and params["model"] == "claude-opus-5-5"
    assert "temperature" not in params and params["output_config"] == {"effort": "low"}
    assert params["max_tokens"] > 1200
    prompt = params["messages"][0]["content"]
    assert "square root of d_k" in prompt and "Surrounding text" in prompt and "Define" in prompt

    monkeypatch.setattr(llm, "_anthropic_message",
                        lambda *a: {"text": "", "stop_reason": "refusal"})
    report = _explain(client, admin_token, paper["id"])
    assert report["ok"] is False and "declined" in report["error"]

    # Claude has no embeddings: semantic search says how to get them.
    client.put("/api/server-settings", json={"embedding_model": "x"}, headers=auth(admin_token))
    semantic = client.get("/api/semantic/status", headers=auth(admin_token)).json()
    assert semantic["search_ready"] is False and "Claude" in semantic["search_reason"]
    assert semantic["ask_ready"] is True


def test_member_api_key(client: TestClient, admin_token: str, tmp_path: Path, monkeypatch):
    member = create_member(client, admin_token, "ada@lab.edu")
    _, paper = _paper(client, member, tmp_path)
    status = client.get("/api/me/ai", headers=auth(member)).json()
    assert status["ready"] is False and status["connections_allowed"]
    assert "connect your own" in status["reason"]

    resp = client.put("/api/me/ai", json={"kind": "anthropic", "api_key": "sk-ant-member-1"},
                      headers=auth(member))
    assert resp.status_code == 200
    status = resp.json()
    assert status["ready"] and status["own"] and status["model"] == "claude-opus-5-5"
    assert status["connection"]["key_hint"] != "sk-ant-member-1"

    seen = []
    monkeypatch.setattr(llm, "_anthropic_message",
                        lambda chat, params, timeout: seen.append(chat) or
                        {"text": "Plainly put…", "stop_reason": "end_turn"})
    report = _explain(client, member, paper["id"], mode="translate", language="German")
    assert report["ok"] and seen[0].api_key == "sk-ant-member-1" and seen[0].member

    # An OpenAI key with a chosen model goes to OpenAI's chat completions.
    client.put("/api/me/ai", json={"kind": "openai", "api_key": "sk-openai-1", "model": "gpt-x"},
               headers=auth(member))
    posts = []

    def fake_post(url, payload, headers, timeout):
        posts.append((url, payload, headers))
        return {"choices": [{"message": {"content": "Auf Deutsch…"}}]}

    monkeypatch.setattr(llm, "_post_json", fake_post)
    report = _explain(client, member, paper["id"])
    url, payload, headers = posts[0]
    assert url == "https://api.openai.com/v1/chat/completions" and payload["model"] == "gpt-x"
    assert headers["Authorization"] == "Bearer sk-openai-1" and "temperature" not in payload

    # The admin can turn member connections off; the server's model applies again.
    client.put("/api/server-settings", json={"ai_member_connections": False},
               headers=auth(admin_token))
    status = client.get("/api/me/ai", headers=auth(member)).json()
    assert status["ready"] is False and status["own"] is False
    assert client.put("/api/me/ai", json={"kind": "anthropic", "api_key": "sk-ant-other"},
                      headers=auth(member)).status_code == 403
    assert client.delete("/api/me/ai", headers=auth(member)).status_code == 204
    assert client.get("/api/me/ai", headers=auth(member)).json()["connection"] is None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class FakeOpenAI:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.forms = []
        self.nonce = ""
        self.client_id = "oaiapp_123"
        self.scope = chatgpt.SCOPES
        self.events = None
        self.payloads = []

    def id_token(self):
        claims = {"iss": chatgpt.ISSUER, "aud": self.client_id, "exp": int(time.time()) + 300,
                  "nonce": self.nonce, "sub": "user-abc", "email": "ada@example.com"}
        head = _b64(json.dumps({"alg": "RS256", "kid": "k"}).encode())
        body = _b64(json.dumps(claims).encode())
        sig = self.key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{_b64(sig)}"

    def post_form(self, url, data, timeout):
        self.forms.append((url, data))
        if url.endswith("/revoke"):
            return {}
        return {"access_token": f"at-{len(self.forms)}", "refresh_token": f"rt-{len(self.forms)}",
                "id_token": self.id_token(), "expires_in": 3600, "scope": self.scope}

    def get_json(self, url, headers, timeout):
        if url.endswith("openid-configuration"):
            return {"jwks_uri": f"{chatgpt.ISSUER}/jwks",
                    "revocation_endpoint": f"{chatgpt.ISSUER}/revoke"}
        if url.endswith("/jwks"):
            n = self.key.public_key().public_numbers()
            return {"keys": [{"kty": "RSA", "kid": "k", "n": _b64(n.n.to_bytes(256, "big")),
                              "e": _b64(n.e.to_bytes(3, "big"))}]}
        if url.endswith("/models"):
            return {"models": [{"slug": "gpt-plan", "display_name": "GPT Plan",
                                "visibility": "list"},
                               {"slug": "hidden", "visibility": "hide"}]}
        return None

    def stream(self, token, payload, timeout):
        self.payloads.append((token, payload))
        return self.events or [
            {"type": "response.output_text.delta", "delta": "Dividing keeps "},
            {"type": "response.output_text.delta", "delta": "the softmax soft."},
            {"type": "response.completed", "response": {}},
        ]


def test_chatgpt_plan(client: TestClient, admin_token: str, tmp_path: Path, monkeypatch):
    fake = FakeOpenAI()
    monkeypatch.setattr(chatgpt, "_post_form", fake.post_form)
    monkeypatch.setattr(chatgpt, "_get_json", fake.get_json)
    monkeypatch.setattr(chatgpt, "_stream", fake.stream)
    member = create_member(client, admin_token, "ada@lab.edu")
    other = create_member(client, admin_token, "eve@lab.edu")
    _, paper = _paper(client, member, tmp_path)

    start = client.post("/api/me/ai/chatgpt/start", headers=auth(member)).json()
    params = {k: v[0] for k, v in parse_qs(urlsplit(start["url"]).query).items()}
    assert start["url"].startswith(chatgpt.AUTHORIZE_URL)
    assert params["client_id"] == "dynamic_agent_client" and params["agent_name_hint"]
    assert params["redirect_uri"] == start["redirect_uri"] == "http://127.0.0.1:1455/auth/callback"
    assert start["automatic"] is False
    assert params["code_challenge_method"] == "S256" and "chatgpt.tokens.use.direct" in params["scope"]
    assert params["ext_agent_host_id"].startswith("urn:uuid:")
    fake.nonce = params["nonce"]
    pasted = start["redirect_uri"] + "?" + urlencode({
        "code": "c1", "state": params["state"], "client_id": fake.client_id,
        "scope": chatgpt.SCOPES,
    })

    # Another member cannot finish someone else's sign-in.
    assert client.post("/api/me/ai/chatgpt/finish", json={"url": pasted},
                       headers=auth(other)).status_code == 422
    resp = client.post("/api/me/ai/chatgpt/finish", json={"url": pasted}, headers=auth(member))
    assert resp.status_code == 200, resp.text
    status = resp.json()
    assert status["ready"] and status["own"] and status["provider_label"] == "ChatGPT plan"
    connection = status["connection"]
    assert connection["model"] == "gpt-plan" and connection["account_email"] == "ada@example.com"
    assert connection["welcomed"] is False and connection["manage_url"]
    _, form = fake.forms[0]
    assert form["client_id"] == fake.client_id and form["code_verifier"]
    assert form["resource"] == "https://api.openai.com/v1"
    assert [m["slug"] for m in client.get("/api/me/ai/chatgpt/models",
                                         headers=auth(member)).json()] == ["gpt-plan"]
    client.patch("/api/me/ai", json={"welcomed": True}, headers=auth(member))

    report = _explain(client, member, paper["id"])
    assert report["ok"] and report["answer"] == "Dividing keeps the softmax soft."
    token, payload = fake.payloads[0]
    assert token == "at-1" and payload["store"] is False and payload["stream"] is True
    assert payload["model"] == "gpt-plan" and payload["instructions"]
    assert all(item["role"] != "system" for item in payload["input"])

    fake.events = [{"type": "response.failed", "response": {
        "error": {"code": "subscription_sharing_usage_limit_exceeded"}}}]
    report = _explain(client, member, paper["id"])
    assert report["ok"] is False and "usage limit" in report["error"]
    fake.events = None

    # An expiring token is refreshed with the issued client id.
    db = client.app.state.sessionmaker()
    row = db.get(AiConnection, client.get("/api/me", headers=auth(member)).json()["id"])
    row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    db.close()
    assert _explain(client, member, paper["id"])["ok"]
    url, form = fake.forms[-1]
    assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "rt-1"
    assert form["client_id"] == fake.client_id
    assert fake.payloads[-1][0] == "at-2"

    # Signing in again reuses the registration.
    again = client.post("/api/me/ai/chatgpt/start", headers=auth(member)).json()
    again_params = parse_qs(urlsplit(again["url"]).query)
    assert again_params["client_id"] == [fake.client_id] and "id_token_hint" in again_params
    assert again_params["ext_agent_host_id"] == [params["ext_agent_host_id"]]

    # Plan usage not granted.
    fake.scope = "openid email"
    fake.nonce = again_params["nonce"][0]
    pasted = again["redirect_uri"] + "?" + urlencode({"code": "c2",
                                                       "state": again_params["state"][0]})
    resp = client.post("/api/me/ai/chatgpt/finish", json={"url": pasted}, headers=auth(member))
    assert resp.status_code == 422 and "plan usage" in resp.json()["detail"]

    # Disconnecting revokes the refresh token.
    assert client.delete("/api/me/ai", headers=auth(member)).status_code == 204
    assert fake.forms[-1][0].endswith("/revoke")

    client.put("/api/server-settings", json={"ai_chatgpt_enabled": False},
               headers=auth(admin_token))
    assert client.post("/api/me/ai/chatgpt/start", headers=auth(member)).status_code == 403
    assert client.get("/api/me/ai", headers=auth(member)).json()["chatgpt_allowed"] is False


def test_same_computer_means_loopback_all_the_way():
    assert chatgpt.same_computer("127.0.0.1", "localhost:8340", False)
    assert chatgpt.same_computer("::1", "[::1]:8340", False)
    # Reached over the network, or through a proxy on the same machine.
    assert not chatgpt.same_computer("192.168.1.20", "shelf.lan:8340", False)
    assert not chatgpt.same_computer("127.0.0.1", "shelf.example.org", False)
    assert not chatgpt.same_computer("127.0.0.1", "localhost:8340", True)
    assert not chatgpt.same_computer(None, "localhost", False)


def test_chatgpt_sign_in_finishes_by_itself_on_the_servers_computer(
        client: TestClient, admin_token: str, monkeypatch):
    fake = FakeOpenAI()
    monkeypatch.setattr(chatgpt, "_post_form", fake.post_form)
    monkeypatch.setattr(chatgpt, "_get_json", fake.get_json)
    monkeypatch.setattr(chatgpt, "same_computer", lambda *a: True)
    monkeypatch.setattr(chatgpt, "CALLBACK_PORTS", (0,))
    member = create_member(client, admin_token, "ada@lab.edu")
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def come_back(start, **answer):
        with local.open(f"{start['redirect_uri']}?{urlencode(answer)}", timeout=10) as resp:
            return resp.read().decode()

    start = client.post("/api/me/ai/chatgpt/start", headers=auth(member)).json()
    params = {k: v[0] for k, v in parse_qs(urlsplit(start["url"]).query).items()}
    assert start["automatic"] is True
    assert params["redirect_uri"] == start["redirect_uri"] != chatgpt.REDIRECT_URI
    assert start["redirect_uri"].startswith("http://127.0.0.1:")
    fake.nonce = params["nonce"]

    # A callback that isn't this sign-in's changes nothing and is told so.
    assert "The sign-in didn" in come_back(start, code="x", state="not-the-state")
    assert client.get("/api/me/ai", headers=auth(member)).json()["connection"] is None

    page = come_back(start, code="c1", state=params["state"], client_id=fake.client_id)
    assert "ChatGPT is connected" in page
    status = client.get("/api/me/ai", headers=auth(member)).json()
    assert status["ready"] and status["connection"]["model"] == "gpt-plan"
    assert fake.forms[-1][1]["redirect_uri"] == start["redirect_uri"]
