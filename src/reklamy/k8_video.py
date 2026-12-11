from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import requests

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import common, services
from src.reklamy.episodes import episode_dir, read_artifact, read_form, write_artifact
from src.common.venvs import venv_python

PHASE = "K8"
MAX_FRAMES_PER_SEGMENT = 81
REPO_ROOT = Path(__file__).resolve().parents[2]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _cfg() -> dict:
    return load_config().get("ads_video") or {}


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def target_size(fmt: str, kind: str) -> tuple[int, int]:
    sizes = (_cfg().get("sizes") or {}).get(kind) or {}
    default = {"i2v": {"9:16": [480, 832], "1:1": [640, 640], "16:9": [832, 480]},
               "s2v": {"9:16": [704, 1024], "1:1": [832, 832], "16:9": [1024, 576]}}[kind]
    w, h = sizes.get(fmt) or default[fmt]
    return int(w), int(h)


def fps() -> int:
    return int(load_config()["video_gen"].get("fps", 16))


def shot_keys(shot: dict, script: dict) -> list[tuple[str, str | None]]:
    if shot["type"] == "s2v" and "hook" in (shot.get("lines") or []):
        return [(f"{shot['id']}@{h['id']}", h["id"]) for h in script.get("hooks") or []]
    return [(shot["id"], None)]


def shot_prompt(shot: dict) -> str:
    style = str(_cfg().get("prompt_suffix") or "")
    return " ".join(x for x in (shot.get("start_frame", ""), shot.get("action", ""),
                                f"Camera: {shot.get('camera') or 'static'}.", style) if x).strip()


def shot_audio(episode_id: str, sid: str, shot: dict, hook_variant: str | None, audio: dict,
               out: Path) -> float:
    import soundfile as sf
    lines = (audio.get("scripts", {}).get(sid) or {}).get("lines") or {}
    rate = None
    parts = []
    for lid in shot.get("lines") or []:
        key = hook_variant if lid == "hook" else lid
        entry = lines.get(key)
        if not entry:
            hard_stop(PHASE, "audio", f"{sid}:{key}", "brak audio linii — uruchom K7")
        data, sr = sf.read(str(episode_dir(episode_id) / "audio" / entry["file"]), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        if rate not in (None, sr):
            hard_stop(PHASE, "audio", f"{sid}:{key}", f"linie ujęcia mają różne częstotliwości ({rate} i {sr} Hz) — "
                                                     "nagraj je ponownie w K7")
        rate = sr
        parts += [data, np.zeros(int(0.3 * sr), dtype=np.float32)]
    rate = rate or 48000
    wav = np.concatenate(parts[:-1]) if parts else np.zeros(1, dtype=np.float32)
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out), wav, rate)
    return wav.size / rate


