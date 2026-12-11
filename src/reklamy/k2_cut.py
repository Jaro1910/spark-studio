from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

from src.common import llm_client
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import store

PHASE = "K2"

SYSTEM = (
    "You are the vision analyst of an automated video-advertising production pipeline. The client "
    "uploaded their own video and selected this fragment to be used in the ad; later stages will plan "
    "the ad and cut this fragment into it. Describe only what is actually visible (and, if given, what "
    "is said). Never guess what is not shown. Write all descriptions in {lang}. Respond with a JSON "
    "object only."
)

PROMPT = """{product}FRAGMENT: {start:.2f}-{end:.2f} s of the client's video "{name}" ({length:.1f} s long).
You see the WHOLE fragment: {count} contact sheet(s). Frames go left to right, top to bottom; each
frame shows its time in the video (seconds). A frame every {step:.2f} s. Sheets:
{ranges}
SPEECH IN THE FRAGMENT (times in the video; may be empty):
{speech}

Describe the fragment from its first to its last second. Return JSON:
{{"summary": "<what the fragment shows>",
  "events": [{{"start": 0.0, "end": 0.0, "what_happens": "<what happens>"}}],
  "product_visible": true,
  "people": "<people visible and what they do, or empty>",
  "setting": "<place, light, weather>",
  "camera": "<framing and camera movement>",
  "quality": "<technical quality: sharpness, shake, exposure>",
  "notes": "<anything that matters for using this fragment in an ad>"}}"""


def _cfg() -> dict:
    return load_config().get("reklamy_cut") or {}


