from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.r5_motion import plan_clips, zwolnij_ollame
from src.reklamy import store
from src.reklamy.k6_cast import chosen_script
from src.reklamy.k8_frames import frame_scenes
from src.common.venvs import venv_python

PHASE = "K9"
REPO_ROOT = Path(__file__).resolve().parents[2]
WAN_PYTHON = venv_python(REPO_ROOT / "venv-wan")


def _audio(episode_id: str, sid: str) -> dict:
    return ((store.read_audio(episode_id)["scenes"].get(sid) or {}).get("audio") or {})


def scene_plan(episode_id: str) -> list[dict]:
    frames = store.read_frames(episode_id)["scenes"]
    out = []
    for sc in frame_scenes(chosen_script(episode_id)):
        f = frames.get(sc["id"]) or {}
        a = _audio(episode_id, sc["id"])
        length = float(a.get("duration_s") or 0) if sc["kind"] == "s2v" else max(float(sc.get("duration_s") or 0),
                                                                             float(a.get("duration_s") or 0))
        motion = (f.get("motion") or {}).get("prompt") or ""
        sig_src = [sc["kind"], f.get("chosen"), motion, round(length, 2), a.get("file"), a.get("created_at")]
        out.append({"id": sc["id"], "kind": sc["kind"], "frame": f.get("chosen"), "approved": bool(f.get("approved")),
                    "motion": motion, "audio": a.get("file"), "length_s": round(length, 2),
                    "sig": hashlib.sha1(json.dumps(sig_src).encode("utf-8")).hexdigest()[:12]})
    return out


def view(episode_id: str) -> dict:
    data = store.read_video(episode_id)
    d = store.episode_dir(episode_id)
    scenes, problems = [], []
    for p in scene_plan(episode_id):
        e = data["scenes"].get(p["id"]) or {}
        issues = []
        if not p["frame"] or not p["approved"] or not p["motion"]:
            issues.append({"level": "error", "text": "brak zatwierdzonej klatki albo opisu ruchu (karta 8)"})
        elif p["kind"] == "s2v" and not p["audio"]:
            issues.append({"level": "error", "text": "brak nagrania kwestii (karta 7)"})
        elif not e.get("file") or not (d / e["file"]).is_file():
            issues.append({"level": "error", "text": "brak wideo"})
        elif e.get("sig") != p["sig"]:
            issues.append({"level": "error", "text": "wideo nieaktualne (zmieniła się klatka, opis ruchu albo nagranie)"})
        problems += [{"level": i["level"], "text": f"{p['id']}: {i['text']}"} for i in issues]
        scenes.append({**p, "file": e.get("file"), "seed": e.get("seed"), "clips": e.get("clips") or [],
                       "created_at": e.get("created_at"), "issues": issues})
    return {"scenes": scenes, "problems": problems}


def check_ready(episode_id: str) -> None:
    errors = [p["text"] for p in view(episode_id)["problems"] if p["level"] == "error"]
    if errors:
        raise ValueError("do poprawy: " + "; ".join(errors))


def _ffmpeg(args: list[str]) -> None:
    proc = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        hard_stop(PHASE, "ffmpeg", " ".join(args[-3:]), proc.stderr[-400:])


def embed(episode_id: str, items: list[tuple[str, str]], log) -> None:
    import gc

    import torch

    from src.phases.f5_embed import STATIC_DEFAULT_SUFFIX, build_umt5, embed_prompts, extract_tokenizer

    tcfg = load_config().get("text_embed") or {}
    device, model_path = tcfg.get("device") or "cuda:1", tcfg.get("model_path")
    if not model_path:
        hard_stop(PHASE, "text_embed.model_path", model_path, "brak ścieżki do umT5-xxl w configu")
    log(f"umT5 na {device}: {len(items)} opis(y) ruchu")
    tokenizer = extract_tokenizer(model_path)
    model = build_umt5(model_path, device)
    try:
        for prompt, path in items:
            text = f"{prompt.rstrip().rstrip('.')}. {STATIC_DEFAULT_SUFFIX}"
            path.parent.mkdir(parents=True, exist_ok=True)
            torch.save(embed_prompts([text], model, tokenizer, device)[0], path)
            log(f"  -> {path.name}")
    finally:
        del model
        gc.collect()
        torch.cuda.empty_cache()


