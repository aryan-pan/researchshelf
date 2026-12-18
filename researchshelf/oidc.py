"""Single sign-on with an OpenID Connect provider (Keycloak, Authentik,
Google Workspace, Microsoft Entra ID, Okta, …).

The authorization-code flow with PKCE, ``state`` and ``nonce``: ``begin``
records a short-lived login attempt and returns the provider URL to send
the browser to; ``finish`` exchanges the code, verifies the ID token's
signature (RS256/ES256 against the provider's JWKS), issuer, audience,
expiry and nonce, and maps the identity to an account. The browser then
trades a one-time code for a session, so no bearer token ever appears in
a URL. ``_get_json`` and ``_post_form`` are the only network calls.
"""

import base64
import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import OidcIdentity, OidcLogin, User
from .security import hash_password
from .server_settings import conf_value

logger = logging.getLogger(__name__)

LOGIN_TTL = timedelta(minutes=10)
CLOCK_SKEW = 120
_discovery: dict[str, tuple[float, dict]] = {}
DISCOVERY_TTL = 3600


class SSOError(Exception):
    """A sign-in that cannot complete; the message is shown to the person."""


@dataclass
class Config:
    issuer: str
    client_id: str
    client_secret: str
    scopes: str
    create_accounts: bool
    allowed_domains: tuple[str, ...]
    label: str
    timeout: float


def config(conf: dict) -> Config | None:
    """The provider settings, or None when single sign-on is off or incomplete."""
    if not conf_value(conf, "sso_enabled"):
        return None
    issuer = (conf_value(conf, "sso_issuer") or "").strip().rstrip("/")
    client_id = (conf_value(conf, "sso_client_id") or "").strip()
    if not issuer or not client_id:
        return None
    domains = tuple(
        d.strip().lower().lstrip("@")
        for d in (conf_value(conf, "sso_allowed_domains") or "").replace(";", ",").split(",")
        if d.strip()
    )
    return Config(
        issuer=issuer,
        client_id=client_id,
        client_secret=conf_value(conf, "sso_client_secret") or "",
        scopes=(conf_value(conf, "sso_scopes") or "openid email profile").strip(),
        create_accounts=bool(conf_value(conf, "sso_create_accounts")),
        allowed_domains=domains,
        label=(conf_value(conf, "sso_button_label") or "").strip() or "Sign in with SSO",
        timeout=float(conf_value(conf, "external_timeout")),
    )


