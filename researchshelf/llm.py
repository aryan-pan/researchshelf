"""Language-model client for writing assistance — self-hosted first.

Two providers, both optional and off by default:

- **ollama** — a model served by Ollama, normally on the server itself
  (``http://localhost:11434``). Recommended: unpublished work stays on
  hardware the lab controls.
- **openai_compatible** — any endpoint speaking the OpenAI chat-completions
  protocol: llama.cpp server, vLLM, LM Studio, or a hosted API. The base URL
  is the API root (``http://host:8080/v1``); the API key is optional.

When the endpoint is not on this machine or a private network, drafting
sends the selected papers' metadata and abstracts plus the writer's own
notes and highlights to it; ``is_remote`` drives the disclosure the
Settings page, the setup checklist and the drafting dialog show.
"""

import ipaddress
from urllib.parse import urlsplit

import httpx

PROVIDERS = ("ollama", "openai_compatible")
PROVIDER_LABELS = {"ollama": "Ollama", "openai_compatible": "OpenAI-compatible endpoint"}
OLLAMA_DEFAULT_URL = "http://localhost:11434"
DEFAULT_MAX_TOKENS = 1200
MIN_TOKENS, MAX_TOKENS = 100, 8000
REQUEST_TIMEOUT = 300.0  # local models on CPU are slow; a draft is one request
OLLAMA_CONTEXT = 8192  # Ollama's default window silently truncates long prompts

SECRET_MASK = "••••••••"
_LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".internal", ".home.arpa")


class LLMError(RuntimeError):
    """A failure worth telling the writer about, already in plain language."""


def mask_secret(value: str) -> str:
    """What the browser sees of a stored key: enough to recognize it."""
    if not value:
        return ""
    return SECRET_MASK + value[-4:] if len(value) > 8 else SECRET_MASK


def is_masked(value: str) -> bool:
    return value.startswith(SECRET_MASK)


def base_url(conf: dict[str, str]) -> str:
    url = (conf.get("llm_base_url") or "").strip().rstrip("/")
    if not url and conf.get("llm_provider") == "ollama":
        return OLLAMA_DEFAULT_URL
    return url


def endpoint_host(conf: dict[str, str]) -> str:
    return urlsplit(base_url(conf)).hostname or ""


def is_remote(conf: dict[str, str]) -> bool:
    """True when the configured endpoint is neither this machine nor a
    private-network address — i.e. drafting context leaves the lab."""
    if not conf.get("llm_provider"):
        return False
    host = endpoint_host(conf).lower()
    if not host:
        return False
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        # A bare single-label name ("ollama") is a container or LAN host.
        return "." in host
    return not (addr.is_loopback or addr.is_private or addr.is_link_local)


def max_tokens(conf: dict[str, str]) -> int:
    try:
        value = int(conf.get("llm_max_tokens") or DEFAULT_MAX_TOKENS)
    except ValueError:
        value = DEFAULT_MAX_TOKENS
    return max(MIN_TOKENS, min(MAX_TOKENS, value))


def readiness(conf: dict[str, str]) -> tuple[bool, str]:
    """Is drafting configured? Returns (ready, reason). One definition for
    both the drafting endpoint and the admin setup checklist."""
    provider = conf.get("llm_provider", "")
    if not provider:
        return False, (
            "Drafting is off on this server. An admin can turn it on under "
            "Settings → Server → Writing assistant, ideally with a local "
            "Ollama model."
        )
    if provider not in PROVIDERS:
        return False, f"Unknown writing-assistant provider “{provider}”."
    if not base_url(conf):
        return False, (
            "The writing assistant needs the endpoint's base URL (for example "
            "http://localhost:8080/v1). An admin can add it under Settings → "
            "Server → Writing assistant."
        )
    if urlsplit(base_url(conf)).scheme not in ("http", "https"):
        return False, "The writing assistant's base URL must start with http:// or https://."
    if not (conf.get("llm_model") or "").strip():
        return False, (
            "The writing assistant has no model name. An admin can set one "
            "under Settings → Server → Writing assistant (e.g. llama3.1:8b)."
        )
    return True, ""


def _post_json(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    resp = httpx.post(url, json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def complete(conf: dict[str, str], system: str, prompt: str) -> str:
    """One chat completion with the configured provider. Raises LLMError
    with a message fit to show the writer."""
    ready, reason = readiness(conf)
    if not ready:
        raise LLMError(reason)
    provider = conf["llm_provider"]
    model = conf["llm_model"].strip()
    root = base_url(conf)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]
    headers: dict[str, str] = {}
    if provider == "ollama":
        url = f"{root}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": 0.3,
                "num_predict": max_tokens(conf),
                "num_ctx": OLLAMA_CONTEXT,
            },
        }
    else:
        url = root if root.endswith("/chat/completions") else f"{root}/chat/completions"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": max_tokens(conf),
        }
        if conf.get("llm_api_key"):
            headers["Authorization"] = f"Bearer {conf['llm_api_key']}"

    try:
        data = _post_json(url, payload, headers, REQUEST_TIMEOUT)
    except httpx.TimeoutException as exc:
        raise LLMError(
            f"The model at {root} took too long to answer. A smaller model or "
            "fewer papers may help."
        ) from exc
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        hint = {
            401: " The API key was rejected.",
            403: " The API key was rejected.",
            404: f" Check the base URL and that the model “{model}” exists there"
            + (f" (ollama pull {model})." if provider == "ollama" else "."),
        }.get(code, "")
        raise LLMError(f"The model at {root} answered with an error (HTTP {code}).{hint}") from exc
    except httpx.HTTPError as exc:
        raise LLMError(
            f"Couldn't reach the model at {root}. Is the server running and "
            "reachable from ResearchShelf?"
        ) from exc
    except ValueError as exc:
        raise LLMError(f"The model at {root} sent a response that isn't JSON.") from exc

    try:
        if provider == "ollama":
            text = data["message"]["content"]
        else:
            text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"The model at {root} sent a response in an unexpected shape.") from exc
    if not isinstance(text, str) or not text.strip():
        raise LLMError(f"The model at {root} returned an empty draft.")
    return text
