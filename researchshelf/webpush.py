"""Web Push to members' browsers: VAPID identity (RFC 8292) and payload
encryption (RFC 8291, ``aes128gcm``), so the browser vendor's push service
relays notifications it cannot read. ``_post`` is the one network call.

The server's signing key lives in the database (``vapid_keys``) so it is
backed up and restored with everything else: a new key would silently
invalidate every existing subscription.
"""

import base64
import json
import os
import time
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import VapidKey

# Browser vendors' push services. Endpoints elsewhere are refused, so a
# member cannot make the server send requests to hosts of their choosing.
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)
MAX_PAYLOAD = 3000
RECORD_SIZE = 4096


class SubscriptionGone(Exception):
    """The push service says the subscription no longer exists."""


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def endpoint_allowed(endpoint: str) -> bool:
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        return False
    return any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


def _private_key(db: Session) -> ec.EllipticCurvePrivateKey:
    row = db.scalar(select(VapidKey).order_by(VapidKey.id))
    if row is None:
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        row = VapidKey(private_pem=pem)
        db.add(row)
        db.commit()
    return serialization.load_pem_private_key(row.private_pem.encode(), password=None)


def _raw_public(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def public_key(db: Session) -> str:
    """The application server key browsers subscribe with (base64url)."""
    return b64url(_raw_public(_private_key(db).public_key()))


def encrypt(payload: bytes, p256dh: str, auth: str) -> bytes:
    """One ``aes128gcm`` record for the subscription's keys (RFC 8291)."""
    ua_public = b64url_decode(p256dh)
    auth_secret = b64url_decode(auth)
    receiver = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    sender = ec.generate_private_key(ec.SECP256R1())
    as_public = _raw_public(sender.public_key())
    shared = sender.exchange(ec.ECDH(), receiver)
    ikm = HKDF(
        hashes.SHA256(), 32, salt=auth_secret,
        info=b"WebPush: info\x00" + ua_public + as_public,
    ).derive(shared)
    salt = os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt=salt,
               info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt=salt,
                 info=b"Content-Encoding: nonce\x00").derive(ikm)
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    header = salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return header + body


def vapid_authorization(db: Session, endpoint: str, subject: str) -> str:
    key = _private_key(db)
    parts = urlsplit(endpoint)
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "exp": int(time.time()) + 12 * 3600,
        "sub": subject,
    }
    signing_input = (
        b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        + "."
        + b64url(json.dumps(claims, separators=(",", ":")).encode())
    )
    r, s = decode_dss_signature(key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    token = f"{signing_input}.{b64url(signature)}"
    return f"vapid t={token}, k={b64url(_raw_public(key.public_key()))}"


def message(title: str, body: str, url: str) -> bytes:
    """The JSON the service worker shows, kept under the push size limit."""
    data = {"title": title[:200], "body": body, "url": url or "/"}
    raw = json.dumps(data, ensure_ascii=False).encode()
    while len(raw) > MAX_PAYLOAD and data["body"]:
        data["body"] = data["body"][: max(0, len(data["body"]) - 200)].rstrip() + "…"
        if data["body"] == "…":
            data["body"] = ""
        raw = json.dumps(data, ensure_ascii=False).encode()
    return raw


def _post(endpoint: str, headers: dict, body: bytes, timeout: float) -> int:
    return httpx.post(endpoint, headers=headers, content=body, timeout=timeout).status_code


def send(
    db: Session, endpoint: str, p256dh: str, auth: str, payload: bytes,
    subject: str, timeout: float,
) -> None:
    """Deliver one encrypted message; raises ``SubscriptionGone`` when the
    browser has unsubscribed, ``RuntimeError`` on other refusals."""
    if not endpoint_allowed(endpoint):
        raise RuntimeError("Not a browser push service address")
    headers = {
        "Authorization": vapid_authorization(db, endpoint, subject),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": "86400",
        "Urgency": "normal",
    }
    status = _post(endpoint, headers, encrypt(payload, p256dh, auth), timeout)
    if status in (404, 410):
        raise SubscriptionGone()
    if status >= 400:
        raise RuntimeError(f"The push service refused the message (HTTP {status})")