def _ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([_ffmpeg(), "-hide_banner", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", Path(text).stem)[:60] or "video"


def sample_frames(video: Path, a: float, b: float, step: float, width: int, out_dir: Path) -> list[tuple[float, Path]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("t*.jpg"):
        old.unlink()
    vf = f"trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,fps=1/{step:.4f},scale={width}:-2,showinfo"
    proc = _run(["-y", "-i", str(video), "-an", "-vf", vf, "-q:v", "3", str(out_dir / "t%05d.jpg")])
    files = sorted(out_dir.glob("t*.jpg"))
    if proc.returncode != 0 or not files:
        hard_stop(PHASE, "ffmpeg", str(video), f"nie wyciągnięto klatek fragmentu {a}-{b} s: {proc.stderr[-300:]}")
    times = [a + float(x) for x in re.findall(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr)]
    if len(times) != len(files):
        hard_stop(PHASE, "ffmpeg", str(video), f"liczba klatek ({len(files)}) różna od liczby czasów ({len(times)})")
    return list(zip(times, files))


def _font(size: int):
    from src.common.fonts import pil_font
    return pil_font(size)


def contact_sheets(samples: list[tuple[float, Path]], out_dir: Path, cols: int, rows: int) -> list[dict]:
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


class Whisper:
    def __init__(self) -> None:
        self.model = None

    def load(self):
        if self.model is None:
            try:
                import torch
                torch_lib = Path(torch.__file__).parent / "lib"
                if hasattr(os, "add_dll_directory") and torch_lib.is_dir():
                    os.add_dll_directory(str(torch_lib))
            except ImportError:
                pass
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                hard_stop(PHASE, "pakiet", "faster-whisper",
                          "brak pakietu faster-whisper — venv\\Scripts\\activate && pip install faster-whisper")
            cfg = _cfg().get("whisper") or {}
            print(f"[{PHASE}] Whisper {cfg.get('model', 'large-v3')} — ładowanie", flush=True)
            self.model = WhisperModel(cfg.get("model", "large-v3"), device=cfg.get("device", "cuda"),
                                      device_index=int(cfg.get("device_index", 0)),
                                      compute_type=cfg.get("compute_type", "float16"),
                                      download_root=cfg.get("download_root") or None)
        return self.model

    def transcribe(self, video: Path, a: float, b: float, out_dir: Path, language: str | None) -> dict:
        wav = out_dir / "audio16k.wav"
        out_dir.mkdir(parents=True, exist_ok=True)
        proc = _run(["-y", "-ss", f"{a:.3f}", "-i", str(video), "-t", f"{b - a:.3f}", "-vn", "-ac", "1",
                     "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
        if proc.returncode != 0 or not wav.is_file():
            return {"language": None, "segments": [], "text": "", "note": "nagranie nie ma ścieżki dźwiękowej"}
        segments, info = self.load().transcribe(str(wav), language=(language or None), vad_filter=True)
        segs = [{"start": round(a + s.start, 2), "end": round(a + s.end, 2), "text": s.text.strip()}
                for s in segments if s.text.strip()]
        return {"language": info.language, "segments": segs, "text": " ".join(s["text"] for s in segs)}

    def close(self) -> None:
        if self.model is not None:
            self.model = None
            try:
                import gc

                import torch
                gc.collect()
                torch.cuda.empty_cache()
            except ImportError:
                pass


def _vlm_key(episode_id: str) -> str:
    model = store.read_episode(episode_id)["models"].get("vlm")
    if not model:
        hard_stop(PHASE, "model VLM", None, "wybierz model wizyjny w karcie 2 (lista z ollama list)")
    cfg = load_config()
    runtime = copy.deepcopy(cfg["reklamy_vlm"])
    runtime["model"] = model
    cfg["_reklamy_vlm_runtime"] = runtime
    return "_reklamy_vlm_runtime"


def _parse(raw: str) -> dict:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("w odpowiedzi nie ma obiektu JSON")
    return json.loads(text[start:end + 1])


def ask_vlm(episode_id: str, prompt: str, images: list[str], log_dir: Path) -> dict:
    key = _vlm_key(episode_id)
    system = SYSTEM.format(lang=load_config()["reklamy_vlm"].get("working_language", "Polish"))
    log_dir.mkdir(parents=True, exist_ok=True)
    for attempt in (1, 2):
        try:
            raw = llm_client.generate_vision(prompt=prompt, image_paths=images, system=system, json_mode=True,
                                             config_key=key)
        except PipelineStopError as exc:
            if "image input is not supported" in str(exc) or "mmproj" in str(exc):
                hard_stop(PHASE, "model VLM", load_config()[key]["model"],
                          "ten model nie przyjmuje obrazów — wybierz w karcie 2 model wizyjny")
            raise
        (log_dir / f"vlm_{attempt}.txt").write_text(f"{prompt}\n\n=== ODPOWIEDZ ===\n{raw}", encoding="utf-8")
        try:
            return _parse(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            prompt = f"{prompt}\n\nYOUR PREVIOUS ANSWER WAS NOT VALID JSON ({exc}). Answer with the JSON object only."
    hard_stop(PHASE, "odpowiedź VLM", str(log_dir), "model dwa razy nie zwrócił poprawnego JSON")
    return {}


def run(episode_id: str, only: list[str] | None = None, force: bool = False) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k1"):
        hard_stop(PHASE, "karta 1", None, "najpierw zatwierdź kartę 1 (Materiały)")
    videos = store.cut_videos(episode_id)
    form = store.read_form(episode_id)
    product = form["product_name"]["value"] if form["product_name"].get("use") else ""
    language = form.get("language") or None

    targets = []
    for v in videos:
        for f in v["fragments"]:
            key = f"{v['file']}:{f['id']}"
            if only and key not in only:
                continue
            if f.get("analysis") and not force and not only:
                continue
            targets.append((v, f))
    if not targets:
        print(f"[{PHASE}] nic do analizy — zaznacz fragmenty w karcie 2", flush=True)
        return 0
    print(f"[{PHASE}] fragmentów do analizy: {len(targets)}", flush=True)

    cfg = _cfg()
    base = store.episode_dir(episode_id)
    transcripts: dict[str, dict] = {}
    need_whisper = [(v, f) for v, f in targets if v["whisper"]]
    if need_whisper:
        w = Whisper()
        try:
            for v, f in need_whisper:
                out = base / "cuts" / _slug(v["file"]) / f["id"]
                print(f"[{PHASE}] {v['name']} {f['id']}: transkrypcja {f['start']:.2f}-{f['end']:.2f} s", flush=True)
                transcripts[f"{v['file']}:{f['id']}"] = w.transcribe(base / v["file"], f["start"], f["end"], out, language)
        finally:
            w.close()

    cuts = store.read_cuts(episode_id)
    for v, f in targets:
        a, b = float(f["start"]), float(f["end"])
        out = base / "cuts" / _slug(v["file"]) / f["id"]
        length = b - a
        step = max(float(cfg.get("sample_every_s", 1.0)), length / max(1, int(cfg.get("max_frames", 120))))
        samples = sample_frames(base / v["file"], a, b, step, int(cfg.get("frame_width", 384)), out / "frames")
        last = samples[-1][0]
        if last < b - max(2 * step, 0.1 * length):
            hard_stop(PHASE, "klatki", f"{v['name']} {f['id']}",
                      f"klatki pokrywają tylko {a:.1f}-{last:.1f} s z {a:.1f}-{b:.1f} s — plik ma nieprawidłowe "
                      "znaczniki czasu; przekoduj go (np. ffmpeg -i plik.mp4 -c:v libx264 -r 30 nowy.mp4)")
        sheets = contact_sheets(samples, out, int(cfg.get("sheet_cols", 4)), int(cfg.get("sheet_rows", 3)))
        print(f"[{PHASE}] {v['name']} {f['id']} {a:.2f}-{b:.2f} s: klatek {len(samples)} "
              f"({samples[0][0]:.1f}-{last:.1f} s), wszystkie {len(sheets)} arkuszy w jednym zapytaniu:", flush=True)
        for s in sheets:
            print(f"[{PHASE}]   {s['file']}: {s['start']:.1f}-{s['end']:.1f} s", flush=True)
        tr = transcripts.get(f"{v['file']}:{f['id']}")
        speech = "\n".join(f"  {s['start']:.1f}-{s['end']:.1f} s: {s['text']}" for s in (tr or {}).get("segments", [])) or "  (none)"
        prompt = PROMPT.format(product=f"PRODUCT: {product}\n" if product else "", start=a, end=b, name=v["name"],
                               length=length, count=len(sheets), step=step,
                               ranges="\n".join(f"  sheet {i}: {s['start']:.1f}-{s['end']:.1f} s"
                                                for i, s in enumerate(sheets, start=1)),
                               speech=speech)
        data = ask_vlm(episode_id, prompt, [str(out / s["file"]) for s in sheets], out)
        events = []
        for e in data.get("events") or []:
            try:
                ea, eb = max(a, float(e.get("start"))), min(b, float(e.get("end")))
            except (TypeError, ValueError):
                continue
            if eb > ea:
                events.append({"start": round(ea, 2), "end": round(eb, 2), "what_happens": str(e.get("what_happens") or "")})
        analysis = {k: data.get(k, "") for k in ("summary", "people", "setting", "camera", "quality", "notes")}
        analysis.update({"events": sorted(events, key=lambda x: x["start"]), "product_visible": bool(data.get("product_visible")),
                         "sheets": [{**s, "file": f"cuts/{_slug(v['file'])}/{f['id']}/{s['file']}"} for s in sheets],
                         "model": load_config()["_reklamy_vlm_runtime"]["model"], "generated_at": store.now()})
        frag = next(x for x in cuts["videos"][v["file"]]["fragments"] if x["id"] == f["id"])
        frag["analysis"] = analysis
        frag["transcript"] = tr
        store.write_cuts(episode_id, cuts)
        print(f"[{PHASE}] {v['name']} {f['id']}: {analysis['summary'][:200]}", flush=True)
    store.clear_approvals_from(episode_id, "k2")
    print(f"[{PHASE}] OK — przeanalizowano: {len(targets)}", flush=True)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Reklamy — karta 2: analiza wybranych fragmentów wideo")
    parser.add_argument("episode_id")
    parser.add_argument("--only", action="append", default=[], help="<plik_nagrania>:<fragment>")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        sys.exit(run(args.episode_id, args.only or None, args.force))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
