from __future__ import annotations

import argparse
import math
import shutil
import sys
import zlib
import time
import wave
from pathlib import Path
from typing import Any

import random

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.rolki_wan_audio.episodes import (
    clip_video_rel,
    episode_dir,
    read_candidates,
    read_episode,
    scene_audio_rel,
    scene_keyframe_rel,
)

CONFIG_KEY = "wan_audio_video"

FPS = 16
CHUNK_FRAMES = 77
MAX_CHUNKS = 3

RESOLUTION_PRESETS: dict[str, tuple[int, int]] = {
    "100% (704x1024, natywna)": (704, 1024),
    "90% (640x928)": (640, 928),
    "80% (560x816)": (560, 816),
    "75% (528x768)": (528, 768),
    "70% (496x720)": (496, 720),
    "62.5% (448x640)": (448, 640),
    "50% (352x512)": (352, 512),
}

NEGATIVE_PROMPT_DEFAULT = (
    "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，"
    "整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，"
    "画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，"
    "静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走"
    "，exaggerated facial expression, over-articulated mouth, wide open mouth, "
    "gaping mouth, bulging eyes, wide staring eyes, excessive blinking, "
    "rapid eye movement, grimacing, contorted face, puffed cheeks, "
    "theatrical expression, overacting"
)


def build_s2v_config(cfg: dict, overrides: dict, episode_state: dict | None = None) -> dict:
    wa_cfg = cfg.get(CONFIG_KEY) or {}
    if not wa_cfg:
        hard_stop("W6", "config", CONFIG_KEY,
                  f"brak sekcji {CONFIG_KEY} w pipeline_config.yaml.")

    saved_width = (episode_state or {}).get("video_width")
    saved_height = (episode_state or {}).get("video_height")

    s2v = {
        "comfy_url": wa_cfg.get("comfy_url", "http://127.0.0.1:8188"),
        "comfy_output_dir": wa_cfg.get(
            "comfy_output_dir", r"D:\StabilityMatrix\Data\Packages\ComfyUI\output"),
        "comfy_input_dir": wa_cfg.get(
            "comfy_input_dir", r"D:\StabilityMatrix\Data\Packages\ComfyUI\input"),
        "wait_timeout_s": wa_cfg.get("wait_timeout_s", None),
        "width": int(saved_width or wa_cfg.get("width", 704)),
        "height": int(saved_height or wa_cfg.get("height", 1024)),
        "use_lora": bool(wa_cfg.get("use_lora", False)),
        "easycache_threshold": float(wa_cfg.get("easycache_threshold", 0.15)),
        "easycache_start_percent": float(wa_cfg.get("easycache_start_percent", 0.2)),
        "easycache_end_percent": float(wa_cfg.get("easycache_end_percent", 0.6)),
        "sampler_name": wa_cfg.get("sampler_name", "uni_pc"),
        "scheduler": wa_cfg.get("scheduler", "simple"),
        "prompt_suffix": wa_cfg.get(
            "prompt_suffix",
            " Restrained, understated performance with subtle natural facial "
            "expression and relaxed features; calm and composed throughout."),
        "clip_device": wa_cfg.get("clip_device", "cpu"),
        "diffusion_model": wa_cfg.get(
            "diffusion_model",
            "split_files\\diffusion_models\\wan2.2_s2v_14B_fp8_scaled.safetensors"),
        "clip_model": wa_cfg.get("clip_model", "umt5_xxl_fp16.safetensors"),
        "vae_model": wa_cfg.get("vae_model", "wan_2.1_vae.safetensors"),
        "audio_encoder": wa_cfg.get(
            "audio_encoder", "wav2vec2_large_english_fp16.safetensors"),
        "lora_model": wa_cfg.get(
            "lora_model",
            "split_files\\loras\\wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors"),
        "negative_prompt": wa_cfg.get("negative_prompt", NEGATIVE_PROMPT_DEFAULT),
    }
    for key, value in overrides.items():
        if value is not None:
            s2v[key] = value

    if s2v["use_lora"]:
        s2v["steps"], s2v["cfg"] = 4, 1.0
    else:
        s2v["steps"] = int(wa_cfg.get("steps", 20))
        s2v["cfg"] = float(wa_cfg.get("cfg", 6.0))
    return s2v


