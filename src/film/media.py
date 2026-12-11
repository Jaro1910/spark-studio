from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

from src.common.errors import hard_stop


def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        exe = shutil.which("ffmpeg")
        if not exe:
            raise RuntimeError("brak ffmpeg (ani pakietu imageio_ffmpeg, ani w PATH)")
        return exe


def ffmpeg(phase: str, args: list[str]) -> None:
    proc = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        hard_stop(phase, "ffmpeg", " ".join(args[-4:]), proc.stderr[-600:])


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as f:
        return f.getnframes() / float(f.getframerate())


def concat_video(phase: str, parts: list[Path], dest: Path, fps: int, length_s: float | None, crf: int = 16) -> None:
    args: list[str] = []
    for p in parts:
        args += ["-i", str(p)]
    n = len(parts)
    norm = "".join(f"[{i}:v]fps={fps},settb=AVTB,format=yuv420p,setsar=1[v{i}];" for i in range(n))
    graph = f"{norm}{''.join(f'[v{i}]' for i in range(n))}concat=n={n}:v=1:a=0[out]"
    cut = ["-t", f"{length_s:.3f}"] if length_s else []
    dest.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(phase, [*args, "-filter_complex", graph, "-map", "[out]", *cut, "-an", "-c:v", "libx264", "-crf", str(crf),
                   "-pix_fmt", "yuv420p", str(dest)])