def qc(path: Path, expected_s: float) -> dict:
    import imageio.v3 as iio
    cfg = _cfg()
    try:
        frames = iio.imread(str(path), plugin="pyav")
    except Exception as exc:
        return {"pass": False, "problems": [f"nie da się odczytać: {exc}"]}
    n = len(frames)
    rate = fps()
    duration = n / rate if n else 0.0
    step = max(1, n // 24)
    sample = frames[::step].astype(np.float32)
    lum = sample.mean(axis=(1, 2, 3))
    black = float((lum < float(cfg.get("black_luma", 12))).mean()) if len(lum) else 1.0
    diffs = np.abs(np.diff(sample, axis=0)).mean(axis=(1, 2, 3)) if len(sample) > 1 else np.array([0.0])
    motion = float(diffs.mean())
    problems = []
    if black > float(cfg.get("max_black_ratio", 0.1)):
        problems.append(f"czarne klatki: {black:.0%}")
    if motion < float(cfg.get("min_motion", 0.4)):
        problems.append(f"obraz prawie nieruchomy (ruch {motion:.2f})")
    if duration + 0.05 < expected_s:
        problems.append(f"klip {duration:.2f} s krótszy niż ujęcie {expected_s:.2f} s")
    return {"pass": not problems, "problems": problems, "frames": n, "duration_s": round(duration, 2),
            "black_ratio": round(black, 3), "motion": round(motion, 2)}


def comfy_free(url: str) -> None:
    try:
        requests.post(f"{url}/free", json={"unload_models": True, "free_memory": True}, timeout=10)
    except requests.RequestException:
        pass


def cut_footage(episode_id: str, shot: dict, fmt: str, out: Path) -> None:
    seg = shot.get("footage") or {}
    src = episode_dir(episode_id) / "inputs" / seg.get("video", "")
    if not src.is_file():
        hard_stop(PHASE, "footage", str(src), "brak nagrania źródłowego (KV)")
    w, h = target_size(fmt, "i2v")
    w, h = w * 2, h * 2
    dur = float(shot["duration_s"]) + float(_cfg().get("tail_s", 0.5))
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps()}"
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([_ffmpeg(), "-hide_banner", "-y", "-ss", f"{float(seg.get('start', 0)):.3f}",
                           "-i", str(src), "-t", f"{dur:.3f}", "-an", "-vf", vf,
                           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", str(out)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        hard_stop(PHASE, "ffmpeg", str(src), proc.stderr[-400:])


def embed_i2v(tasks: list[dict]) -> None:
    import gc

    import torch

    from src.phases.f5_embed import STATIC_DEFAULT_SUFFIX, build_umt5, embed_prompts, extract_tokenizer
    text_cfg = load_config().get("text_embed") or {}
    device = text_cfg.get("device") or "cuda:1"
    model_path = text_cfg.get("model_path")
    if not model_path:
        hard_stop(PHASE, "text_embed.model_path", None, "brak ścieżki do umT5 w configu")
    print(f"[{PHASE}] embeddingi umT5 ({device}) dla {len(tasks)} ujęć i2v", flush=True)
    tokenizer = extract_tokenizer(model_path)
    model = build_umt5(model_path, device)
    try:
        for t in tasks:
            text = f"{t['prompt'].rstrip().rstrip('.')}. {STATIC_DEFAULT_SUFFIX}"
            emb = embed_prompts([text], model, tokenizer, device)[0]
            Path(t["embeds"]).parent.mkdir(parents=True, exist_ok=True)
            torch.save(emb, t["embeds"])
    finally:
        del model
        gc.collect()
        torch.cuda.empty_cache()


def run_wan(tasks: list[dict], size: tuple[int, int], episode_id: str) -> None:
    wan_python = venv_python(REPO_ROOT / "venv-wan")
    if not wan_python.is_file():
        hard_stop(PHASE, "venv-wan", str(wan_python), "brak venv-wan (silnik WAN i2v)")
    tasks_file = episode_dir(episode_id) / "video" / "_wan_tasks.json"
    tasks_file.parent.mkdir(parents=True, exist_ok=True)
    tasks_file.write_text(json.dumps({"size": list(size), "items": tasks}, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    import os
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run([str(wan_python), "-u", "-m", "src.reklamy.k8_wan_worker", str(tasks_file)],
                          cwd=str(REPO_ROOT), env=env)
    if proc.returncode != 0:
        hard_stop(PHASE, "WAN i2v", proc.returncode, "worker WAN zakończył się błędem — zobacz log wyżej")


def run_s2v(task: dict) -> None:
    from src.rolki_wan_audio import w6_s2v as w6
    s2v = w6.build_s2v_config(load_config(), {"width": task["size"][0], "height": task["size"][1]})
    tag = task["id"]
    image = w6._stage_file_for_comfy(Path(s2v["comfy_input_dir"]), Path(task["init_image"]), tag)
    audio = w6._stage_file_for_comfy(Path(s2v["comfy_input_dir"]), Path(task["audio"]), tag)
    try:
        graph, chunks = w6.build_s2v_prompt(image_filename=image.name, audio_filename=audio.name,
                                            audio_duration_s=task["audio_s"],
                                            prompt=task["prompt"] + s2v["prompt_suffix"], s2v=s2v, tag=tag)
        print(f"[{PHASE}] S2V {tag}: {task['audio_s']:.1f} s audio -> {chunks} chunk(ów)", flush=True)
        prompt_id = w6._queue_prompt(s2v["comfy_url"], graph)
        outputs = w6._wait_for_result(s2v["comfy_url"], prompt_id, f"[{PHASE}]", timeout_s=s2v["wait_timeout_s"])
        w6._move_comfy_output(Path(s2v["comfy_output_dir"]), outputs, Path(task["out"]))
    finally:
        image.unlink(missing_ok=True)
        audio.unlink(missing_ok=True)


def run(episode_id: str, only: str | None = None) -> dict:
    common.require_ready(episode_id, PHASE)
    form = read_form(episode_id)
    fmt = form["market"]["format"]
    frames = read_artifact(episode_id, "frames")
    audio = read_artifact(episode_id, "audio")
    boards = [b for b in read_artifact(episode_id, "storyboard").get("storyboards") or []
              if (frames.get("approved") or {}).get(b["script_id"])]
    if not boards:
        hard_stop(PHASE, "frames.json", None, "brak zatwierdzonych klatek — zatwierdź w K6")
    scripts = {s["id"]: s for s in read_artifact(episode_id, "scripts").get("scripts") or []}
    try:
        video = read_artifact(episode_id, "video")
    except FileNotFoundError:
        video = {"boards": {}}
    video.setdefault("boards", {})
    target = tuple(only.split(":", 1)) if only else None
    rate = fps()
    tail = float(_cfg().get("tail_s", 0.5))

    i2v, s2v, cuts = [], [], []
    for board in boards:
        sid = board["script_id"]
        script = scripts.get(sid)
        bframes = (frames.get("boards") or {}).get(sid) or {}
        bvideo = video["boards"].setdefault(sid, {})
        for shot in board.get("shots") or []:
            if shot["type"] == "card":
                continue
            for key, variant in shot_keys(shot, script):
                if target and (sid, key) != target:
                    continue
                entry = bvideo.setdefault(key, {"candidates": [], "selected": None})
                if entry["candidates"] and not target:
                    continue
                n = len(entry["candidates"]) + 1
                out = episode_dir(episode_id) / "video" / sid / f"{key.replace('@', '_')}_c{n}.mp4"
                base = {"sid": sid, "key": key, "shot": shot, "out": str(out), "n": n}
                if shot["type"] == "footage":
                    cuts.append(base)
                    continue
                fe = bframes.get(shot["id"]) or {}
                if fe.get("selected") is None or not fe.get("candidates"):
                    hard_stop(PHASE, "frames", f"{sid}:{shot['id']}", "ujęcie bez wybranej klatki — K6")
                init = episode_dir(episode_id) / "frames" / fe["candidates"][fe["selected"]]["file"]
                seed = random.randint(0, 2**31 - 1)
                if shot["type"] == "i2v":
                    need = int(np.ceil((float(shot["duration_s"]) + tail) * rate))
                    frames_n = min(MAX_FRAMES_PER_SEGMENT, ((need - 1 + 3) // 4) * 4 + 1)
                    i2v.append({**base, "id": f"{sid}:{key}", "init_image": str(init), "seed": seed,
                                "n_frames": frames_n, "prompt": shot_prompt(shot),
                                "embeds": str(out.with_suffix(".pt"))})
                else:
                    wav = out.with_suffix(".wav")
                    secs = shot_audio(episode_id, sid, shot, variant, audio, wav)
                    s2v.append({**base, "id": f"{sid}_{key.replace('@', '_')}", "init_image": str(init),
                                "audio": str(wav), "audio_s": secs, "prompt": shot_prompt(shot),
                                "size": target_size(fmt, "s2v"), "seed": seed})
    if target and not (i2v or s2v or cuts):
        hard_stop(PHASE, "--shot", only, "nie znaleziono ujęcia wideo o takim kluczu")
    print(f"[{PHASE}] do zrobienia: i2v {len(i2v)}, s2v {len(s2v)}, nagrania {len(cuts)}", flush=True)

    def record(task: dict, kind: str, extra: dict | None = None) -> None:
        out = Path(task["out"])
        expected = float(task["audio_s"]) if kind == "s2v" else float(task["shot"]["duration_s"])
        check = qc(out, expected)
        entry = video["boards"][task["sid"]][task["key"]]
        entry["candidates"].append({"file": out.relative_to(episode_dir(episode_id) / "video").as_posix(),
                                    "kind": kind, "seed": task.get("seed"), "qc": check,
                                    "prompt": task.get("prompt"), "created_at": _now(), **(extra or {})})
        cur = entry["candidates"][entry["selected"]] if entry["selected"] is not None else None
        if cur is None or (target and (check["pass"] or not cur["qc"]["pass"])):
            entry["selected"] = len(entry["candidates"]) - 1
        write_artifact(episode_id, "video", video)
        print(f"[{PHASE}] {task['sid']}:{task['key']} [{kind}] "
              + ("QC OK" if check["pass"] else "QC: " + "; ".join(check["problems"])), flush=True)

    for task in cuts:
        cut_footage(episode_id, task["shot"], fmt, Path(task["out"]))
        record(task, "footage")

    if i2v or s2v:
        services.free_vram(f"[{PHASE}]")
        if services.port_open(int((load_config().get("ads_music") or {}).get("port", 8001))):
            services.acestep_stop(f"[{PHASE}]")
        comfy_url = (load_config().get("wan_audio_video") or {}).get("comfy_url", "http://127.0.0.1:8188")
        if s2v:
            try:
                requests.get(f"{comfy_url}/system_stats", timeout=5).raise_for_status()
            except requests.RequestException:
                hard_stop(PHASE, "ComfyUI", comfy_url,
                          "ComfyUI nie odpowiada — ujęcia s2v idą przez graf S2V z W6. Uruchom ComfyUI "
                          "(albo podaj komendę startu, żeby backend robił to sam).")
        if i2v:
            comfy_free(comfy_url)
            embed_i2v(i2v)
            run_wan(i2v, target_size(fmt, "i2v"), episode_id)
            for task in i2v:
                Path(task["embeds"]).unlink(missing_ok=True)
                record(task, "i2v")
        for task in s2v:
            run_s2v(task)
            record(task, "s2v", {"hook_variant": task["key"].split("@")[1] if "@" in task["key"] else None})

    video["generated_at"] = _now()
    write_artifact(episode_id, "video", video)
    bad = [f"{sid}:{k}" for sid, b in video["boards"].items() for k, e in b.items()
           if e.get("candidates") and e["selected"] is not None
           and not e["candidates"][e["selected"]]["qc"]["pass"]]
    print(f"[{PHASE}] OK — klipy z uwagami QC: {', '.join(bad) or 'brak'}. Wybierz kandydatów w UI "
          "i przejdź do montażu (K9).", flush=True)
    return video


def main() -> None:
    parser = argparse.ArgumentParser(description="K8 — wideo ujęć (tryb Reklamy)")
    parser.add_argument("episode_id")
    parser.add_argument("--shot", default=None, help="<script_id>:<klucz> — nowy kandydat (np. c1_en:s1@h2)")
    args = parser.parse_args()
    try:
        run(args.episode_id, args.shot)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"[HARD-STOP @ {PHASE}] {exc}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
