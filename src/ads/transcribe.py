from __future__ import annotations

from pathlib import Path

from src.common.config import load_config
from src.common.errors import hard_stop


class Transcriber:
    def __init__(self) -> None:
        self._model = None

    def _load(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                hard_stop("ADS", "pakiet", "faster-whisper",
                          "brak pakietu faster-whisper — venv\\Scripts\\activate && pip install faster-whisper")
            cfg = (load_config().get("ads_media") or {}).get("whisper") or {}
            print(f"[ADS] ładuję Whisper {cfg.get('model', 'large-v3')}", flush=True)
            self._model = WhisperModel(cfg.get("model", "large-v3"), device=cfg.get("device", "cuda"),
                                       device_index=int(cfg.get("device_index", 0)),
                                       compute_type=cfg.get("compute_type", "float16"),
                                       download_root=cfg.get("download_root") or None)
        return self._model

    def transcribe(self, wav: Path) -> dict:
        segments, info = self._load().transcribe(str(wav), vad_filter=True)
        segs = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
                for s in segments if s.text.strip()]
        return {"language": info.language, "language_probability": round(info.language_probability, 3),
                "segments": segs, "text": " ".join(s["text"] for s in segs)}

    def close(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
            try:
                import gc

                import torch
                gc.collect()
                torch.cuda.empty_cache()
            except ImportError:
                pass
