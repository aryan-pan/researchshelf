"""Language-model client for the AI features — self-hosted first.

Server-wide providers, all optional and off by default:

- **ollama** — a model served by Ollama, normally on the server itself
  (``http://localhost:11434``). Recommended: unpublished work stays on
  hardware the lab controls.
- **openai_compatible** — any endpoint speaking the OpenAI chat-completions
  protocol: llama.cpp server, vLLM, LM Studio, OpenRouter or a hosted API.
  The base URL is the API root (``http://host:8080/v1``); the key is optional.
- **openai** — the OpenAI API with an API key.
- **anthropic** — the Claude API with an API key, through the official SDK.

A member may also connect their own model (``ai_connections``): a Claude or
OpenAI API key, or their ChatGPT plan (``chatgpt.py``). ``for_user`` lays
that connection over the server settings as ``member_ai_*`` keys; chat
features read the effective choice through ``chat_config``, while
embeddings always use the server's own endpoint.

When the endpoint is not on this machine or a private network, drafting
sends the selected papers' metadata and abstracts plus the writer's own
notes and highlights to it; ``is_remote`` drives the disclosure the
Settings page, the setup checklist and the drafting dialog show.
"""

import base64
from dataclasses import dataclass
from urllib.parse import urlsplit

import anthropic
import httpx

from .server_settings import conf_value
from .settings_registry import SECRET_MASK, is_masked, is_private_host, mask_secret

__all__ = ["SECRET_MASK", "is_masked", "mask_secret"]


PROVIDERS = ("ollama", "openai_compatible", "openai", "anthropic")
PROVIDER_LABELS = {
    "ollama": "Ollama",
    "openai_compatible": "OpenAI-compatible endpoint",
    "openai": "OpenAI",
    "anthropic": "Claude",
    "chatgpt": "ChatGPT plan",
}
OLLAMA_DEFAULT_URL = "http://localhost:11434"
OPENAI_URL = "https://api.openai.com/v1"
ANTHROPIC_URL = "https://api.anthropic.com"
CLAUDE_DEFAULT_MODEL = "claude-opus-5-5"
# Models that accept the server-side refusal fallback.
CLAUDE_FALLBACK_MODELS = (
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
)
# Room for the model's own reasoning on top of the answer's length.
CLAUDE_THINKING_ROOM = 8000


class LLMError(RuntimeError):
    """A failure worth telling the writer about, already in plain language."""


@dataclass
class Chat:
    """The model a chat feature talks to: the member's own connection when
    they have one, otherwise the server's."""

    provider: str
    base_url: str
    model: str
    api_key: str
    member: bool


def _server_base_url(conf: dict[str, str]) -> str:
    url = (conf.get("llm_base_url") or "").strip().rstrip("/")
    if url:
        return url
    return {
        "ollama": OLLAMA_DEFAULT_URL,
        "openai": OPENAI_URL,
        "anthropic": ANTHROPIC_URL,
    }.get(conf.get("llm_provider", ""), "")


def chat_config(conf: dict[str, str]) -> Chat:
    member = conf.get("member_ai_provider") or ""
    if member:
        return Chat(
            provider=member,
            base_url=OPENAI_URL if member in ("openai", "chatgpt") else ANTHROPIC_URL,
            model=(conf.get("member_ai_model") or "").strip()
            or (CLAUDE_DEFAULT_MODEL if member == "anthropic" else ""),
            api_key=conf.get("member_ai_key") or "",
            member=True,
        )
    provider = conf.get("llm_provider", "")
    return Chat(
        provider=provider,
        base_url=_server_base_url(conf),
        model=(conf.get("llm_model") or "").strip()
        or (CLAUDE_DEFAULT_MODEL if provider == "anthropic" else ""),
        api_key=conf.get("llm_api_key") or "",
        member=False,
    )


def base_url(conf: dict[str, str]) -> str:
    return chat_config(conf).base_url


def model_name(conf: dict[str, str]) -> str:
    return chat_config(conf).model


def provider_label(conf: dict[str, str]) -> str:
    chat = chat_config(conf)
    return PROVIDER_LABELS.get(chat.provider, chat.provider)


