from __future__ import annotations

import re
import subprocess
from datetime import datetime
from pathlib import Path

import imageio_ffmpeg

from src.common.config import load_config
from src.common.errors import hard_stop
from src.reklamy import common
from src.reklamy.episodes import episode_dir, read_artifact, read_form, write_artifact

PHASE = "KV"
METHOD = "timeline"
QUALITIES = ("good", "shaky", "dark", "blurry", "obstructed")

SYSTEM = (
    "You analyse a client's own product video for ad production. You see the WHOLE "
    "video as contact sheets: every tile is one frame, in chronological order left to "
    "right, top to bottom, and each tile shows its time in seconds. Describe only what "
    "is visible. Build a timeline of distinct EVENTS: start a new event where the action "
    "changes (new step, new object, new place, the product producing its effect) — never "
    "split by a fixed length and never repeat the same event twice. A short key moment "
    "(the product visibly working, the result appearing) gets its own event even if it "
    "lasts one or two seconds. Use the tile times for start and end. 'demonstrates' is a "
    "short factual statement of what the event shows the product doing or achieving — "
    "empty when the product does nothing in it. Respond with JSON only."
)

PROMPT = """PRODUCT: {name}
VIDEO: {total:.1f} s, sampled every {step:.2f} s, {sheets} contact sheet(s) in order.
CAMERA CUTS detected by ffmpeg (hints, may be incomplete): {cuts}

Return JSON:
{{"summary": "<what the whole video shows, one or two sentences>",
  "events": [{{
    "start": 0.0,
    "end": 0.0,
    "description": "<what happens in this event, one sentence>",
    "product_visible": true,
    "demonstrates": "<what the product is shown doing, or empty>",
    "quality": "good|shaky|dark|blurry|obstructed",
    "usable": true
  }}]}}"""


def _cfg() -> dict:
    return load_config().get("ads_footage") or {}


def _ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def duration_s(video: Path) -> float:
    proc = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(video)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not m:
        hard_stop(PHASE, "footage", str(video), "ffmpeg nie odczytał długości nagrania (uszkodzony plik?)")
    h, mnt, s = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(s)


def scene_cuts(video: Path, threshold: float) -> list[float]:
    proc = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-i", str(video), "-an",
         "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    return sorted(float(x) for x in re.findall(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr))


def sample_frames(video: Path, out_dir: Path, step: float, width: int) -> list[tuple[float, Path]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("t*.jpg"):
        old.unlink()
    proc = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-y", "-i", str(video), "-an",
         "-vf", f"fps=1/{step:.4f},scale={width}:-2,showinfo", "-q:v", "3",
         str(out_dir / "t%05d.jpg")],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    files = sorted(out_dir.glob("t*.jpg"))
    if proc.returncode != 0 or not files:
        hard_stop(PHASE, "ffmpeg", str(video), f"nie udało się wyciągnąć klatek: {proc.stderr[-300:]}")
    times = [float(x) for x in re.findall(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr)]
    if len(times) != len(files):
        times = [i * step for i in range(len(files))]
    return list(zip(times, files))


def _font(size: int):
    from src.common.fonts import pil_font
    acfg = load_config().get("ads_assembly") or {}
    return pil_font(size, acfg.get("font_path"))


def contact_sheets(samples: list[tuple[float, Path]], out_dir: Path, cols: int, rows: int) -> list[Path]:
    from PIL import Image, ImageDraw
    per = cols * rows
    sheets = []
    for n, i in enumerate(range(0, len(samples), per), start=1):
        chunk = samples[i:i + per]
        first = Image.open(chunk[0][1])
        tw, th = first.size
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
        path = out_dir / f"sheet_{n:02d}.jpg"
        sheet.save(path, quality=88)
        sheets.append(path)
    return sheets


def _key(text: str) -> str:
    return re.sub(r"\W+", " ", (text or "").lower()).strip()


def normalise_events(raw: list, total: float, min_s: float) -> list[dict]:
    events = []
    for e in raw or []:
        try:
            a, b = float(e.get("start")), float(e.get("end"))
        except (TypeError, ValueError):
            continue
        a, b = max(0.0, min(a, total)), max(0.0, min(b, total))
        if b <= a:
            continue
        quality = str(e.get("quality") or "").strip()
        events.append({"start": a, "end": b,
                       "description": str(e.get("description") or "").strip(),
                       "product_visible": bool(e.get("product_visible")),
                       "demonstrates": str(e.get("demonstrates") or "").strip(),
                       "quality": quality if quality in QUALITIES else "good",
                       "usable": bool(e.get("usable", True))})
    events.sort(key=lambda e: e["start"])
    out: list[dict] = []
    for e in events:
        if out and e["start"] < out[-1]["end"]:
            e["start"] = out[-1]["end"]
            if e["end"] - e["start"] < 0.3:
                continue
        prev = out[-1] if out else None
        if prev and _key(prev["description"]) == _key(e["description"]) \
                and _key(prev["demonstrates"]) == _key(e["demonstrates"]):
            prev["end"] = e["end"]
            continue
        out.append(e)
    for i, e in enumerate(out):
        limit = out[i + 1]["start"] if i + 1 < len(out) else total
        if e["end"] - e["start"] < min_s:
            e["end"] = min(limit, e["start"] + min_s)
        e["start"], e["end"] = round(e["start"], 2), round(e["end"], 2)
    return out


