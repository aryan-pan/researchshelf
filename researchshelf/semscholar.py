"""Semantic Scholar client details shared by every caller: the server's API
key header, pacing to the one-call-a-second allowance a key carries, and
paper lookups (``_http_get`` is the network call, stubbed in tests)."""

import logging
import threading
import time

import httpx

from . import server_settings

logger = logging.getLogger(__name__)

GRAPH = "https://api.semanticscholar.org/graph/v1"
KEYED_INTERVAL = 1.05

# What ``_http_get`` returns when Semantic Scholar has no such paper.
NOT_FOUND: dict = {}

_lock = threading.Lock()
_last = {"at": 0.0}


def headers() -> dict:
    key = server_settings.live("semantic_scholar_api_key")
    return {"x-api-key": key} if key else {}


def min_pause() -> float:
    """The shortest gap between calls this server's key allows (0 keyless)."""
    return KEYED_INTERVAL if server_settings.live("semantic_scholar_api_key") else 0.0


def _wait_turn() -> None:
    gap = min_pause()
    if not gap:
        return
    with _lock:
        wait = _last["at"] + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last["at"] = time.monotonic()


def paper_key(doi: str | None, arxiv_id: str | None) -> str | None:
    if arxiv_id:
        return f"ARXIV:{arxiv_id}"
    if doi:
        return f"DOI:{doi}"
    return None


def _http_get(url: str, params: dict, headers: dict, timeout: float) -> dict | None:
    try:
        resp = httpx.get(url, params=params, headers=headers, timeout=timeout)
        if resp.status_code == 404:
            return NOT_FOUND
        resp.raise_for_status()
        payload = resp.json()
        return payload if isinstance(payload, dict) else None
    except Exception as exc:
        logger.info("semantic scholar %s failed: %s", url, exc)
        return None


def paper(doi: str | None, arxiv_id: str | None, fields: str,
          timeout: float | None = None, missing=None) -> dict | None:
    """One paper's record with the given fields; ``missing`` when Semantic
    Scholar has no such paper, None on failure."""
    key = paper_key(doi, arxiv_id)
    if key is None:
        return None
    _wait_turn()
    if timeout is None:
        timeout = server_settings.live("external_timeout")
    record = _http_get(f"{GRAPH}/paper/{key}", {"fields": fields}, headers(), timeout)
    return missing if record is NOT_FOUND else record