def endpoint_host(conf: dict[str, str]) -> str:
    return urlsplit(base_url(conf)).hostname or ""


def is_remote(conf: dict[str, str]) -> bool:
    """True when the model is neither on this machine nor on a private
    network — i.e. the context sent to it leaves the lab."""
    chat = chat_config(conf)
    if not chat.provider:
        return False
    # A bare single-label name ("ollama") is a container or LAN host.
    return not is_private_host(endpoint_host(conf))


def max_tokens(conf: dict[str, str]) -> int:
    return conf_value(conf, "llm_max_tokens")


def readiness(conf: dict[str, str]) -> tuple[bool, str]:
    """Is an AI model available to this caller? Returns (ready, reason). One
    definition for every AI feature and the admin setup checklist."""
    chat = chat_config(conf)
    if chat.member:
        if not chat.api_key:
            return False, (
                "Your AI connection needs to be set up again under Settings → "
                "AI connection."
            )
        if not chat.model:
            return False, "Choose a model under Settings → AI connection."
        return True, ""
    return _server_readiness(conf)


def _server_readiness(conf: dict[str, str]) -> tuple[bool, str]:
    provider = conf.get("llm_provider", "")
    if not provider:
        return False, (
            "AI features are off on this server. An admin can turn them on "
            "under Settings → Server → AI & writing assistant, ideally with a local "
            "Ollama model"
            + (
                ", or you can connect your own under Settings → AI connection."
                if conf_value(conf, "ai_member_connections") else "."
            )
        )
    if provider not in PROVIDERS:
        return False, f"Unknown writing-assistant provider “{provider}”."
    if provider in ("openai", "anthropic") and not conf.get("llm_api_key"):
        return False, (
            f"The {PROVIDER_LABELS[provider]} provider needs an API key. An admin "
            "can add it under Settings → Server → AI & writing assistant."
        )
    if not _server_base_url(conf):
        return False, (
            "The writing assistant needs the endpoint's base URL (for example "
            "http://localhost:8080/v1). An admin can add it under Settings → "
            "Server → AI & writing assistant."
        )
    if urlsplit(_server_base_url(conf)).scheme not in ("http", "https"):
        return False, "The writing assistant's base URL must start with http:// or https://."
    if not chat_config({**conf, "member_ai_provider": ""}).model:
        return False, (
            "The writing assistant has no model name. An admin can set one "
            "under Settings → Server → AI & writing assistant (e.g. llama3.1:8b)."
        )
    return True, ""


