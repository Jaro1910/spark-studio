from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from pathlib import Path

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.common.venvs import venv_python
from src.film import media, store
from src.film.m5_frames import select_shots

PHASE = "M7"
REPO_ROOT = Path(__file__).resolve().parents[2]
WAN_PYTHON = venv_python(REPO_ROOT / "venv-wan")


def log(msg: str) -> None:
    print(msg, flush=True)


def shot_audio(episode_id: str, shot: dict, dest: Path) -> None:
    lead = float(load_config()["film_tts"]["lead_s"])
    src = store.episode_dir(episode_id) / store.line_rel(shot["id"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    media.ffmpeg(PHASE, ["-i", str(src), "-af", f"adelay={int(lead * 1000)}:all=1,apad", "-t", f"{float(shot['duration_s']):.3f}",
                         "-ac", "1", "-c:a", "pcm_s16le", str(dest)])


def embed(items: list[tuple[str, Path]]) -> None:
    import gc

    import torch

    from src.phases.f5_embed import build_umt5, embed_prompts, extract_tokenizer

    tcfg = load_config().get("text_embed") or {}
    device, model_path = tcfg.get("device") or "cuda:1", tcfg.get("model_path")
    if not model_path:
        hard_stop(PHASE, "text_embed.model_path", model_path, "brak ścieżki do umT5-xxl w configu")
    log(f"[{PHASE}] umT5 na {device}: {len(items)} opisów ruchu")
    tokenizer = extract_tokenizer(model_path)
    model = build_umt5(model_path, device)
    try:
        for text, path in items:
            path.parent.mkdir(parents=True, exist_ok=True)
            torch.save(embed_prompts([text], model, tokenizer, device)[0], path)
    finally:
        del model
        gc.collect()
        torch.cuda.empty_cache()


def run_i2v(episode_id: str, shots: list[dict], data: dict) -> None:
    from src.reels.r5_motion import plan_clips

    d = store.episode_dir(episode_id)
    seg = float(load_config()["film_video"]["segment_max_s"])
    work = d / "video" / "_work"
    jobs, embeds = [], []
    for sh in shots:
        seed = random.randint(0, 2**31 - 1)
        clips = plan_clips({"id": sh["id"], "duration_s": float(sh["duration_s"])}, seg)
        embeds.append((sh["motion"]["prompt"], work / sh["id"] / "motion.pt"))
        jobs.append({"shot": sh["id"], "seed": seed, "duration_s": float(sh["duration_s"]), "clips": clips})
        sh["video_seed"] = seed
    store.write_scenes(episode_id, data)
    embed(embeds)
    (work / "wan_jobs.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
    if not WAN_PYTHON.is_file():
        hard_stop(PHASE, "venv-wan", str(WAN_PYTHON), "brak interpretera venv-wan (ten sam, którego używa R6)")
    cmd = [str(WAN_PYTHON), "-m", "src.film.m7_wan", episode_id]
    log(f"[{PHASE}] WAN I2V: {len(jobs)} ujęć -> {' '.join(cmd)}")
    if subprocess.run(cmd, cwd=str(REPO_ROOT)).returncode != 0:
        hard_stop(PHASE, "WAN I2V (venv-wan)", None, "generowanie zakończyło się błędem — log powyżej; gotowe ujęcia zostały")
    missing = [j["shot"] for j in jobs if not (d / store.video_rel(j["shot"])).is_file()]
    if missing:
        hard_stop(PHASE, "WAN I2V", missing[:10], "brak plików wideo po generowaniu")


def run_s2v(episode_id: str, shots: list[dict], data: dict) -> None:
    from PIL import Image, ImageOps

    from src.rolki_wan_audio.w6_s2v import (_move_comfy_output, _queue_prompt, _stage_file_for_comfy, _wait_for_result,
                                            build_s2v_config, build_s2v_prompt)

    cfg = load_config()
    fv = cfg["film_video"]
    s2v = build_s2v_config(cfg, {"width": int(fv["width"]), "height": int(fv["height"])}, None)
    url = s2v["comfy_url"]
    try:
        requests.get(f"{url}/system_stats", timeout=10).raise_for_status()
    except requests.RequestException as exc:
        hard_stop(PHASE, "ComfyUI", url, f"ComfyUI nie odpowiada ({exc}) — uruchom je; ujęcia z mówiącą twarzą robi S2V")
    d = store.episode_dir(episode_id)
    work = d / "video" / "_work"
    log(f"[{PHASE}] S2V: {len(shots)} ujęć, {s2v['width']}x{s2v['height']}, steps {s2v['steps']} cfg {s2v['cfg']} | {url}")
    for n, sh in enumerate(shots, 1):
        tag = f"film_{episode_id[-12:]}_{sh['id']}"
        frame, audio = work / f"{sh['id']}.png", work / f"{sh['id']}.wav"
        shot_audio(episode_id, sh, audio)
        ImageOps.fit(Image.open(d / store.frame_rel(sh["id"])).convert("RGB"), (s2v["width"], s2v["height"]),
                     Image.LANCZOS).save(frame)
        img = _stage_file_for_comfy(Path(s2v["comfy_input_dir"]), frame, tag)
        aud = _stage_file_for_comfy(Path(s2v["comfy_input_dir"]), audio, tag)
        try:
            graph, chunks = build_s2v_prompt(image_filename=img.name, audio_filename=aud.name,
                                             audio_duration_s=media.wav_seconds(audio), prompt=sh["motion"]["prompt"],
                                             s2v=s2v, tag=tag)
            seed = random.randint(0, 2**31 - 1)
            k = 0
            for key in sorted(graph):
                inputs = graph[key].get("inputs", {})
                if "seed" in inputs and not isinstance(inputs["seed"], list):
                    inputs["seed"] = seed + k
                    k += 1
            log(f"[{PHASE}] S2V {n}/{len(shots)} {sh['id']}: {float(sh['duration_s']):g} s -> {chunks} chunk(ów), seed {seed}")
            try:
                outputs = _wait_for_result(url, _queue_prompt(url, graph), f"[{PHASE}]", timeout_s=s2v["wait_timeout_s"])
            except Exception as exc:
                hard_stop(PHASE, "ComfyUI S2V", sh["id"], f"{exc}")
            _move_comfy_output(Path(s2v["comfy_output_dir"]), outputs, d / store.video_rel(sh["id"]))
            sh["video_seed"] = seed
            store.write_scenes(episode_id, data)
        finally:
            for p in (img, aud, frame, audio):
                p.unlink(missing_ok=True)
    try:
        requests.post(f"{url}/free", json={"unload_models": True, "free_memory": True}, timeout=30)
        log(f"[{PHASE}] ComfyUI: modele zwolnione z kart")
    except requests.RequestException:
        pass


def run_api(episode_id: str, shots: list[dict], data: dict) -> None:
    from PIL import Image, ImageOps

    from src.common import api_video

    fv = load_config()["film_video"]
    size = (int(fv["width"]), int(fv["height"]))
    d = store.episode_dir(episode_id)
    work = d / "video" / "_work"
    work.mkdir(parents=True, exist_ok=True)
    log(f"[{PHASE}] wideo przez API (fal.ai): {len(shots)} ujęć = {len(shots)} płatnych zadań")
    for n, sh in enumerate(shots, 1):
        dur, seed = float(sh["duration_s"]), random.randint(0, 2**31 - 1)
        frame, audio, out = work / f"{sh['id']}.png", work / f"{sh['id']}.wav", d / store.video_rel(sh["id"])
        ImageOps.fit(Image.open(d / store.frame_rel(sh["id"])).convert("RGB"), size, Image.LANCZOS).save(frame)
        log(f"[{PHASE}] {n}/{len(shots)} {sh['id']}")
        try:
            if store.video_kind(sh) == "s2v":
                shot_audio(episode_id, sh, audio)
                api_video.s2v(frame, audio, sh["motion"]["prompt"], dur, out, seed, PHASE, log)
            else:
                api_video.i2v(frame, sh["motion"]["prompt"], dur, out, seed, PHASE, log)
            sh["video_seed"] = seed
            store.write_scenes(episode_id, data)
        finally:
            for p_ in (frame, audio):
                p_.unlink(missing_ok=True)


def run(episode_id: str, scenes: list[str], only: list[str], force: bool) -> int:
    data = store.read_scenes(episode_id)
    d = store.episode_dir(episode_id)
    shots = select_shots(data, scenes, only)
    if not shots:
        hard_stop(PHASE, "ujęcia", scenes or only, "brak ujęć — najpierw M2 (Ujęcia) albo popraw wybór")
    todo = [s for s in shots if force or only or not (d / store.video_rel(s["id"])).is_file()]
    if not todo:
        log(f"[{PHASE}] wszystkie wybrane ujęcia mają wideo")
        return 0
    problems = []
    for sh in todo:
        kind = store.video_kind(sh)
        if not (d / store.frame_rel(sh["id"])).is_file():
            problems.append(f"{sh['id']}: brak klatki (M5)")
        elif not (sh.get("motion") or {}).get("prompt") or sh["motion"].get("kind") != kind:
            problems.append(f"{sh['id']}: brak aktualnego opisu ruchu (M6)")
        elif kind == "s2v" and not (d / store.line_rel(sh["id"])).is_file():
            problems.append(f"{sh['id']}: brak nagrania kwestii (M4)")
    if problems:
        hard_stop(PHASE, "ujęcia", problems[:12], f"ujęcia niegotowe do wideo: {len(problems)}")
    for sh in todo:
        (d / store.video_rel(sh["id"])).unlink(missing_ok=True)
        (d / store.upscaled_rel(sh["id"])).unlink(missing_ok=True)
    for sc in data["scenes"]:
        if any(sh in sc["shots"] for sh in todo):
            (d / store.segment_rel(sc["id"])).unlink(missing_ok=True)
    i2v = [s for s in todo if store.video_kind(s) == "i2v"]
    s2v = [s for s in todo if store.video_kind(s) == "s2v"]
    log(f"[{PHASE}] ujęć do wygenerowania: {len(todo)} (I2V {len(i2v)}, S2V {len(s2v)})")
    if backends.is_api("video"):
        run_api(episode_id, todo, data)
        log(f"[{PHASE}] OK")
        return 0
    from src.reels.r5_motion import zwolnij_ollame
    zwolnij_ollame(load_config()["film_llm"]["base_url"], tag=f"[{PHASE}]")
    if i2v:
        run_i2v(episode_id, i2v, data)
    if s2v:
        run_s2v(episode_id, s2v, data)
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M7: wideo ujęć")
    ap.add_argument("episode_id")
    ap.add_argument("--scene", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    split = lambda s: [x for x in s.split(",") if x]
    try:
        sys.exit(run(args.episode_id, split(args.scene), split(args.only), args.force))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