def _nearest(samples: list[tuple[float, Path]], t: float) -> Path:
    return min(samples, key=lambda s: abs(s[0] - t))[1]


def analyse_video(episode_id: str, rel: str, product_name: str, cfg: dict) -> dict:
    video = episode_dir(episode_id) / "inputs" / rel
    total = duration_s(video)
    cuts = scene_cuts(video, float(cfg.get("scene_threshold", 0.3)))
    step = max(float(cfg.get("sample_every_s", 1.0)), total / max(1, int(cfg.get("max_frames", 120))))
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", Path(rel).stem)
    frames_dir = episode_dir(episode_id) / "footage" / stem
    samples = sample_frames(video, frames_dir, step, int(cfg.get("frame_width", 384)))
    sheets = contact_sheets(samples, frames_dir, int(cfg.get("sheet_cols", 4)), int(cfg.get("sheet_rows", 3)))
    print(f"[{PHASE}] {rel}: {total:.1f} s, cięć: {len(cuts)}, klatek: {len(samples)} (co {step:.2f} s), "
          f"arkuszy: {len(sheets)} — model ogląda całe nagranie", flush=True)

    data = common.call_json(PHASE, episode_id, PROMPT.format(
        name=product_name or "product", total=total, step=step, sheets=len(sheets),
        cuts=", ".join(f"{c:.1f} s" for c in cuts) or "none",
    ), SYSTEM, "KV_vlm", vision_images=[str(p) for p in sheets])
    events = normalise_events(data.get("events"), total, float(cfg.get("min_segment_s", 1.5)))
    if not events:
        path = common.dump(episode_id, PHASE, str(data))
        hard_stop(PHASE, "events", None, f"model nie zwrócił żadnego poprawnego zdarzenia (odpowiedź: {path})")

    out_segments = []
    for i, e in enumerate(events, start=1):
        a, b = e["start"], e["end"]
        frames = {label: f"{stem}/{_nearest(samples, t).name}"
                  for label, t in (("start", a), ("mid", (a + b) / 2), ("end", b))}
        seg = {"id": f"{stem}_s{i:02d}", "start": a, "end": b, "duration": round(b - a, 2),
               "frames": frames, **{k: e[k] for k in ("description", "product_visible", "demonstrates",
                                                       "quality", "usable")}}
        out_segments.append(seg)
        print(f"[{PHASE}]   {seg['id']} {a:.1f}-{b:.1f} s | produkt: {'tak' if seg['product_visible'] else 'nie'}"
              f" | {seg['quality']} | {seg['demonstrates'] or seg['description'][:80]}", flush=True)
    return {"file": rel, "duration_s": round(total, 2), "method": METHOD, "sample_every_s": round(step, 3),
            "summary": str(data.get("summary") or "").strip(), "segments": out_segments,
            "analysed_at": datetime.now().isoformat(timespec="seconds")}


def run(episode_id: str) -> dict:
    form = read_form(episode_id)
    if not form["sources"].get("footage"):
        hard_stop(PHASE, "sources.footage", False, "źródło „Nagrania produktu” jest wyłączone w K0")
    videos_dir = episode_dir(episode_id) / "inputs" / "footage"
    videos = sorted(f"footage/{p.name}" for p in videos_dir.glob("*")
                    if p.is_file() and not p.name.startswith(".")) if videos_dir.exists() else []
    if not videos:
        hard_stop(PHASE, "inputs/footage", None, "brak nagrań — wgraj wideo w K0")
    try:
        existing = {v["file"]: v for v in read_artifact(episode_id, "footage").get("videos") or []}
    except FileNotFoundError:
        existing = {}

    cfg = _cfg()
    result_videos = []
    for rel in videos:
        old = existing.get(rel)
        if old and old.get("segments") and old.get("method") == METHOD:
            print(f"[{PHASE}] {rel} — już przeanalizowane, pomijam", flush=True)
            result_videos.append(old)
            continue
        if old:
            print(f"[{PHASE}] {rel} — analiza starą metodą (stałe kawałki), liczę od nowa", flush=True)
        result_videos.append(analyse_video(episode_id, rel, form["product"]["name"], cfg))
    data = {"generated_at": datetime.now().isoformat(timespec="seconds"),
            "model": common.llm.model_name("ads_vlm", common.model_for(episode_id, "KV_vlm")),
            "videos": result_videos}
    write_artifact(episode_id, "footage", data)
    n = sum(len(v["segments"]) for v in result_videos)
    usable = sum(1 for v in result_videos for s in v["segments"] if s.get("usable"))
    print(f"[{PHASE}] OK — nagrań: {len(result_videos)}, fragmentów: {n} (nadaje się: {usable}). "
          f"Sprawdź opisy w UI; potem K1 (fakty z nagrań) i K5 (ujęcia z nagrań).", flush=True)
    return data


def main() -> None:
    common.phase_main(PHASE, run, "KV — analiza nagrań produktu (tryb Reklamy)")


if __name__ == "__main__":
    main()
