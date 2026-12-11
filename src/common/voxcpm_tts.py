from __future__ import annotations

import re
from pathlib import Path

from src.common import backends, fal
from src.common.config import load_config
from src.common.gpu_worker import GpuWorker

PEAK = 0.89


def config() -> dict:
    return load_config()["tts_voxcpm"]


def _api_speech(text: str, out: str, probka: dict, **_) -> None:
    m = re.match(r"\((.*?)\)\s*(.*)$", text, re.S)
    how, body = (m.group(1), m.group(2)) if m else ("", text)
    reference = probka.get("reference_wav_path")
    if reference:
        lead = f"Read in the voice of the reference audio{', ' + how if how else ''}"
    else:
        lead = f"Read with this voice — {how}"
    payload = {"prompt": f"{lead}: \"{body}\"", "output_format": "wav", "sample_rate": 48000}
    if reference:
        payload["audio_urls"] = [fal.data_uri(reference, "TTS")]
    result = fal.run(backends.read()["tts"]["model"], payload, "TTS")
    fal.download(fal.file_url(result.get("audio"), "TTS", "dźwięk"), out, "TTS")


def engine(device: str | None = None) -> GpuWorker | fal.ApiWorker:
    if backends.is_api("tts"):
        return fal.ApiWorker("TTS", _api_speech)
    cfg = config()
    return GpuWorker("VoxCPM2", cfg["python"], Path(__file__).with_name("voxcpm_worker.py"), [str(cfg["model"])],
                     cfg["device"] if device is None else device, env={"TQDM_DISABLE": "1"})


def style(*parts: str) -> str:
    clean = [" ".join(str(p).replace("(", " ").replace(")", " ").split()) for p in parts if str(p or "").strip()]
    return f"({', '.join(clean)})" if clean else ""


def speakable(text: str) -> str:
    lines = [re.sub(r"^[-–—\s.…]+", "", l).strip() for l in text.splitlines()]
    return " ".join(l for l in lines if re.search(r"\w", l))


def synth(w: GpuWorker, text: str, out: Path, *, description: str = "", emotion: str = "",
          reference: Path | None = None, reference_text: str = "", seed: int | None = None) -> float:
    import numpy as np
    import soundfile as sf

    cfg = config()
    body = speakable(text)
    if not body:
        raise ValueError("pusty tekst do przeczytania")
    if reference is None:
        if not description.strip():
            raise ValueError("głos bez próbki wymaga opisu głosu")
        probka, prefix = {}, style(description, emotion)
    else:
        probka, prefix = {"reference_wav_path": str(reference)}, style(emotion)
        if not prefix and reference_text.strip():
            probka.update(prompt_wav_path=str(reference), prompt_text=reference_text.strip())
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".f32.wav")
    w.call(text=prefix + body, out=str(tmp), seed=int(cfg["seed"] if seed is None else seed), cfg=float(cfg["cfg"]),
           kroki=int(cfg["steps"]), probka=probka)
    audio, sr = sf.read(str(tmp), dtype="float32")
    tmp.unlink(missing_ok=True)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 0:
        audio = audio * (PEAK / peak)
    sf.write(str(out), audio, sr, subtype="PCM_16")
    return round(len(audio) / sr, 3)
