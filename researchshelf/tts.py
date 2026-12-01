"""Text-to-speech narration for papers — listen like an audiobook.

Three providers, all chosen for natural-sounding voices (no robotic
espeak-style output):

- **kokoro** — open-weights 82M model, runs locally (CPU is fine, faster
  than realtime). Needs the ``tts`` extra: ``pip install researchshelf[tts]``
  plus the ``espeak-ng`` system package. No data leaves the server.
- **openai** — the gpt-4o-mini-tts voices, via an API key.
- **elevenlabs** — via an API key.

Generation runs as a background job: extract the paper's text, drop the
bibliography, split into sentence chunks, synthesize each, and store one
audio file under the data directory. API providers return MP3 segments,
which concatenate into a valid stream; Kokoro produces one WAV.
"""

import importlib.util
import io
import re
import wave
from pathlib import Path

import httpx
from sqlalchemy import select

from . import fts
from .models import PaperAudio
from .server_settings import conf_value
from .settings_registry import default_value

AUDIO_DIR = "audio"
MAX_SPEECH_CHARS = default_value("tts_max_chars")  # ~4h of audio; caps API spend
CHUNK_CHARS = default_value("tts_chunk_chars")  # under every provider's request limit

OPENAI_TTS_API = "https://api.openai.com/v1/audio/speech"
ELEVENLABS_TTS_API = "https://api.elevenlabs.io/v1/text-to-speech/{voice}"

DEFAULT_VOICES = {
    "kokoro": "af_heart",
    "openai": "alloy",
    "elevenlabs": "21m00Tcm4TlvDq8ikWAM",  # "Rachel"
}

_REFERENCES_RE = re.compile(
    r"\n\s*(references|bibliography|works cited)\s*\n", re.IGNORECASE
)