def run_wan(episode_id: str, log) -> None:
    if not WAN_PYTHON.is_file():
        hard_stop(PHASE, "venv-wan", str(WAN_PYTHON), "brak interpretera venv-wan (ten sam, którego używa R6)")
    cmd = [str(WAN_PYTHON), "-m", "src.reklamy.k9_wan", episode_id]
    log(f"WAN I2V -> {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=str(REPO_ROOT))
    if result.returncode != 0:
        hard_stop(PHASE, "WAN I2V (venv-wan)", result.returncode, "generowanie zakończyło się błędem — log powyżej")


def concat(episode_id: str, clips: list[str], length: float, dest: Path) -> None:
    d = store.episode_dir(episode_id)
    fps = int((load_config().get("video_gen") or {}).get("fps", 16))
    args: list[str] = []
    for c in clips:
        args += ["-i", str(d / c)]
    n = len(clips)
    norm = "".join(f"[{i}:v]fps={fps},settb=AVTB,format=yuv420p,setsar=1[v{i}];" for i in range(n))
    graph = f"{norm}{''.join(f'[v{i}]' for i in range(n))}concat=n={n}:v=1:a=0[out]"
    _ffmpeg([*args, "-filter_complex", graph, "-map", "[out]", "-t", f"{length:.3f}", "-an",
             "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(dest)])


def run_s2v(episode_id: str, p: dict, dest: Path, log) -> None:
    from src.rolki_wan_audio.w6_s2v import (
        _move_comfy_output,
        _queue_prompt,
        _stage_file_for_comfy,
        _wait_for_result,
        build_s2v_config,
        build_s2v_prompt,
        get_audio_duration_seconds,
    )

    s2v = build_s2v_config(load_config(), {}, None)
    d = store.episode_dir(episode_id)
    audio = d / p["audio"]
    duration = get_audio_duration_seconds(audio)
    tag = f"reklama_{episode_id[-12:]}_{p['id']}"
    img = _stage_file_for_comfy(Path(s2v["comfy_input_dir"]), d / p["frame"], tag)
    aud = _stage_file_for_comfy(Path(s2v["comfy_input_dir"]), audio, tag)
    try:
        graph, chunks = build_s2v_prompt(image_filename=img.name, audio_filename=aud.name, audio_duration_s=duration,
                                         prompt=p["motion"], s2v=s2v, tag=tag)
        log(f"S2V {p['id']}: {duration:.1f} s -> {chunks} chunk(ów), {s2v['width']}x{s2v['height']}, "
            f"steps {s2v['steps']} cfg {s2v['cfg']} | {s2v['comfy_url']}")
        try:
            pid = _queue_prompt(s2v["comfy_url"], graph)
            outputs = _wait_for_result(s2v["comfy_url"], pid, f"[{PHASE}]", timeout_s=s2v["wait_timeout_s"])
        except Exception as exc:
            hard_stop(PHASE, "ComfyUI S2V", s2v["comfy_url"], f"{exc} — czy ComfyUI działa?")
        _move_comfy_output(Path(s2v["comfy_output_dir"]), outputs, dest)
    finally:
        img.unlink(missing_ok=True)
        aud.unlink(missing_ok=True)


def run(episode_id: str) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k8"):
        hard_stop(PHASE, "karta 8", None, "najpierw zatwierdź kartę 8 (Klatki)")
    data = store.read_video(episode_id)
    req = data.get("request") or {}
    mode = req.get("mode")
    if mode not in ("generate", "regenerate"):
        hard_stop(PHASE, "zlecenie", mode, "brak zlecenia — uruchom z karty 9")
    data["request"] = None
    log = lambda msg: print(msg, flush=True)
    plans = {p["id"]: p for p in scene_plan(episode_id)}
    current = {s["id"]: s for s in view(episode_id)["scenes"]}
    wanted = [s for s in (req.get("scenes") or list(plans)) if s in plans]
    if mode == "generate" and req.get("only_stale", True):
        wanted = [s for s in wanted if current[s]["issues"]]
    for s in wanted:
        p = plans[s]
        if not p["frame"] or not p["approved"] or not p["motion"]:
            hard_stop(PHASE, "karta 8", s, "scena bez zatwierdzonej klatki albo opisu ruchu")
        if p["kind"] == "s2v" and not p["audio"]:
            hard_stop(PHASE, "karta 7", s, "brak nagrania kwestii")
    if not wanted:
        log("wszystkie sceny mają aktualne wideo")
        store.write_video(episode_id, data)
        return 0

    d = store.episode_dir(episode_id)
    seg = float((load_config().get("reels_motion") or {}).get("segment_max_s", 5.0))
    i2v = [plans[s] for s in wanted if plans[s]["kind"] == "i2v"]
    s2v = [plans[s] for s in wanted if plans[s]["kind"] == "s2v"]
    for p in i2v + s2v:
        old = data["scenes"].get(p["id"]) or {}
        seed = random.randint(0, 2**31 - 1) if (mode == "regenerate" or not old.get("seed") or old.get("sig") != p["sig"]) \
            else int(old["seed"])
        data["scenes"][p["id"]] = {"kind": p["kind"], "seed": seed, "sig": None, "file": None, "clips": [],
                                   "length_s": p["length_s"]}
    if backends.is_api("video"):
        from src.common import api_video
        from src.rolki_wan_audio.w6_s2v import build_s2v_config, get_audio_duration_seconds
        cfg = load_config()
        rv, wa = cfg.get("reklamy_video") or {}, cfg.get("wan_audio_video") or {}
        i2v_side = min(int(rv.get("i2v_width") or wa.get("width", 704)), int(rv.get("i2v_height") or wa.get("height", 1024)))
        sc = build_s2v_config(cfg, {}, None)
        s2v_side = min(int(sc["width"]), int(sc["height"]))
        log(f"wideo przez API (fal.ai): {len(i2v) + len(s2v)} scen = tyle płatnych zadań")
        for p in i2v + s2v:
            e = data["scenes"][p["id"]]
            dest = d / "video" / p["id"] / "scene.mp4"
            if p["kind"] == "s2v":
                audio = d / p["audio"]
                api_video.s2v(d / p["frame"], audio, p["motion"], get_audio_duration_seconds(audio), dest, e["seed"],
                              PHASE, log, side=s2v_side)
            else:
                api_video.i2v(d / p["frame"], p["motion"], float(p["length_s"]), dest, e["seed"], PHASE, log, side=i2v_side)
            e.update({"file": f"video/{p['id']}/scene.mp4", "sig": p["sig"], "created_at": store.now()})
            store.write_video(episode_id, data)
            log(f"  -> video/{p['id']}/scene.mp4")
        i2v, s2v = [], []
    else:
        zwolnij_ollame(load_config()["reklamy_llm"]["base_url"], tag=f"[{PHASE}]")

    if i2v:
        jobs, embeds = [], []
        for p in i2v:
            e = data["scenes"][p["id"]]
            clips = plan_clips({"id": p["id"], "duration_s": p["length_s"]}, seg)
            for c in clips:
                c["file"] = f"video/{p['id']}/{c['id']}.mp4"
            e["clips"] = clips
            emb = d / "video" / p["id"] / "motion.pt"
            embeds.append((p["motion"], emb))
            jobs.append({"scene": p["id"], "keyframe": p["frame"], "embed": f"video/{p['id']}/motion.pt",
                         "seed": e["seed"], "clips": clips})
            log(f"{p['id']} I2V: {p['length_s']} s -> {len(clips)} odcinek/ów po ≤{seg:g} s, seed {e['seed']}")
        embed(episode_id, embeds, log)
        data["wan_jobs"] = jobs
        store.write_video(episode_id, data)
        run_wan(episode_id, log)
        data = store.read_video(episode_id)
        for p in i2v:
            e = data["scenes"][p["id"]]
            missing = [c["file"] for c in e["clips"] if not (d / c["file"]).is_file()]
            if missing:
                hard_stop(PHASE, "WAN I2V", missing, "brak plików odcinków po generowaniu")
            dest = d / "video" / p["id"] / "scene.mp4"
            concat(episode_id, [c["file"] for c in e["clips"]], p["length_s"], dest)
            e.update({"file": f"video/{p['id']}/scene.mp4", "sig": p["sig"], "created_at": store.now()})
            store.write_video(episode_id, data)
            log(f"  -> video/{p['id']}/scene.mp4 ({p['length_s']} s)")
        data["wan_jobs"] = []

    for p in s2v:
        dest = d / "video" / p["id"] / "scene.mp4"
        run_s2v(episode_id, p, dest, log)
        data["scenes"][p["id"]].update({"file": f"video/{p['id']}/scene.mp4", "sig": p["sig"], "created_at": store.now()})
        store.write_video(episode_id, data)
        log(f"  -> video/{p['id']}/scene.mp4")

    store.write_video(episode_id, data)
    store.clear_approvals_from(episode_id, "k9")
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 9: Wideo")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
