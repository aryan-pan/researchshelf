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
import json
import logging
import re
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from sqlalchemy import select

from . import addons, fts
from .models import ListeningPosition, PaperAudio, PaperOcr
from .server_settings import conf_value
from .settings_registry import default_value

AUDIO_DIR = "audio"
MAX_SPEECH_CHARS = default_value("tts_max_chars")  # ~4h of audio; caps API spend
CHUNK_CHARS = default_value("tts_chunk_chars")  # under every provider's request limit

OPENAI_TTS_API = "https://api.openai.com/v1/audio/speech"
ELEVENLABS_TTS_API = "https://api.elevenlabs.io/v1/text-to-speech/{voice}"

logger = logging.getLogger(__name__)

DEFAULT_VOICES = {
    "kokoro": "af_heart",
    "openai": "alloy",
    "server": "alloy",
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
    url: str = OPENAI_TTS_API,
) -> bytes:
    payload = {"voice": voice, "input": text, "response_format": "mp3"}
    if model:
        payload["model"] = model
    resp = httpx.post(
        url,
        headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
        json=payload,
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


KOKORO_RATE = 24_000
# kokoro-onnx wants the language spelled out; a voice id starts with its letter.
_KOKORO_LANGUAGES = {
    "a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi",
    "i": "it", "j": "ja", "p": "pt-br", "z": "cmn",
}
KOKORO_MISSING = (
    "Kokoro is selected but isn't installed on the server. An admin can "
    "install it from Settings → Overview."
)


def kokoro_engine() -> str | None:
    """How Kokoro would run here: the ``kokoro`` package, the copy the
    server installed for itself (``onnx``), or None."""
    if importlib.util.find_spec("kokoro") is not None:
        return "kokoro"
    return "onnx" if addons.installed("kokoro") else None


_GPU_PROVIDERS = ("CUDAExecutionProvider", "CoreMLExecutionProvider", "DmlExecutionProvider")


def kokoro_providers(device: str, available: list[str]) -> list[str]:
    """Which of onnxruntime's backends to try, in order, for the admin's
    choice: ``cpu``, ``gpu`` (any graphics chip) or automatic (NVIDIA only,
    the one that is reliably faster)."""
    if device == "cpu":
        wanted = ()
    elif device == "gpu":
        wanted = _GPU_PROVIDERS
    else:
        wanted = _GPU_PROVIDERS[:1]
    return [p for p in wanted if p in available] + ["CPUExecutionProvider"]


def _kokoro_session(model_path: str, device: str):
    import onnxruntime

    if hasattr(onnxruntime, "preload_dlls"):
        # Finds the NVIDIA libraries installed as Python packages.
        try:
            onnxruntime.preload_dlls()
        except Exception as exc:
            logger.info("onnxruntime could not preload GPU libraries: %s", exc)
    providers = kokoro_providers(device, onnxruntime.get_available_providers())
    try:
        session = onnxruntime.InferenceSession(model_path, providers=providers)
    except Exception as exc:
        logger.warning("Kokoro could not start on %s (%s); using the processor", providers, exc)
        session = onnxruntime.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    logger.info("Kokoro narrating with %s", session.get_providers()[0])
    return session


def _kokoro_samples(chunks: list[str], voice: str, device: str = ""):
    """Yield the narration as float arrays at 24 kHz, a piece at a time."""
    import numpy as np

    if kokoro_engine() == "kokoro":
        from kokoro import KPipeline

        on = {"device": "cpu"} if device == "cpu" else {}
        pipeline = KPipeline(lang_code=voice[0] if voice else "a", **on)
        for chunk in chunks:
            for _, _, audio in pipeline(chunk, voice=voice):
                yield np.asarray(audio, dtype=np.float32)
        return
    from kokoro_onnx import Kokoro

    folder = addons.files_dir("kokoro")
    session = _kokoro_session(str(folder / "kokoro-v1.0.onnx"), device)
    engine = Kokoro.from_session(session, str(folder / "voices-v1.0.bin"))
    language = _KOKORO_LANGUAGES.get(voice[:1], "en-us")
    for chunk in chunks:
        samples, _ = engine.create(chunk, voice=voice, speed=1.0, lang=language)
        yield np.asarray(samples, dtype=np.float32)


def _mp3_or_wav(pieces, rate: int) -> tuple[bytes, str]:
    """16-bit mono PCM pieces as MP3 where an encoder is installed (a
    fraction of the size, which matters on a phone), otherwise WAV."""
    if importlib.util.find_spec("lameenc") is not None:
        import lameenc

        encoder = lameenc.Encoder()
        encoder.set_bit_rate(48 if rate <= 24_000 else 64)
        encoder.set_in_sample_rate(rate)
        encoder.set_channels(1)
        encoder.set_quality(5)
        encoder.silence()
        encoded = [bytes(encoder.encode(pcm)) for pcm in pieces]
        encoded.append(bytes(encoder.flush()))
        return b"".join(encoded), "mp3"
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"".join(pieces) or b"\x00\x00")
    return out.getvalue(), "wav"


