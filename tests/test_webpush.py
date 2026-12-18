import json

from conftest import auth, wait_job
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.testclient import TestClient
from test_api import create_member

from researchshelf import webpush

ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"


class Browser:
    """The receiving side of RFC 8291: a subscription's keys, and decryption."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        public = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.public = public
        self.subscription = {
            "kind": "browser", "target": ENDPOINT,
            "p256dh": webpush.b64url(public), "auth": webpush.b64url(self.auth),
        }

    def decrypt(self, body: bytes) -> dict:
        salt, idlen = body[:16], body[20]
        as_public = body[21:21 + idlen]
        sender = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public)
        shared = self.key.exchange(ec.ECDH(), sender)
        ikm = HKDF(hashes.SHA256(), 32, salt=self.auth,
                   info=b"WebPush: info\x00" + self.public + as_public).derive(shared)
        cek = HKDF(hashes.SHA256(), 16, salt=salt,
                   info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
        nonce = HKDF(hashes.SHA256(), 12, salt=salt,
                     info=b"Content-Encoding: nonce\x00").derive(ikm)
        plain = AESGCM(cek).decrypt(nonce, body[21 + idlen:], None)
        assert plain.endswith(b"\x02")
        return json.loads(plain[:-1])


def _verify_vapid(header: str, server_key: str) -> dict:
    token = header.split("t=")[1].split(",")[0]
    k = header.split("k=")[1]
    assert k == server_key
    signing_input, signature = token.rsplit(".", 1)
    raw = webpush.b64url_decode(signature)
    public = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), webpush.b64url_decode(server_key)
    )
    public.verify(
        encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
        signing_input.encode(), ec.ECDSA(hashes.SHA256()),
    )
    return json.loads(webpush.b64url_decode(signing_input.split(".")[1]))


def test_browser_channel_delivers_encrypted(client: TestClient, admin_token: str, monkeypatch):
    sent = []
    monkeypatch.setattr(webpush, "_post", lambda endpoint, headers, body, timeout: (
        sent.append((endpoint, headers, body)) or 201
    ))
    browser = Browser()
    overview = client.get("/api/me/notification-channels", headers=auth(admin_token)).json()
    assert overview["browser_allowed"] is True and overview["browser_key"]

    channel = client.post("/api/me/notification-channels", json=browser.subscription,
                          headers={**auth(admin_token), "User-Agent": "Mozilla/5.0 Firefox/130.0"})
    assert channel.status_code == 201, channel.text
    out = channel.json()
    assert out["kind"] == "browser" and out["target"] == "" and out["has_secret"] is False
    assert "Firefox" in out["label"]
    # Subscribing the same browser again updates the channel.
    again = client.post("/api/me/notification-channels", json=browser.subscription,
                        headers=auth(admin_token)).json()
    assert again["id"] == out["id"]

    report = wait_job(client, admin_token, client.post(
        f"/api/me/notification-channels/{out['id']}/test", headers=auth(admin_token)).json())
    assert report == {"ok": True, "error": ""}, report
    endpoint, headers, body = sent[-1]
    assert endpoint == ENDPOINT and headers["Content-Encoding"] == "aes128gcm"
    message = browser.decrypt(body)
    assert message["title"] == "Test notification" and message["url"] == "/settings/notifications"
    claims = _verify_vapid(headers["Authorization"], overview["browser_key"])
    assert claims["aud"] == "https://fcm.googleapis.com" and claims["sub"].startswith("mailto:")

    # The key is stable across requests (subscriptions depend on it).
    assert client.get("/api/me/notification-channels",
                      headers=auth(admin_token)).json()["browser_key"] == overview["browser_key"]


def test_browser_channel_rules(client: TestClient, admin_token: str, monkeypatch):
    browser = Browser()
    member = create_member(client, admin_token, "m@lab.org")
    bad_host = {**browser.subscription, "target": "https://192.168.1.10/hook"}
    assert client.post("/api/me/notification-channels", json=bad_host,
                       headers=auth(member)).status_code == 422
    bad_keys = {**browser.subscription, "auth": "short"}
    assert client.post("/api/me/notification-channels", json=bad_keys,
                       headers=auth(member)).status_code == 422
    # Members need no admin permission for browser push (unlike ntfy/webhooks).
    channel = client.post("/api/me/notification-channels", json=browser.subscription,
                          headers=auth(member))
    assert channel.status_code == 201

    monkeypatch.setattr(webpush, "_post", lambda *a, **kw: 410)
    report = wait_job(client, member, client.post(
        f"/api/me/notification-channels/{channel.json()['id']}/test",
        headers=auth(member)).json())
    assert report["ok"] is False and "turn them on again" in report["error"]
    [row] = client.get("/api/me/notification-channels", headers=auth(member)).json()["channels"]
    assert row["enabled"] is False

    client.put("/api/server-settings", json={"notify_browser_enabled": False},
               headers=auth(admin_token))
    assert client.post("/api/me/notification-channels", json=browser.subscription,
                       headers=auth(member)).status_code == 403
    assert client.get("/api/me/notification-channels",
                      headers=auth(member)).json()["browser_key"] == ""


def test_payload_and_hosts():
    raw = webpush.message("Title", "x" * 10000, "/papers/1")
    assert len(raw) <= webpush.MAX_PAYLOAD and json.loads(raw)["url"] == "/papers/1"
    assert webpush.endpoint_allowed("https://web.push.apple.com/abc")
    assert webpush.endpoint_allowed("https://wns2-par02p.notify.windows.com/w/?token=x")
    assert not webpush.endpoint_allowed("http://fcm.googleapis.com/x")
    assert not webpush.endpoint_allowed("https://fcm.googleapis.com.evil.org/x")
