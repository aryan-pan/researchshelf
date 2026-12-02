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

from urllib.parse import urlsplit

import httpx

from .server_settings import conf_value
from .settings_registry import SECRET_MASK, is_masked, is_private_host, mask_secret

__all__ = ["SECRET_MASK", "is_masked", "mask_secret"]

PROVIDERS = ("ollama", "openai_compatible")
PROVIDER_LABELS = {"ollama": "Ollama", "openai_compatible": "OpenAI-compatible endpoint"}
OLLAMA_DEFAULT_URL = "http://localhost:11434"


class LLMError(RuntimeError):
    """A failure worth telling the writer about, already in plain language."""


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
    # A bare single-label name ("ollama") is a container or LAN host.
    return not is_private_host(endpoint_host(conf))


def max_tokens(conf: dict[str, str]) -> int:
    return conf_value(conf, "llm_max_tokens")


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
    temperature = conf_value(conf, "llm_temperature")
    if provider == "ollama":
        url = f"{root}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens(conf),
                # Ollama's own default window silently truncates long prompts.
                "num_ctx": conf_value(conf, "llm_context_tokens"),
            },
        }
    else:
        url = root if root.endswith("/chat/completions") else f"{root}/chat/completions"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens(conf),
        }
        if conf.get("llm_api_key"):
            headers["Authorization"] = f"Bearer {conf['llm_api_key']}"

    try:
        data = _post_json(url, payload, headers, conf_value(conf, "llm_timeout"))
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


def embedding_model(conf: dict[str, str]) -> str:
    return (conf.get("embedding_model") or "").strip()


def embeddings_ready(conf: dict[str, str]) -> tuple[bool, str]:
    """Is semantic search configured? It uses the writing assistant's
    endpoint with its own embedding model."""
    ready, reason = readiness(conf)
    if not ready:
        return False, reason
    if not embedding_model(conf):
        return False, (
            "Semantic search is off on this server. An admin can turn it on by "
            "naming an embedding model under Settings → Server → Writing "
            "assistant (for example nomic-embed-text with Ollama)."
        )
    return True, ""


def embed(conf: dict[str, str], texts: list[str]) -> list[list[float]]:
    """Embed texts with the configured embedding model, one vector per text.
    Raises LLMError with a message fit to show."""
    ready, reason = embeddings_ready(conf)
    if not ready:
        raise LLMError(reason)
    if not texts:
        return []
    root = base_url(conf)
    model = embedding_model(conf)
    headers: dict[str, str] = {}
    if conf["llm_provider"] == "ollama":
        url, payload = f"{root}/api/embed", {"model": model, "input": texts}
    else:
        url = root if root.endswith("/embeddings") else f"{root}/embeddings"
        payload = {"model": model, "input": texts}
        if conf.get("llm_api_key"):
            headers["Authorization"] = f"Bearer {conf['llm_api_key']}"
    try:
        data = _post_json(url, payload, headers, conf_value(conf, "llm_timeout"))
    except httpx.TimeoutException as exc:
        raise LLMError(f"The embedding model at {root} took too long to answer.") from exc
    except httpx.HTTPStatusError as exc:
        raise LLMError(
            f"The embedding endpoint answered {exc.response.status_code}. Check that "
            f"the model “{model}” exists there."
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise LLMError(f"Couldn't reach the embedding endpoint at {root}.") from exc
    if conf["llm_provider"] == "ollama":
        vectors = data.get("embeddings")
    else:
        vectors = [item.get("embedding") for item in data.get("data") or []]
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise LLMError("The embedding endpoint returned an unexpected answer.")
    return [[float(x) for x in v] for v in vectors]