def _kokoro_audio(chunks: list[str], voice: str, device: str = "") -> tuple[bytes, str]:
    if kokoro_engine() is None:
        raise RuntimeError(KOKORO_MISSING)
    import numpy as np

    pieces = (
        (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        for samples in _kokoro_samples(chunks, voice, device)
    )
    return _mp3_or_wav(pieces, KOKORO_RATE)


# Voice models run in an environment of their own (the chatterbox addon).
LOCAL_MODELS = {"chatterbox": "Chatterbox", "chatterbox_turbo": "Chatterbox Turbo"}
# These models read a sentence or two at a time; longer pieces are cut off.
LOCAL_MODEL_CHUNK_CHARS = 300
MODEL_MISSING = (
    "This voice model isn't installed on the server. An admin can install "
    "it from Settings → Overview."
)


def _wav_pieces(path: Path, frames: int = 1 << 16):
    with wave.open(str(path), "rb") as wav:
        while True:
            block = wav.readframes(frames)
            if not block:
                return
            yield block


def _model_audio(model: str, chunks: list[str]) -> tuple[bytes, str]:
    if not addons.installed("chatterbox"):
        raise RuntimeError(MODEL_MISSING)
    with TemporaryDirectory(prefix="researchshelf-tts-") as tmp:
        script, out = Path(tmp) / "chunks.json", Path(tmp) / "out.wav"
        script.write_text(json.dumps(chunks), encoding="utf-8")
        answer = addons.run_model("chatterbox", ["speak", model, str(script), str(out)])
        if "error" in answer or not out.is_file():
            raise RuntimeError(
                f"{LOCAL_MODELS[model]} couldn't narrate this: "
                f"{answer.get('error', 'no audio was produced')}"
            )
        logger.info("%s narrated on %s", model, answer.get("device"))
        with wave.open(str(out), "rb") as wav:
            rate = wav.getframerate()
        return _mp3_or_wav(_wav_pieces(out), rate)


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
        if kokoro_engine() is None:
            return False, KOKORO_MISSING
        return True, ""
    if provider in LOCAL_MODELS:
        return (True, "") if addons.installed("chatterbox") else (False, MODEL_MISSING)
    if provider == "server":
        if not conf.get("tts_server_url"):
            return False, (
                "Your own speech server is selected but its address is missing. "
                "An admin can add it under Settings → Server → Listening."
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
        return _kokoro_audio(chunks, voice, conf.get("tts_kokoro_device", ""))
    if provider in LOCAL_MODELS:
        return _model_audio(provider, chunks)
    if provider == "server":
        base = conf.get("tts_server_url", "").rstrip("/")
        if not base:
            raise RuntimeError("The speech server has no address in server settings.")
        url = base if base.endswith("/audio/speech") else f"{base}/audio/speech"
        audio = [
            _openai_chunk(c, voice, conf.get("tts_server_key", ""), timeout=timeout,
                          model=conf.get("tts_server_model", ""), url=url)
            for c in chunks
        ]
        return b"".join(audio), "mp3"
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


def _ocr_speech_text(db, paper_id: int, data_dir: Path, max_chars: int) -> str:
    """The text OCR read from a scanned paper, prepared like `speech_text`."""
    record = db.scalar(select(PaperOcr).where(PaperOcr.paper_id == paper_id))
    path = data_dir / record.file_path if record is not None else None
    if path is None or not path.is_file():
        return ""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", path.read_text(encoding="utf-8"))
    return re.sub(r"\s+", " ", text).strip()[:max_chars]


def forget_positions(db, paper_id: int) -> None:
    """A new or removed narration makes saved listening positions wrong."""
    for row in db.scalars(
        select(ListeningPosition).where(ListeningPosition.paper_id == paper_id)
    ):
        db.delete(row)


def generate_paper_audio(db, paper, conf: dict[str, str], data_dir: Path) -> dict:
    """Synthesize a paper's narration and upsert its PaperAudio row."""
    pdf_path = Path(paper.library.folder_path) / paper.file_path
    if not paper.file_path or not pdf_path.is_file():
        raise RuntimeError("This paper has no PDF to narrate.")
    text = speech_text(pdf_path, conf_value(conf, "tts_max_chars"))
    if len(text) < 200:
        text = _ocr_speech_text(db, paper.id, data_dir, conf_value(conf, "tts_max_chars"))
    if len(text) < 200:
        raise RuntimeError(
            "No readable text in this PDF. If it is a scan, make it searchable "
            "first (OCR), then narrate it."
        )
    limit = conf_value(conf, "tts_chunk_chars")
    if conf.get("tts_provider") in LOCAL_MODELS:
        limit = min(limit, LOCAL_MODEL_CHUNK_CHARS)
    chunks = chunk_text(text, limit)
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
    forget_positions(db, paper.id)
    db.commit()
    return {
        "text_chars": len(text),
        "chunks": len(chunks),
        "file_size": len(content),
        "provider": audio.provider,
    }