def _get_json(url: str, timeout: float) -> dict | None:
    try:
        resp = httpx.get(url, timeout=timeout, headers={"Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("SSO request to %s failed: %s", url, exc)
        return None


def _post_form(url: str, data: dict, timeout: float) -> dict | None:
    try:
        resp = httpx.post(url, data=data, timeout=timeout, headers={"Accept": "application/json"})
        if resp.status_code >= 400:
            logger.warning("SSO token request failed: %s %s", resp.status_code, resp.text[:300])
            return None
        return resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("SSO token request failed: %s", exc)
        return None


def discover(cfg: Config) -> dict:
    cached = _discovery.get(cfg.issuer)
    if cached and time.monotonic() - cached[0] < DISCOVERY_TTL:
        return cached[1]
    meta = _get_json(f"{cfg.issuer}/.well-known/openid-configuration", cfg.timeout)
    needed = ("authorization_endpoint", "token_endpoint", "jwks_uri")
    if not meta or not all(meta.get(k) for k in needed):
        raise SSOError("The sign-in provider could not be reached. Try again later.")
    if meta.get("issuer", "").rstrip("/") != cfg.issuer:
        raise SSOError("The sign-in provider's address does not match its configuration.")
    _discovery[cfg.issuer] = (time.monotonic(), meta)
    return meta


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def begin(db: Session, cfg: Config, redirect_uri: str, return_to: str) -> str:
    """Record a login attempt; return the provider URL to send the browser to."""
    meta = discover(cfg)
    now = datetime.now(timezone.utc)
    db.execute(delete(OidcLogin).where(OidcLogin.created_at < (now - LOGIN_TTL).replace(tzinfo=None)))
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    db.add(OidcLogin(
        state=state, nonce=nonce, verifier=verifier, redirect_uri=redirect_uri,
        return_to=return_to if return_to.startswith("/") and not return_to.startswith("//") else "/",
        created_at=now,
    ))
    db.commit()
    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": redirect_uri,
        "scope": cfg.scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    return f"{meta['authorization_endpoint']}?{urlencode(params)}"


def _public_key(jwk: dict):
    if jwk.get("kty") == "RSA":
        n = int.from_bytes(_b64url_decode(jwk["n"]), "big")
        e = int.from_bytes(_b64url_decode(jwk["e"]), "big")
        return rsa.RSAPublicNumbers(e, n).public_key()
    if jwk.get("kty") == "EC" and jwk.get("crv") == "P-256":
        x = int.from_bytes(_b64url_decode(jwk["x"]), "big")
        y = int.from_bytes(_b64url_decode(jwk["y"]), "big")
        return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
    return None


def verify_id_token(token: str, jwks: dict, cfg: Config, nonce: str) -> dict:
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        header = json.loads(_b64url_decode(head_b64))
        claims = json.loads(_b64url_decode(body_b64))
        signature = _b64url_decode(sig_b64)
    except (ValueError, TypeError) as exc:
        raise SSOError("The sign-in provider sent an unreadable identity token.") from exc
    alg = header.get("alg")
    if alg not in ("RS256", "ES256"):
        raise SSOError("The sign-in provider signs with an unsupported algorithm.")
    keys = [k for k in jwks.get("keys", []) if not header.get("kid") or k.get("kid") == header["kid"]]
    signed = f"{head_b64}.{body_b64}".encode()
    verified = False
    for jwk in keys:
        key = _public_key(jwk)
        try:
            if alg == "RS256" and isinstance(key, rsa.RSAPublicKey):
                key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
                verified = True
            elif alg == "ES256" and isinstance(key, ec.EllipticCurvePublicKey) and len(signature) == 64:
                der = encode_dss_signature(
                    int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
                )
                key.verify(der, signed, ec.ECDSA(hashes.SHA256()))
                verified = True
        except InvalidSignature:
            continue
        if verified:
            break
    if not verified:
        raise SSOError("The identity token's signature did not check out.")
    now = time.time()
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if str(claims.get("iss", "")).rstrip("/") != cfg.issuer:
        raise SSOError("The identity token came from a different provider.")
    if cfg.client_id not in audiences:
        raise SSOError("The identity token was issued for a different application.")
    if float(claims.get("exp", 0)) < now - CLOCK_SKEW:
        raise SSOError("The sign-in took too long. Try again.")
    if claims.get("nonce") != nonce:
        raise SSOError("The sign-in could not be matched to this browser. Try again.")
    return claims


def _account_for(db: Session, cfg: Config, claims: dict) -> User:
    subject = str(claims.get("sub") or "")
    if not subject:
        raise SSOError("The sign-in provider did not say who you are.")
    identity = db.scalar(
        select(OidcIdentity).where(
            OidcIdentity.issuer == cfg.issuer, OidcIdentity.subject == subject
        )
    )
    if identity is not None:
        user = db.get(User, identity.user_id)
        if user is not None:
            return user
        db.delete(identity)
        db.flush()
    email = str(claims.get("email") or "").strip().lower()
    if not email or claims.get("email_verified") is False:
        raise SSOError("Your sign-in provider did not share a verified email address.")
    domain = email.rsplit("@", 1)[-1]
    if cfg.allowed_domains and domain not in cfg.allowed_domains:
        raise SSOError(f"Accounts from {domain} can't sign in to this server.")
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        if not cfg.create_accounts:
            raise SSOError(
                "There is no account for this email here. Ask an admin to create one."
            )
        name = str(claims.get("name") or claims.get("preferred_username") or email.split("@")[0])
        # No password: this account signs in through the provider. A random
        # one keeps the column's meaning without being usable.
        user = User(email=email, name=name[:255], password_hash=hash_password(secrets.token_urlsafe(32)))
        db.add(user)
        db.flush()
    db.add(OidcIdentity(issuer=cfg.issuer, subject=subject, user_id=user.id))
    return user


def finish(db: Session, cfg: Config, state: str, code: str) -> OidcLogin:
    """Complete a login attempt; the returned row carries the one-time
    exchange code the browser trades for a session."""
    attempt = db.get(OidcLogin, state) if state else None
    now = datetime.now(timezone.utc)
    if attempt is None or attempt.user_id is not None:
        raise SSOError("This sign-in link has expired or was already used. Try again.")
    created = attempt.created_at.replace(tzinfo=timezone.utc)
    if now - created > LOGIN_TTL:
        db.delete(attempt)
        db.commit()
        raise SSOError("The sign-in took too long. Try again.")
    meta = discover(cfg)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": attempt.redirect_uri,
        "client_id": cfg.client_id,
        "code_verifier": attempt.verifier,
    }
    if cfg.client_secret:
        form["client_secret"] = cfg.client_secret
    tokens = _post_form(meta["token_endpoint"], form, cfg.timeout)
    if not tokens or not tokens.get("id_token"):
        raise SSOError("The sign-in provider did not confirm the sign-in. Try again.")
    jwks = _get_json(meta["jwks_uri"], cfg.timeout) or {}
    claims = verify_id_token(tokens["id_token"], jwks, cfg, attempt.nonce)
    user = _account_for(db, cfg, claims)
    attempt.user_id = user.id
    attempt.exchange_code = secrets.token_urlsafe(32)
    attempt.created_at = now
    db.commit()
    return attempt


def exchange(db: Session, code: str) -> int | None:
    """Trade a one-time code from ``finish`` for the user id (once)."""
    if not code:
        return None
    attempt = db.scalar(select(OidcLogin).where(OidcLogin.exchange_code == code))
    if attempt is None or attempt.user_id is None:
        return None
    fresh = datetime.now(timezone.utc) - attempt.created_at.replace(tzinfo=timezone.utc) <= LOGIN_TTL
    user_id = attempt.user_id
    db.delete(attempt)
    db.commit()
    return user_id if fresh else None
