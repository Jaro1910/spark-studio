from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_SPEAKERS_JSON_PATH = Path(__file__).resolve().parent / "xtts_speakers.json"

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VOICES_DIR = _REPO_ROOT / "src" / "voices"

_VOICE_SAMPLE_EXTENSIONS = (".wav", ".mp3", ".flac", ".m4a")


_cached_builtin_speakers: list[str] | None = None


def list_builtin_speakers() -> list[str]:
    global _cached_builtin_speakers
    if _cached_builtin_speakers is not None:
        return _cached_builtin_speakers

    if not _SPEAKERS_JSON_PATH.exists():
        raise FileNotFoundError(
            f"Brak {_SPEAKERS_JSON_PATH} — plik powinien być częścią repo "
            f"(src/api/xtts_speakers.json), nie generowany w runtime."
        )
    with _SPEAKERS_JSON_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    _cached_builtin_speakers = data["speakers"]
    return _cached_builtin_speakers


@dataclass
class VoiceSample:
    filename: str
    path: str
    relative_path: str
    size_bytes: int


def list_voice_samples() -> list[VoiceSample]:
    if not VOICES_DIR.exists():
        return []
    return sorted(
        (
            VoiceSample(
                filename=p.name,
                path=str(p),
                relative_path=p.name,
                size_bytes=p.stat().st_size,
            )
            for p in VOICES_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in _VOICE_SAMPLE_EXTENSIONS
        ),
        key=lambda v: v.filename,
    )


def save_voice_sample(filename: str, content: bytes) -> VoiceSample:
    safe_name = Path(filename).name
    suffix = Path(safe_name).suffix.lower()
    if suffix not in _VOICE_SAMPLE_EXTENSIONS:
        raise ValueError(
            f"Nieobsługiwane rozszerzenie: {suffix!r}. "
            f"Dozwolone: {_VOICE_SAMPLE_EXTENSIONS}"
        )

    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    dest = VOICES_DIR / safe_name
    dest.write_bytes(content)

    return VoiceSample(
        filename=safe_name,
        path=str(dest),
        relative_path=safe_name,
        size_bytes=dest.stat().st_size,
    )


def delete_voice_sample(filename: str) -> bool:
    safe_name = Path(filename).name
    dest = VOICES_DIR / safe_name
    if not dest.exists():
        return False
    dest.unlink()
    return True