def _post_json(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    resp = httpx.post(url, json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def _anthropic_message(chat: Chat, params: dict, timeout: float) -> dict:
    """One Messages API call through the official SDK (streamed, so long
    answers don't hit HTTP timeouts). Returns ``{"text", "stop_reason"}``;
    raises LLMError with a message fit to show."""
    client = anthropic.Anthropic(
        api_key=chat.api_key,
        base_url=chat.base_url or None,
        timeout=timeout,
        max_retries=2,
    )
    try:
        if params["model"] in CLAUDE_FALLBACK_MODELS:
            with client.beta.messages.stream(
                **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
            ) as stream:
                message = stream.get_final_message()
        else:
            with client.messages.stream(**params) as stream:
                message = stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise LLMError("Claude rejected the API key.") from exc
    except anthropic.PermissionDeniedError as exc:
        raise LLMError("This Claude API key may not use that model.") from exc
    except anthropic.NotFoundError as exc:
        raise LLMError(f"Claude has no model called “{params['model']}”.") from exc
    except anthropic.RateLimitError as exc:
        raise LLMError("Claude's rate limit was reached. Try again in a minute.") from exc
    except anthropic.APITimeoutError as exc:
        raise LLMError("Claude took too long to answer.") from exc
    except anthropic.APIStatusError as exc:
        raise LLMError(f"Claude answered with an error (HTTP {exc.status_code}).") from exc
    except anthropic.APIConnectionError as exc:
        raise LLMError("Couldn't reach the Claude API.") from exc
    text = "".join(b.text for b in message.content if getattr(b, "type", "") == "text")
    return {"text": text, "stop_reason": message.stop_reason or ""}


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _complete_anthropic(
    conf: dict[str, str], chat: Chat, system: str, prompt: str, image: bytes | None
) -> str:
    content: str | list = prompt
    if image is not None:
        content = [
            {"type": "image",
             "source": {"type": "base64", "media_type": "image/png", "data": _b64(image)}},
            {"type": "text", "text": prompt},
        ]
    params = {
        "model": chat.model,
        "max_tokens": max_tokens(conf) + CLAUDE_THINKING_ROOM,
        "system": system,
        "messages": [{"role": "user", "content": content}],
    }
    effort = conf_value(conf, "llm_effort")
    if effort:
        params["output_config"] = {"effort": effort}
    result = _anthropic_message(chat, params, conf_value(conf, "llm_timeout"))
    if result["stop_reason"] == "refusal":
        raise LLMError("Claude declined this request.")
    if not result["text"].strip():
        raise LLMError("Claude returned an empty answer.")
    return result["text"]


def complete(
    conf: dict[str, str], system: str, prompt: str, image: bytes | None = None
) -> str:
    """One chat completion with the caller's model, optionally about a PNG
    image (the model must read images). Raises LLMError with a message fit
    to show."""
    ready, reason = readiness(conf)
    if not ready:
        raise LLMError(reason)
    chat = chat_config(conf)
    if chat.provider == "anthropic":
        return _complete_anthropic(conf, chat, system, prompt, image)
    if chat.provider == "chatgpt":
        from . import chatgpt

        return chatgpt.respond(chat.api_key, chat.model, system, prompt,
                               conf_value(conf, "llm_timeout"), image=image)
    provider, model, root = chat.provider, chat.model, chat.base_url
    user: dict = {"role": "user", "content": prompt}
    if image is not None and provider == "ollama":
        user["images"] = [_b64(image)]
    elif image is not None:
        user["content"] = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_b64(image)}"}},
        ]
    messages = [{"role": "system", "content": system}, user]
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
        payload = {"model": model, "messages": messages}
        if provider == "openai":
            # Current OpenAI models take a completion budget and their own sampling.
            payload["max_completion_tokens"] = max_tokens(conf) + CLAUDE_THINKING_ROOM
        else:
            payload["temperature"] = temperature
            payload["max_tokens"] = max_tokens(conf)
        if chat.api_key:
            headers["Authorization"] = f"Bearer {chat.api_key}"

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
            429: " The rate limit or quota was reached.",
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
        raise LLMError(f"The model at {root} returned an empty answer.")
    return text


def embedding_model(conf: dict[str, str]) -> str:
    return (conf.get("embedding_model") or "").strip()


def embeddings_ready(conf: dict[str, str]) -> tuple[bool, str]:
    """Is semantic search configured? It uses the writing assistant's
    endpoint with its own embedding model."""
    ready, reason = _server_readiness(conf)
    if not ready:
        return False, reason
    if conf.get("llm_provider") == "anthropic":
        return False, (
            "Semantic search needs an embedding model, which Claude does not "
            "offer. An admin can use Ollama or an OpenAI-compatible endpoint "
            "for the server's model to turn it on."
        )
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
    root = _server_base_url(conf)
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


def for_user(db, user_id: int | None, conf: dict[str, str] | None = None) -> dict[str, str]:
    """The settings an AI feature runs with for this member: the server's,
    with their own connection laid over them when the server allows it.
    A ChatGPT-plan token is refreshed here when it is about to expire."""
    from .server_settings import all_settings

    conf = dict(conf if conf is not None else all_settings(db))
    if user_id is None or not conf_value(conf, "ai_member_connections"):
        return conf
    from .models import AiConnection

    row = db.get(AiConnection, user_id)
    if row is None:
        return conf
    if row.kind == "chatgpt":
        if not conf_value(conf, "ai_chatgpt_enabled"):
            return conf
        from . import chatgpt

        key = chatgpt.access_token(db, row, conf)
    else:
        key = row.api_key
    conf.update({
        "member_ai_provider": row.kind,
        "member_ai_model": row.model or "",
        "member_ai_key": key or "",
    })
    return conf
