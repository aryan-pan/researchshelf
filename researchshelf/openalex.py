"""The one OpenAlex client: every OpenAlex call (discovery, Find papers,
alerts, integrity, the scholarly cache) goes through `get`.

OpenAlex meters usage per key per UTC day: single-record lookups are free,
list/filter calls cost $0.0001, searches $0.001. A free key gets $1 a day;
without one the allowance is a tenth of that. `get` sends the server's key,
keeps a running total of what today's calls cost (from OpenAlex's
``X-RateLimit-Credits-Used`` header, estimated when absent), refuses paid
calls once the admin's daily budget is spent, and pauses until midnight UTC
when OpenAlex itself reports the budget exhausted. Free lookups keep working
under the admin's budget, but not when OpenAlex has paused the key.

``_http_get`` is the network call (stubbed in tests).
"""

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx

from . import server_settings

logger = logging.getLogger(__name__)

BASE = "https://api.openalex.org"
SEARCH_COST = 0.001
LIST_COST = 0.0001
# A path naming one entity (/works/W123, /works/doi:10.1/x, /authors/A1)
# is a free single-record lookup.
_SINGLE = re.compile(r"^/(works|authors|sources|institutions|topics|funders|publishers)/.+$")


class _State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.day = ""
        self.spent = 0.0
        self.calls = 0
        self.remaining: float | None = None
        self.limit: float | None = None
        self.paused_until: datetime | None = None
        self.problem = ""


_state = _State()
_local = threading.local()


def last_reason() -> str:
    """Why this thread's most recent `get` returned nothing ("" when it
    answered), in words a member can act on."""
    return getattr(_local, "reason", "")


def _fail(reason: str) -> None:
    _local.reason = reason
    return None


def _today(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


def _next_midnight(now: datetime) -> datetime:
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def estimated_cost(path: str, params: dict) -> float:
    if _SINGLE.match(path) and "filter" not in params and "search" not in params:
        return 0.0
    if params.get("search") or ".search" in str(params.get("filter") or ""):
        return SEARCH_COST
    return LIST_COST


def _roll(now: datetime) -> None:
    if _state.day != _today(now):
        _state.day = _today(now)
        _state.spent = 0.0
        _state.calls = 0
        _state.remaining = None
    if _state.paused_until and now >= _state.paused_until:
        _state.paused_until = None


def reset() -> None:
    """Forget today's usage (tests; an admin changing the key)."""
    with _state.lock:
        _state.day = ""
        _state.paused_until = None
        _state.problem = ""
        _roll(datetime.now(timezone.utc))


def status() -> dict:
    """What the admin sees next to the OpenAlex services."""
    now = datetime.now(timezone.utc)
    with _state.lock:
        _roll(now)
        return {
            "spent_usd": round(_state.spent, 4),
            "calls": _state.calls,
            "remaining_usd": _state.remaining,
            "paused_until": _state.paused_until,
            "problem": _state.problem,
        }


def note() -> str:
    """One line for the outbound-services page."""
    info = status()
    budget = server_settings.live("openalex_daily_budget_cents") / 100
    if info["problem"]:
        return info["problem"]
    if info["paused_until"]:
        return "Paused until midnight UTC: today's OpenAlex budget is spent."
    if not info["calls"]:
        return f"No calls yet today. Daily budget ${budget:.2f}."
    text = f"Today: {info['calls']} calls, ${info['spent_usd']:.3f} of ${budget:.2f}"
    if info["remaining_usd"] is not None:
        text += f" (OpenAlex reports ${info['remaining_usd']:.3f} left on the key)"
    return text + "."


def _http_get(url: str, params: dict, headers: dict, timeout: float):
    return httpx.get(url, params=params, headers=headers, timeout=timeout)


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _record(resp, cost: float, now: datetime) -> None:
    headers = getattr(resp, "headers", None) or {}
    used = _float(headers.get("X-RateLimit-Credits-Used"))
    with _state.lock:
        _roll(now)
        _state.calls += 1
        _state.spent += cost if used is None else used
        remaining = _float(headers.get("X-RateLimit-Remaining"))
        if remaining is not None:
            _state.remaining = remaining


def _pause(resp, now: datetime) -> None:
    reset_in = _float((getattr(resp, "headers", None) or {}).get("X-RateLimit-Reset"))
    until = now + timedelta(seconds=reset_in) if reset_in else _next_midnight(now)
    with _state.lock:
        _state.paused_until = until
    logger.warning("OpenAlex daily budget exhausted; pausing until %s", until.isoformat())


def _reason(resp) -> str:
    try:
        return str((resp.json() or {}).get("reason") or "")
    except Exception:
        return ""


def get(path: str, params: dict | None = None, timeout: float | None = None,
        missing=None) -> dict | None:
    """GET an OpenAlex API path (``/works``, ``/works/doi:…``); the JSON,
    ``missing`` on a 404, or None on any failure or when the budget forbids
    the call."""
    params = dict(params or {})
    _local.reason = ""
    now = datetime.now(timezone.utc)
    cost = estimated_cost(path, params)
    budget = server_settings.live("openalex_daily_budget_cents") / 100
    with _state.lock:
        _roll(now)
        if _state.paused_until:
            return _fail("Today's OpenAlex allowance is used up. It resets at midnight UTC.")
        if cost and _state.spent + cost > budget + 1e-9:
            logger.info("OpenAlex daily budget of $%.2f reached; skipping %s", budget, path)
            return _fail("This server's daily OpenAlex budget is spent. It resets at "
                         "midnight UTC; an admin can raise it in Settings.")
    email = server_settings.live("contact_email")
    if email:
        params["mailto"] = email
    headers = {"User-Agent": "researchshelf (https://github.com/aryan-pan/researchshelf)"}
    key = server_settings.live("openalex_api_key")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if timeout is None:
        timeout = server_settings.live("external_timeout")
    for attempt in range(2):
        try:
            resp = _http_get(f"{BASE}{path}", params, headers, timeout)
        except Exception as exc:
            logger.info("openalex %s failed: %s", path, exc)
            return _fail("Couldn't reach OpenAlex. Check the server's internet connection.")
        if resp is None:
            return _fail("Couldn't reach OpenAlex.")
        if resp.status_code == 429:
            reason = _reason(resp)
            if reason == "daily_budget":
                _pause(resp, now)
                return _fail("Today's OpenAlex allowance is used up. It resets at midnight UTC.")
            wait = _float(resp.headers.get("Retry-After")) or 1.0
            if attempt == 0 and wait <= 3:
                time.sleep(wait)
                continue
            logger.info("openalex %s rate-limited (%s)", path, reason or "429")
            return _fail("OpenAlex is limiting requests right now. Try again in a minute.")
        _record(resp, cost, now)
        if resp.status_code == 403 and _reason(resp) == "key_not_activated":
            with _state.lock:
                _state.problem = ("The OpenAlex key isn't activated yet: click the link "
                                  "OpenAlex emailed when the key was requested.")
                return _fail(_state.problem)
        if resp.status_code == 404:
            return missing
        try:
            resp.raise_for_status()
            with _state.lock:
                _state.problem = ""
            return resp.json()
        except Exception as exc:
            logger.info("openalex %s failed: %s", path, exc)
            if resp.status_code in (401, 403):
                return _fail(
                    "OpenAlex rejected the server's API key. An admin can check it in Settings."
                    if key else
                    "OpenAlex asked for an API key. An admin can add a free one in Settings."
                )
            return _fail(f"OpenAlex answered with an error ({resp.status_code}).")
    return _fail("Couldn't reach OpenAlex.")