def get_audio_duration_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as f:
        return f.getnframes() / float(f.getframerate())


def _stage_file_for_comfy(comfy_input_dir: Path, src: Path, tag: str) -> Path:
    comfy_input_dir.mkdir(parents=True, exist_ok=True)
    dest_name = f"wan_audio_{tag}{src.suffix}"
    dest = comfy_input_dir / dest_name
    dest.write_bytes(src.read_bytes())
    return dest


def _scene_epsilon(tag: str, chunk_idx: int) -> float:
    h = zlib.crc32(f"{tag}#{chunk_idx}".encode("utf-8"))
    return (h % 1000) * 1e-9


def build_s2v_prompt(image_filename: str, audio_filename: str,
                     audio_duration_s: float, prompt: str,
                     s2v: dict, tag: str = "") -> tuple[dict[str, Any], int]:
    required_frames = math.ceil(audio_duration_s * FPS)
    chunks_needed = max(1, math.ceil(required_frames / CHUNK_FRAMES))
    if chunks_needed > MAX_CHUNKS:
        hard_stop(
            "W6", "audio_duration_s", audio_duration_s,
            f"{tag}: scena trwa {audio_duration_s:.1f}s -> {chunks_needed} "
            f"chunkow, graf S2V wspiera max {MAX_CHUNKS} "
            f"(~{MAX_CHUNKS * CHUNK_FRAMES / FPS:.1f}s). Podziel scene w W1, "
            "albo podnies MAX_CHUNKS po zweryfikowaniu na dluzszym tescie."
        )
    required_frames = min(required_frames, MAX_CHUNKS * CHUNK_FRAMES)

    p: dict[str, Any] = {}
    p["38"] = {"class_type": "CLIPLoader", "inputs": {
        "clip_name": s2v["clip_model"], "type": "wan", "device": s2v["clip_device"]}}
    p["39"] = {"class_type": "VAELoader", "inputs": {"vae_name": s2v["vae_model"]}}
    p["52"] = {"class_type": "LoadImage", "inputs": {"image": image_filename}}
    p["57"] = {"class_type": "AudioEncoderLoader", "inputs": {
        "audio_encoder_name": s2v["audio_encoder"]}}
    p["58"] = {"class_type": "LoadAudio", "inputs": {"audio": audio_filename}}
    p["56"] = {"class_type": "AudioEncoderEncode", "inputs": {
        "audio_encoder": ["57", 0], "audio": ["58", 0]}}
    p["6"] = {"class_type": "CLIPTextEncode", "inputs": {
        "text": prompt + s2v.get("prompt_suffix", ""), "clip": ["38", 0]}}
    p["7"] = {"class_type": "CLIPTextEncode", "inputs": {
        "text": s2v["negative_prompt"], "clip": ["38", 0]}}

    def _model_ref_for_chunk(chunk_idx: int) -> list:
        unet_id = f"unet{chunk_idx}"
        p[unet_id] = {"class_type": "UNETLoader", "inputs": {
            "unet_name": s2v["diffusion_model"], "weight_dtype": "default"}}
        unet_ref = [unet_id, 0]

        if s2v["use_lora"]:
            lora_id = f"lora{chunk_idx}"
            p[lora_id] = {"class_type": "LoraLoaderModelOnly", "inputs": {
                "lora_name": s2v["lora_model"], "strength_model": 1, "model": unet_ref}}
            unet_ref = [lora_id, 0]

        sampling_id = f"sampling{chunk_idx}"
        p[sampling_id] = {"class_type": "ModelSamplingSD3", "inputs": {
            "shift": 8, "model": unet_ref}}
        model_ref = [sampling_id, 0]

        if s2v["easycache_threshold"] > 0:
            easycache_id = f"easycache{chunk_idx}"
            p[easycache_id] = {"class_type": "EasyCache", "inputs": {
                "model": model_ref,
                "reuse_threshold": s2v["easycache_threshold"] + _scene_epsilon(tag, chunk_idx),
                "start_percent": s2v["easycache_start_percent"],
                "end_percent": s2v["easycache_end_percent"],
                "verbose": True,
            }}
            return [easycache_id, 0]
        return model_ref

    p["103"] = {"class_type": "PrimitiveInt", "inputs": {"value": int(s2v["steps"])}}
    p["105"] = {"class_type": "PrimitiveFloat", "inputs": {"value": float(s2v["cfg"])}}
    p["104"] = {"class_type": "PrimitiveInt", "inputs": {"value": CHUNK_FRAMES}}

    p["93"] = {"class_type": "WanSoundImageToVideo", "inputs": {
        "width": s2v["width"], "height": s2v["height"], "length": ["104", 0],
        "batch_size": 1, "positive": ["6", 0], "negative": ["7", 0],
        "vae": ["39", 0], "audio_encoder_output": ["56", 0], "ref_image": ["52", 0]}}
    p["3"] = {"class_type": "KSampler", "inputs": {
        "seed": 20, "steps": ["103", 0], "cfg": ["105", 0],
        "sampler_name": s2v["sampler_name"], "scheduler": s2v["scheduler"], "denoise": 1,
        "model": _model_ref_for_chunk(0), "positive": ["93", 0], "negative": ["93", 1],
        "latent_image": ["93", 2]}}

    last_latent_ref = ["3", 0]
    for i in range(1, chunks_needed):
        ext_id, ksamp_id, concat_id = f"ext{i}", f"ks{i}", f"cat{i}"
        seed = 1 if i == 1 else 250 if i == 2 else 1000 + i
        p[ext_id] = {"class_type": "WanSoundImageToVideoExtend", "inputs": {
            "length": ["104", 0], "positive": ["6", 0], "negative": ["7", 0],
            "vae": ["39", 0], "video_latent": last_latent_ref,
            "audio_encoder_output": ["56", 0], "ref_image": ["52", 0]}}
        p[ksamp_id] = {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": ["103", 0], "cfg": ["105", 0],
            "sampler_name": s2v["sampler_name"], "scheduler": s2v["scheduler"], "denoise": 1,
            "model": _model_ref_for_chunk(i), "positive": [ext_id, 0], "negative": [ext_id, 1],
            "latent_image": [ext_id, 2]}}
        p[concat_id] = {"class_type": "LatentConcat", "inputs": {
            "dim": "t", "samples1": last_latent_ref, "samples2": [ksamp_id, 0]}}
        last_latent_ref = [concat_id, 0]

    p["94"] = {"class_type": "LatentCut", "inputs": {
        "dim": "t", "index": 0, "amount": 1, "samples": last_latent_ref}}
    p["95"] = {"class_type": "LatentConcat", "inputs": {
        "dim": "t", "samples1": ["94", 0], "samples2": last_latent_ref}}
    p["80"] = {"class_type": "VAEDecode", "inputs": {"samples": ["95", 0], "vae": ["39", 0]}}
    p["100"] = {"class_type": "PrimitiveInt", "inputs": {"value": chunks_needed}}
    p["96"] = {"class_type": "ImageFromBatch", "inputs": {
        "batch_index": ["100", 0], "length": required_frames, "image": ["80", 0]}}
    p["82"] = {"class_type": "CreateVideo", "inputs": {
        "fps": FPS, "bit_depth": 8, "images": ["96", 0], "audio": ["58", 0]}}
    p["113"] = {"class_type": "SaveVideo", "inputs": {
        "filename_prefix": f"rolki_wan_audio/{tag}", "format": "auto", "codec": "auto",
        "video": ["82", 0]}}
    return p, chunks_needed


