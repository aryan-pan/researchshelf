"""Narrate with Chatterbox. Runs inside the model's own Python environment
(not the server's), so it imports nothing from researchshelf.

    chatterbox_runner.py prepare <model>
    chatterbox_runner.py speak <model> <chunks.json> <out.wav>

``model`` is ``chatterbox`` or ``chatterbox_turbo``. ``prepare`` downloads
the weights; ``speak`` reads a JSON list of text pieces and writes 16-bit
mono WAV. The last line printed is a JSON object: ``{"device": ...}`` or
``{"error": ...}``.
"""

import json
import sys
import wave


def pick_device(torch) -> str:
    if torch.cuda.is_available():
        return "cuda"
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def load(model: str, device: str):
    if model == "chatterbox_turbo":
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        return ChatterboxTurboTTS.from_pretrained(device=device)
    from chatterbox.tts import ChatterboxTTS

    return ChatterboxTTS.from_pretrained(device=device)


def speak(model: str, chunks_path: str, out_path: str) -> dict:
    import torch

    with open(chunks_path, encoding="utf-8") as handle:
        chunks = [c for c in json.load(handle) if c.strip()]
    device = pick_device(torch)
    engine = load(model, device)
    with wave.open(out_path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(int(engine.sr))
        for index, chunk in enumerate(chunks, 1):
            with torch.inference_mode():
                audio = engine.generate(chunk)
            samples = audio.detach().to("cpu").reshape(-1).clamp(-1.0, 1.0)
            out.writeframes((samples * 32767).to(torch.int16).numpy().tobytes())
            print(f"piece {index}/{len(chunks)}", flush=True)
    return {"device": device, "rate": int(engine.sr)}


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 3 and argv[1] == "prepare":
            import torch

            load(argv[2], "cpu")
            result = {"device": pick_device(torch)}
        elif len(argv) == 5 and argv[1] == "speak":
            result = speak(argv[2], argv[3], argv[4])
        else:
            result = {"error": "usage: prepare <model> | speak <model> <chunks.json> <out.wav>"}
    except Exception as exc:
        result = {"error": f"{type(exc).__name__}: {exc}"[:500]}
    print(json.dumps(result), flush=True)
    return 1 if "error" in result else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
