import base64
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import auth
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from test_api import create_member

from researchshelf import oidc

ISSUER = "https://idp.example.edu/realms/lab"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class FakeProvider:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.claims = {}
        self.nonce = ""
        self.forms = []
        self.tamper = False

    def jwks(self):
        numbers = self.key.public_key().public_numbers()
        return {"keys": [{
            "kty": "RSA", "kid": "k1", "alg": "RS256",
            "n": b64(numbers.n.to_bytes(256, "big")), "e": b64(numbers.e.to_bytes(3, "big")),
        }]}

    def id_token(self):
        claims = {
            "iss": ISSUER, "aud": "shelf", "exp": int(time.time()) + 300, "iat": int(time.time()),
            "nonce": self.nonce, "sub": "user-1", "email": "grace@uni.edu",
            "email_verified": True, "name": "Grace Hopper", **self.claims,
        }
        head = b64(json.dumps({"alg": "RS256", "kid": "k1"}).encode())
        body = b64(json.dumps(claims).encode())
        sig = self.key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        if self.tamper:
            sig = bytes([sig[0] ^ 1]) + sig[1:]
        return f"{head}.{body}.{b64(sig)}"

    def get_json(self, url, timeout):
        if url.endswith("/.well-known/openid-configuration"):
            return {
                "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/auth",
                "token_endpoint": f"{ISSUER}/token", "jwks_uri": f"{ISSUER}/certs",
            }
        if url.endswith("/certs"):
            return self.jwks()
        return None

    def post_form(self, url, data, timeout):
        self.forms.append(data)
        return {"id_token": self.id_token(), "access_token": "x"}


@pytest.fixture
def provider(client: TestClient, admin_token: str, monkeypatch):
    fake = FakeProvider()
    monkeypatch.setattr(oidc, "_get_json", fake.get_json)
    monkeypatch.setattr(oidc, "_post_form", fake.post_form)
    oidc._discovery.clear()
    client.put("/api/server-settings", json={
        "sso_enabled": True, "sso_issuer": ISSUER, "sso_client_id": "shelf",
        "sso_button_label": "Sign in with Uni",
    }, headers=auth(admin_token))
    return fake


def _sign_in(client, provider, next_path="/"):
    start = client.get("/api/auth/sso/start", params={"next": next_path}, follow_redirects=False)
    assert start.status_code == 303, start.text
    url = urlsplit(start.headers["location"])
    params = parse_qs(url.query)
    assert url.netloc == "idp.example.edu" and params["code_challenge_method"] == ["S256"]
    assert params["redirect_uri"] == ["http://testserver/api/auth/sso/callback"]
    provider.nonce = params["nonce"][0]
    back = client.get("/api/auth/sso/callback", params={
        "state": params["state"][0], "code": "abc",
    }, follow_redirects=False)
    assert back.status_code == 303
    return parse_qs(urlsplit(back.headers["location"]).query), params


def test_status_and_sign_in_creates_account(client: TestClient, provider):
    status = client.get("/api/auth/status").json()
    assert status["sso_enabled"] is True and status["sso_label"] == "Sign in with Uni"

    query, params = _sign_in(client, provider, "/study")
    assert query["next"] == ["/study"] and "sso" in query
    assert provider.forms[-1]["code_verifier"] and "client_secret" not in provider.forms[-1]
    token = client.post("/api/auth/sso/exchange", json={"code": query["sso"][0]}).json()["token"]
    me = client.get("/api/me", headers=auth(token)).json()
    assert me["email"] == "grace@uni.edu" and me["name"] == "Grace Hopper"
    assert me["is_admin"] is False
    # The one-time code works once.
    assert client.post("/api/auth/sso/exchange",
                       json={"code": query["sso"][0]}).status_code == 401
    # The state cannot be replayed.
    again = client.get("/api/auth/sso/callback", params={
        "state": params["state"][0], "code": "abc",
    }, follow_redirects=False)
    assert "sso_error" in parse_qs(urlsplit(again.headers["location"]).query)

    # Signing in again finds the same account by its provider identity,
    # even after the email changes at the provider.
    provider.claims = {"email": "grace.hopper@uni.edu"}
    query, _ = _sign_in(client, provider)
    token = client.post("/api/auth/sso/exchange", json={"code": query["sso"][0]}).json()["token"]
    assert client.get("/api/me", headers=auth(token)).json()["id"] == me["id"]