def _queue_prompt(comfy_url: str, prompt: dict[str, Any]) -> str:
    resp = requests.post(f"{comfy_url}/prompt", json={"prompt": prompt}, timeout=30)
    if resp.status_code != 200:
        try:
            err = resp.json()
            lines = [f"ComfyUI /prompt zwrocilo blad {resp.status_code}:"]
            for node_id, info in err.get("node_errors", {}).items():
                for e in info.get("errors", []):
                    lines.append(f"  node {node_id} ({info.get('class_type')}): "
                                f"{e.get('message')} -> {e.get('details', '')}")
            raise RuntimeError("\n".join(lines))
        except (ValueError, KeyError):
            raise RuntimeError(f"ComfyUI /prompt zwrocilo blad {resp.status_code}: {resp.text}")
    return resp.json()["prompt_id"]


def _wait_for_result(comfy_url: str, prompt_id: str, tag: str,
                     timeout_s: float | None = None) -> dict[str, Any]:
    start = time.time()
    last_heartbeat = 0.0
    while timeout_s is None or time.time() - start < timeout_s:
        elapsed = time.time() - start
        if elapsed - last_heartbeat >= 120:
            last_heartbeat = elapsed
            print(f"{tag} ...generuje ({elapsed / 60:.1f} min)", flush=True)
        resp = requests.get(f"{comfy_url}/history/{prompt_id}", timeout=30)
        history = resp.json()
        if prompt_id in history:
            status = history[prompt_id].get("status", {})
            if status.get("completed"):
                return history[prompt_id]["outputs"]
            if status.get("status_str") == "error":
                raise RuntimeError(f"ComfyUI zglosilo blad: {status}")
        time.sleep(3)
    raise TimeoutError(f"Timeout po {timeout_s}s (wan_audio_video.wait_timeout_s w configu)")