def speech_text(pdf_path: Path, max_chars: int = MAX_SPEECH_CHARS) -> str:
    """The paper's text prepared for narration: bibliography dropped,
    wrap-hyphenation joined, whitespace collapsed, capped at ``max_chars``."""
    text = fts.extract_text(pdf_path, max(fts.MAX_CHARS, 2 * max_chars))
    # Cut at the last references heading, if it sits in the second half —
    # nobody wants forty minutes of citation strings read aloud.
    matches = list(_REFERENCES_RE.finditer(text))
    if matches and matches[-1].start() > len(text) / 2:
        text = text[: matches[-1].start()]
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # line-wrap hyphenation
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def chunk_text(text: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Split on sentence boundaries into chunks below the provider limit."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > limit:  # pathological run-on; hard split
            if current:
                chunks.append(current)
                current = ""
            while len(sentence) > limit:
                chunks.append(sentence[:limit])
                sentence = sentence[limit:]
        if len(current) + len(sentence) + 1 > limit and current:
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks


def _openai_chunk(
    text: str,
    voice: str,
    api_key: str,
    timeout: float = 300,
    model: str = "gpt-4o-mini-tts",
) -> bytes:
    resp = httpx.post(
        OPENAI_TTS_API,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "voice": voice,
            "input": text,
            "response_format": "mp3",
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.content


def _elevenlabs_chunk(
    text: str,
    voice: str,
    api_key: str,
    timeout: float = 300,
    model: str = "eleven_multilingual_v2",
) -> bytes:
    resp = httpx.post(
        ELEVENLABS_TTS_API.format(voice=voice),
        params={"output_format": "mp3_44100_128"},
        headers={"xi-api-key": api_key},
        json={"text": text, "model_id": model},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.content


def _kokoro_wav(chunks: list[str], voice: str) -> bytes:
    try:
        import numpy as np
        from kokoro import KPipeline
    except ImportError as exc:
        raise RuntimeError(
            "The kokoro provider needs the tts extra on the server: "
            "pip install 'researchshelf[tts]' (plus the espeak-ng package)."
        ) from exc
    pipeline = KPipeline(lang_code=voice[0] if voice else "a")
    samples = []
    for chunk in chunks:
        for _, _, audio in pipeline(chunk, voice=voice):
            samples.append(np.asarray(audio, dtype=np.float32))
    joined = np.concatenate(samples) if samples else np.zeros(1, dtype=np.float32)
    pcm = (np.clip(joined, -1.0, 1.0) * 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24_000)
        wav.writeframes(pcm.tobytes())
    return out.getvalue()


def readiness(conf: dict[str, str]) -> tuple[bool, str]:
    """Can this server actually narrate right now? Returns (ready, reason).

    One definition, used by both the setup checklist and the endpoint that
    starts a narration — otherwise the checklist can say "not ready" while
    the endpoint accepts the request and fails asynchronously.
    """
    provider = conf.get("tts_provider", "")
    if not provider:
        return False, (
            "No text-to-speech provider is configured. An admin can pick one "
            "under Settings → Server → Listening."
        )
    if provider == "kokoro":
        if importlib.util.find_spec("kokoro") is None:
            return False, (
                "Kokoro is selected but its package isn't installed on the "
                'server. Install the extra: uv tool install --force '
                '"researchshelf[tts]" plus the espeak-ng system package.'
            )
        return True, ""
    key_name = "openai_api_key" if provider == "openai" else "elevenlabs_api_key"
    if not conf.get(key_name):
        return False, (
            f"{provider} is selected as the text-to-speech provider but its "
            "API key is missing. An admin can add it under Settings → Server "
            "→ Listening."
        )
    return True, ""


def synthesize(chunks: list[str], conf: dict[str, str]) -> tuple[bytes, str]:
    """Render chunks with the configured provider. Returns (bytes, extension)."""
    provider = conf.get("tts_provider", "")
    voice = conf.get("tts_voice") or DEFAULT_VOICES.get(provider, "")
    timeout = conf_value(conf, "tts_request_timeout")
    if provider == "kokoro":
        return _kokoro_wav(chunks, voice), "wav"
    if provider == "openai":
        key = conf.get("openai_api_key", "")
        if not key:
            raise RuntimeError("OpenAI TTS needs an API key in server settings.")
        model = conf_value(conf, "tts_openai_model") or default_value("tts_openai_model")
        audio = [_openai_chunk(c, voice, key, timeout=timeout, model=model) for c in chunks]
        return b"".join(audio), "mp3"
    if provider == "elevenlabs":
        key = conf.get("elevenlabs_api_key", "")
        if not key:
            raise RuntimeError("ElevenLabs TTS needs an API key in server settings.")
        model = conf_value(conf, "tts_elevenlabs_model") or default_value("tts_elevenlabs_model")
        audio = [_elevenlabs_chunk(c, voice, key, timeout=timeout, model=model) for c in chunks]
        return b"".join(audio), "mp3"
    raise RuntimeError("No text-to-speech provider is configured in server settings.")


def generate_paper_audio(db, paper, conf: dict[str, str], data_dir: Path) -> dict:
    """Synthesize a paper's narration and upsert its PaperAudio row."""
    pdf_path = Path(paper.library.folder_path) / paper.file_path
    if not paper.file_path or not pdf_path.is_file():
        raise RuntimeError("This paper has no PDF to narrate.")
    text = speech_text(pdf_path, conf_value(conf, "tts_max_chars"))
    if len(text) < 200:
        raise RuntimeError(
            "No readable text in this PDF — it may be scanned images."
        )
    chunks = chunk_text(text, conf_value(conf, "tts_chunk_chars"))
    content, ext = synthesize(chunks, conf)

    rel_path = f"{AUDIO_DIR}/paper-{paper.id}.{ext}"
    dest = data_dir / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)
    # The exact narrated text, as a sidecar: the reader uses it to map a
    # clicked passage to its position in the audio.
    dest.with_suffix(".txt").write_text(text, encoding="utf-8")

    audio = db.scalar(select(PaperAudio).where(PaperAudio.paper_id == paper.id))
    if audio is None:
        audio = PaperAudio(paper_id=paper.id)
        db.add(audio)
    elif audio.file_path != rel_path:
        (data_dir / audio.file_path).unlink(missing_ok=True)
    audio.file_path = rel_path
    audio.provider = conf.get("tts_provider", "")
    audio.voice = conf.get("tts_voice") or DEFAULT_VOICES.get(audio.provider, "")
    audio.file_size = len(content)
    audio.text_chars = len(text)
    db.commit()
    return {
        "text_chars": len(text),
        "chunks": len(chunks),
        "file_size": len(content),
        "provider": audio.provider,
    }
