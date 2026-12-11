from __future__ import annotations

from pathlib import Path

from src.common import backends, fal
from src.common.errors import hard_stop

FPS = 16
I2V_FRAMES = (17, 161)
S2V_FRAMES = (40, 120)


def parts(kind: str, duration_s: float) -> int:
    limit = S2V_FRAMES[1] / FPS if kind == "s2v" else (I2V_FRAMES[1] - 1) / FPS
    return max(1, int(-(-float(duration_s) // limit))) if float(duration_s) > limit + 0.07 else 1


def _resolution(frame: Path, side: int | None) -> str:
    if not side:
        from PIL import Image
        with Image.open(frame) as im:
            side = min(im.size)
    return "480p" if side <= 480 else "580p" if side <= 580 else "720p"


def _finish(result: dict, out: Path, phase: str) -> None:
    fal.download(fal.file_url(result.get("video"), phase, "wideo"), out, phase)


def _ffmpeg(args: list[str], phase: str) -> None:
    import subprocess

    from src.film.media import ffmpeg_exe
    res = subprocess.run([ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", *args], capture_output=True, text=True)
    if res.returncode != 0:
        hard_stop(phase, "ffmpeg", args[-1], f"ffmpeg: {res.stderr[-400:]}")


def _chain(parts: int, piece, out: Path, duration_s: float, frame: Path, phase: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if parts == 1:
        piece(0, frame, out)
        return
    clips, start = [], frame
    try:
        for i in range(parts):
            clip = out.with_name(f"{out.stem}.czesc{i + 1}.mp4")
            piece(i, start, clip)
            clips.append(clip)
            if i < parts - 1:
                start = out.with_name(f"{out.stem}.czesc{i + 1}.png")
                _ffmpeg(["-sseof", "-0.5", "-i", str(clip), "-update", "1", "-frames:v", "1", "-q:v", "1", str(start)], phase)
                clips.append(start)
        videos = [c for c in clips if c.suffix == ".mp4"]
        args = [x for c in videos for x in ("-i", str(c))]
        norm = "".join(f"[{i}:v]fps={FPS},settb=AVTB,format=yuv420p,setsar=1[v{i}];" for i in range(len(videos)))
        graph = f"{norm}{''.join(f'[v{i}]' for i in range(len(videos)))}concat=n={len(videos)}:v=1:a=0[out]"
        _ffmpeg([*args, "-filter_complex", graph, "-map", "[out]", "-t", f"{duration_s:.3f}", "-an", "-c:v", "libx264",
                 "-crf", "16", "-pix_fmt", "yuv420p", str(out)], phase)
    finally:
        for c in clips:
            c.unlink(missing_ok=True)


def i2v(frame: Path | str, prompt: str, duration_s: float, out: Path | str, seed: int, phase: str, log=print,
        side: int | None = None) -> None:
    frame, out, duration_s = Path(frame), Path(out), float(duration_s)
    model = backends.read()["video"]["i2v_model"]
    n_parts = parts("i2v", duration_s)
    part_s = duration_s / n_parts

    def piece(i: int, start: Path, dest: Path) -> None:
        frames = min(I2V_FRAMES[1], max(I2V_FRAMES[0], round(part_s * FPS) + 1))
        payload = {"image_url": fal.data_uri(start, phase), "prompt": prompt, "seed": int(seed) + i,
                   "resolution": _resolution(frame, side), "aspect_ratio": "auto", "num_frames": frames,
                   "frames_per_second": FPS, "interpolator_model": "none"}
        log(f"[{phase}] I2V przez API{f' część {i + 1}/{n_parts}' if n_parts > 1 else ''}: {part_s:g} s, {frames} klatek, "
            f"seed {seed + i} -> {model}")
        _finish(fal.run(model, payload, phase, timeout_s=3600, log=log), dest, phase)

    _chain(n_parts, piece, out, duration_s, frame, phase)


def s2v(frame: Path | str, audio: Path | str, prompt: str, duration_s: float, out: Path | str, seed: int, phase: str,
        log=print, side: int | None = None) -> None:
    frame, audio, out, duration_s = Path(frame), Path(audio), Path(out), float(duration_s)
    model = backends.read()["video"]["s2v_model"]
    n_parts = parts("s2v", duration_s)
    part_s = duration_s / n_parts

    def piece(i: int, start: Path, dest: Path) -> None:
        sound = audio
        if n_parts > 1:
            sound = out.with_name(f"{out.stem}.czesc{i + 1}.wav")
            _ffmpeg(["-ss", f"{i * part_s:.3f}", "-t", f"{part_s:.3f}", "-i", str(audio), "-c:a", "pcm_s16le", str(sound)], phase)
        try:
            frames = min(S2V_FRAMES[1], max(S2V_FRAMES[0], int(-(-round(part_s * FPS) // 4)) * 4))
            payload = {"image_url": fal.data_uri(start, phase), "audio_url": fal.data_uri(sound, phase), "prompt": prompt,
                       "seed": int(seed) + i, "resolution": _resolution(frame, side), "num_frames": frames,
                       "frames_per_second": FPS}
            log(f"[{phase}] S2V przez API{f' część {i + 1}/{n_parts}' if n_parts > 1 else ''}: {part_s:g} s, {frames} klatek, "
                f"seed {seed + i} -> {model}")
            _finish(fal.run(model, payload, phase, timeout_s=3600, log=log), dest, phase)
        finally:
            if sound != audio:
                sound.unlink(missing_ok=True)

    _chain(n_parts, piece, out, duration_s, frame, phase)