def _move_comfy_output(comfy_output_dir: Path, outputs: dict, dst: Path) -> None:
    video_info = outputs["113"]["images"][0]
    src = comfy_output_dir / video_info.get("subfolder", "") / video_info["filename"]
    if not src.is_file():
        hard_stop("W6", "comfy_output", str(src),
                  "ComfyUI zglosilo sukces, ale pliku nie ma pod ta sciezka - "
                  "sprawdz wan_audio_video.comfy_output_dir w configu.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("W6", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (sa: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("W6", "production_status", "approved",
                  "zaden kandydat nie jest zatwierdzony - zatwierdz w karcie W1 "
                  "(albo podaj --candidate)")
    return approved


def run_w6(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
    max_clips: int | None = None,
    use_lora: bool | None = None,
    width: int | None = None,
    height: int | None = None,
    resume: bool = True,
) -> None:
    ep_dir = episode_dir(episode_id)
    cfg = load_config()
    s2v = build_s2v_config(cfg, {"use_lora": use_lora, "width": width, "height": height},
                          episode_state=read_episode(episode_id))

    tag = "[W6]"
    print(f"{tag} {s2v['width']}x{s2v['height']} | lora={s2v['use_lora']} "
          f"steps={s2v['steps']} cfg={s2v['cfg']} "
          f"sampler={s2v['sampler_name']}/{s2v['scheduler']} "
          f"easycache={s2v['easycache_threshold']} | comfy={s2v['comfy_url']}",
          flush=True)
    print(f"{tag} staging: {s2v['comfy_input_dir']} — kazdy plik kasowany "
          f"zaraz po uzyciu tej sceny, dysk nigdy nie akumuluje", flush=True)

    data = read_candidates(episode_id)
    targets = _select_candidates(data, candidate_id)

    made = 0
    skipped = 0
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            if only_scene and scene.get("id") != only_scene:
                continue

            clips = scene.get("clips") or []
            if len(clips) != 1:
                hard_stop("W6", "clips", f'{candidate["id"]}/{scene["id"]}: {len(clips)} clipow',
                          "Wan Audio wymaga DOKLADNIE jednego clipu na scene "
                          "(zapisywanego przez W5) - uruchom W5.")
            clip = clips[0]
            scene_tag = f'{candidate["id"]}_{scene["id"]}'
            out_path = ep_dir / clip_video_rel(candidate["id"], clip["id"])

            if resume and out_path.is_file() and out_path.stat().st_size > 0:
                print(f"{tag} {scene_tag}: juz istnieje, pomijam")
                skipped += 1
                continue

            keyframe = ep_dir / scene_keyframe_rel(candidate["id"], scene["id"])
            if not keyframe.is_file():
                hard_stop("W6", "keyframe", str(keyframe),
                          f"brak keyframe sceny {scene['id']} - uruchom W3")
            audio = ep_dir / scene_audio_rel(candidate["id"], scene["id"])
            if not audio.is_file():
                hard_stop("W6", "audio", str(audio),
                          f"brak audio sceny {scene['id']} - uruchom W4")

            prompt = str(clip.get("scene_prompt") or "").strip()
            if not prompt:
                hard_stop("W6", "scene_prompt", scene_tag,
                          "clip nie ma scene_prompt - uruchom W5")

            duration = get_audio_duration_seconds(audio)

            if backends.is_api("video"):
                from src.common import api_video
                silent = out_path.with_name(out_path.stem + ".bezdzwieku.mp4")
                api_video.s2v(keyframe, audio, prompt, duration, silent, random.randint(0, 2**31 - 1), "W6",
                              side=min(int(s2v["width"]), int(s2v["height"])))
                api_video._ffmpeg(["-i", str(silent), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                                   "-c:a", "aac", "-b:a", "192k", "-shortest", str(out_path)], "W6")
                silent.unlink(missing_ok=True)
                made += 1
                if max_clips is not None and made >= max_clips:
                    print(f"{tag} osiagnieto limit --max-clips={max_clips}, koncze.")
                    return
                continue

            staged_image = _stage_file_for_comfy(
                Path(s2v["comfy_input_dir"]), keyframe, scene_tag)
            staged_audio = _stage_file_for_comfy(
                Path(s2v["comfy_input_dir"]), audio, scene_tag)
            try:
                graph, chunks = build_s2v_prompt(
                    image_filename=staged_image.name, audio_filename=staged_audio.name,
                    audio_duration_s=duration, prompt=prompt, s2v=s2v, tag=scene_tag,
                )
                print(f"{tag} {scene_tag}: {duration:.1f}s -> {chunks} chunk(ow) "
                      f"<- keyframe {keyframe.name}", flush=True)

                prompt_id = _queue_prompt(s2v["comfy_url"], graph)
                outputs = _wait_for_result(s2v["comfy_url"], prompt_id, tag,
                                           timeout_s=s2v["wait_timeout_s"])
                _move_comfy_output(Path(s2v["comfy_output_dir"]), outputs, out_path)
            finally:
                staged_image.unlink(missing_ok=True)
                staged_audio.unlink(missing_ok=True)

            made += 1
            if max_clips is not None and made >= max_clips:
                print(f"{tag} osiagnieto limit --max-clips={max_clips}, koncze.")
                return

    skip_msg = f", pominieto {skipped} juz istniejacych" if resume else ""
    print(f"{tag} gotowe - wygenerowano {made} scen{skip_msg}.", flush=True)


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="W6 - Wan2.2-S2V (tryb Rolki Wan Audio)")
    parser.add_argument("episode_id", help="ID odcinka")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="tylko ta scena (wymaga --candidate)")
    parser.add_argument("--max-clips", type=int, default=None,
                        help="limit scen w tym biegu (bounded test)")
    parser.add_argument("--use-lora", dest="use_lora", action="store_true", default=None,
                        help="wlacz lightning LoRA (4 kroki/cfg 1) - DOMYSLNIE WYLACZONA")
    parser.add_argument("--no-lora", dest="use_lora", action="store_false",
                        help="jawnie wylacz LoRA (i tak domyslne)")
    parser.add_argument("--width", type=int, default=None,
                        help="nadpisuje wan_audio_video.width (patrz RESOLUTION_PRESETS)")
    parser.add_argument("--height", type=int, default=None,
                        help="nadpisuje wan_audio_video.height (patrz RESOLUTION_PRESETS)")
    parser.add_argument("--no-resume", action="store_true",
                        help="licz tez sceny, ktore maja juz mp4 (nadpisuje)")
    args = parser.parse_args()
    try:
        run_w6(
            args.episode_id, candidate_id=args.candidate, only_scene=args.only_scene,
            max_clips=args.max_clips, use_lora=args.use_lora,
            width=args.width, height=args.height, resume=not args.no_resume,
        )
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