def test_links_existing_account_and_rules(client: TestClient, admin_token: str, provider):
    member = create_member(client, admin_token, "ada@uni.edu")
    member_id = client.get("/api/me", headers=auth(member)).json()["id"]
    provider.claims = {"sub": "ada", "email": "Ada@uni.edu"}
    query, _ = _sign_in(client, provider)
    token = client.post("/api/auth/sso/exchange", json={"code": query["sso"][0]}).json()["token"]
    assert client.get("/api/me", headers=auth(token)).json()["id"] == member_id

    client.put("/api/server-settings", json={
        "sso_allowed_domains": "lab.org", "sso_create_accounts": False,
    }, headers=auth(admin_token))
    provider.claims = {"sub": "eve", "email": "eve@uni.edu"}
    query, _ = _sign_in(client, provider)
    assert "uni.edu can't sign in" in query["sso_error"][0]

    provider.claims = {"sub": "new", "email": "new@lab.org"}
    query, _ = _sign_in(client, provider)
    assert "no account" in query["sso_error"][0]

    provider.claims = {"sub": "unverified", "email": "x@lab.org", "email_verified": False}
    query, _ = _sign_in(client, provider)
    assert "verified email" in query["sso_error"][0]


def test_rejects_bad_tokens(client: TestClient, provider):
    provider.tamper = True
    query, _ = _sign_in(client, provider)
    assert "signature" in query["sso_error"][0]
    provider.tamper = False

    provider.claims = {"aud": "someone-else"}
    query, _ = _sign_in(client, provider)
    assert "different application" in query["sso_error"][0]

    provider.claims = {"iss": "https://evil.example.com"}
    query, _ = _sign_in(client, provider)
    assert "different provider" in query["sso_error"][0]

    provider.claims = {"nonce": "wrong"}
    query, _ = _sign_in(client, provider)
    assert "matched to this browser" in query["sso_error"][0]

    back = client.get("/api/auth/sso/callback", params={"error": "access_denied"},
                      follow_redirects=False)
    assert "access_denied" in parse_qs(urlsplit(back.headers["location"]).query)["sso_error"][0]


def test_off_by_default(client: TestClient, admin_token: str):
    assert client.get("/api/auth/status").json()["sso_enabled"] is False
    assert client.get("/api/auth/sso/start", follow_redirects=False).status_code == 404
    assert client.post("/api/auth/sso/exchange",
                       json={"code": "x" * 20}).status_code == 401


def test_unreachable_provider(client: TestClient, admin_token: str, monkeypatch):
    oidc._discovery.clear()
    client.put("/api/server-settings", json={
        "sso_enabled": True, "sso_issuer": ISSUER, "sso_client_id": "shelf",
    }, headers=auth(admin_token))
    start = client.get("/api/auth/sso/start", follow_redirects=False)
    assert start.status_code == 303
    assert "could not be reached" in parse_qs(urlsplit(start.headers["location"]).query)["sso_error"][0]


def test_es256_tokens():
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    key = ec.generate_private_key(ec.SECP256R1())
    numbers = key.public_key().public_numbers()
    jwks = {"keys": [{"kty": "EC", "crv": "P-256", "kid": "e1",
                      "x": b64(numbers.x.to_bytes(32, "big")),
                      "y": b64(numbers.y.to_bytes(32, "big"))}]}
    claims = {"iss": ISSUER, "aud": ["shelf", "other"], "exp": time.time() + 60,
              "nonce": "n", "sub": "s"}
    head = b64(json.dumps({"alg": "ES256", "kid": "e1"}).encode())
    body = b64(json.dumps(claims).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    token = f"{head}.{body}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    cfg = oidc.Config(ISSUER, "shelf", "", "openid email", True, (), "SSO", 5)
    assert oidc.verify_id_token(token, jwks, cfg, "n")["sub"] == "s"
    with pytest.raises(oidc.SSOError):
        oidc.verify_id_token(token, {"keys": []}, cfg, "n")
    none_alg = b64(json.dumps({"alg": "none"}).encode())
    with pytest.raises(oidc.SSOError, match="unsupported"):
        oidc.verify_id_token(f"{none_alg}.{body}.", jwks, cfg, "n")
