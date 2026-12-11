from __future__ import annotations

import re
import subprocess
from pathlib import Path

import imageio_ffmpeg

from src.common.errors import hard_stop


def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([ffmpeg(), "-hide_banner", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def probe(video: Path) -> dict:
    err = _run(["-i", str(video)]).stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not m:
        hard_stop("ADS", "nagranie", str(video), "ffmpeg nie odczytał długości (uszkodzony plik?)")
    h, mi, s = m.groups()
    size = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    return {"duration": int(h) * 3600 + int(mi) * 60 + float(s),
            "has_audio": bool(re.search(r"Stream #.*Audio:", err)),
            "width": int(size.group(1)) if size else None,
            "height": int(size.group(2)) if size else None}


def sample_frames(video: Path, out_dir: Path, step: float, width: int) -> list[tuple[float, Path]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("t*.jpg"):
        old.unlink()
    proc = _run(["-y", "-i", str(video), "-an", "-vf", f"fps=1/{step:.4f},scale={width}:-2,showinfo",
                 "-q:v", "3", str(out_dir / "t%05d.jpg")])
    files = sorted(out_dir.glob("t*.jpg"))
    if proc.returncode != 0 or not files:
        hard_stop("ADS", "nagranie", str(video), f"ffmpeg nie wyciągnął klatek: {proc.stderr[-300:]}")
    times = [float(x) for x in re.findall(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr)]
    if len(times) != len(files):
        times = [i * step for i in range(len(files))]
    return list(zip(times, files))


def check_coverage(samples: list[tuple[float, Path]], duration: float, step: float, name: str) -> None:
    last = samples[-1][0]
    if last < duration - max(2 * step, 0.1 * duration):
        hard_stop("ADS", "nagranie", name,
                  f"klatki pokrywają tylko 0-{last:.1f} s z {duration:.1f} s — plik ma nieprawidłowe znaczniki "
                  "czasu; przekoduj go (np. ffmpeg -i plik.mp4 -c:v libx264 -r 30 nowy.mp4) i wgraj ponownie")


def _font(size: int):
    from src.common.fonts import pil_font
    return pil_font(size)


def contact_sheets(samples: list[tuple[float, Path]], out_dir: Path, cols: int,
                   rows: int) -> list[dict]:
    from PIL import Image, ImageDraw
    for old in out_dir.glob("sheet_*.jpg"):
        old.unlink()
    per = cols * rows
    sheets = []
    for n, i in enumerate(range(0, len(samples), per), start=1):
        chunk = samples[i:i + per]
        tw, th = Image.open(chunk[0][1]).size
        sheet = Image.new("RGB", (tw * cols, th * rows), (0, 0, 0))
        draw = ImageDraw.Draw(sheet)
        font = _font(max(14, th // 8))
        for k, (t, path) in enumerate(chunk):
            x, y = (k % cols) * tw, (k // cols) * th
            sheet.paste(Image.open(path).convert("RGB").resize((tw, th)), (x, y))
            label = f"{t:.1f} s"
            box = draw.textbbox((x + 6, y + 6), label, font=font)
            draw.rectangle((box[0] - 4, box[1] - 3, box[2] + 4, box[3] + 3), fill=(0, 0, 0))
            draw.text((x + 6, y + 6), label, font=font, fill=(255, 255, 0))
        name = f"sheet_{n:02d}.jpg"
        sheet.save(out_dir / name, quality=88)
        sheets.append({"file": name, "start": round(chunk[0][0], 2), "end": round(chunk[-1][0], 2)})
    return sheets


def extract_audio(src: Path, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = _run(["-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)])
    if proc.returncode != 0 or not out.is_file():
        hard_stop("ADS", "dźwięk", str(src), f"ffmpeg nie wyciągnął dźwięku: {proc.stderr[-300:]}")
    return out


def audio_duration(src: Path) -> float:
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", _run(["-i", str(src)]).stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


def image_for_model(src: Path, out: Path, max_side: int) -> dict:
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(src))
    width, height = img.size
    rgb = img.convert("RGB")
    small = rgb.copy()
    small.thumbnail((max_side, max_side))
    out.parent.mkdir(parents=True, exist_ok=True)
    small.save(out, quality=90)
    quant = rgb.resize((200, int(200 * height / max(width, 1)) or 1)).quantize(colors=6)
    palette = quant.getpalette()
    counts = sorted(quant.getcolors() or [], reverse=True)
    total = sum(c for c, _ in counts) or 1
    colors = []
    for count, idx in counts:
        r, g, b = palette[idx * 3: idx * 3 + 3]
        colors.append({"hex": f"#{r:02X}{g:02X}{b:02X}", "share": round(count / total, 3)})
    return {"width": width, "height": height, "colors": colors}
