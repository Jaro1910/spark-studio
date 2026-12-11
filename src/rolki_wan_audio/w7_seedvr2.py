from __future__ import annotations

from pathlib import Path
from typing import Any

from src.common.errors import hard_stop

from src.rolki_wan_audio.w6_s2v import (
    _move_comfy_output,
    _queue_prompt,
    _stage_file_for_comfy,
    _wait_for_result,
)

CONFIG_KEY = "wan_audio_seedvr2"

DEFAULTS = {
    "comfy_url": "http://127.0.0.1:8188",
    "comfy_input_dir": r"D:\StabilityMatrix\Data\Packages\ComfyUI\input",
    "comfy_output_dir": r"E:\wygenerowane_testy",
    "unet_name": "seedvr2_7b_sharp_int8_convrot.safetensors",
    "vae_name": "vae\\seedvr2_ema_vae_fp16.safetensors",
    "scale_multiplier": 2.0,
    "steps": 1,
    "cfg": 1.0,
    "sampler_name": "euler",
    "scheduler": "simple",
    "denoise": 1.0,
    "seed": 959948902156062,
    "color_correction_method": "none",
    "tile_size": 512,
    "tile_overlap": 64,
    "temporal_size": 64,
    "temporal_overlap": 8,
    "split_latent": True,
    "split_temporal_overlap": 0,
    "wait_timeout_s": None,
}


def build_seedvr2_config(cfg: dict) -> dict:
    section = cfg.get(CONFIG_KEY) or {}
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in section.items() if v is not None})
    return merged


def build_seedvr2_prompt(video_filename: str, out_prefix: str, s: dict) -> dict[str, Any]:
    p: dict[str, Any] = {}

    p["load"] = {"class_type": "LoadVideo", "inputs": {"file": video_filename}}
    p["components"] = {"class_type": "GetVideoComponents", "inputs": {
        "video": ["load", 0]}}

    p["resize"] = {"class_type": "ResizeImageMaskNode", "inputs": {
        "input": ["components", 0],
        "resize_type": "scale by multiplier",
        "multiplier": float(s["scale_multiplier"]),
        "resize_type.multiplier": float(s["scale_multiplier"]),
        "scale_method": "lanczos",
    }}

    p["pre"] = {"class_type": "SeedVR2Preprocess", "inputs": {
        "resized_images": ["resize", 0]}}

    p["unet"] = {"class_type": "UNETLoader", "inputs": {
        "unet_name": s["unet_name"], "weight_dtype": "default"}}
    p["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": s["vae_name"]}}

    p["encode"] = {"class_type": "VAEEncodeTiled", "inputs": {
        "pixels": ["pre", 0], "vae": ["vae", 0],
        "tile_size": int(s["tile_size"]),
        "overlap": int(s["tile_overlap"]),
        "temporal_size": int(s["temporal_size"]),
        "temporal_overlap": int(s["temporal_overlap"]),
    }}

    if s["split_latent"]:
        p["chunk"] = {"class_type": "SeedVR2TemporalChunk", "inputs": {
            "latent": ["encode", 0],
            "temporal_overlap": int(s["split_temporal_overlap"]),
            "chunking_mode": "auto",
        }}
        latent_ref = ["chunk", 0]
    else:
        latent_ref = ["encode", 0]

    p["cond"] = {"class_type": "SeedVR2Conditioning", "inputs": {
        "model": ["unet", 0], "vae_conditioning": latent_ref}}

    p["sampler"] = {"class_type": "KSampler", "inputs": {
        "model": ["unet", 0],
        "positive": ["cond", 0],
        "negative": ["cond", 1],
        "latent_image": latent_ref,
        "seed": int(s["seed"]),
        "steps": int(s["steps"]),
        "cfg": float(s["cfg"]),
        "sampler_name": s["sampler_name"],
        "scheduler": s["scheduler"],
        "denoise": float(s["denoise"]),
    }}

    if s["split_latent"]:
        p["merge"] = {"class_type": "SeedVR2TemporalMerge", "inputs": {
            "latents": ["sampler", 0], "temporal_overlap": ["chunk", 1]}}
        decoded_ref = ["merge", 0]
    else:
        decoded_ref = ["sampler", 0]

    p["decode"] = {"class_type": "VAEDecodeTiled", "inputs": {
        "samples": decoded_ref, "vae": ["vae", 0],
        "tile_size": int(s["tile_size"]),
        "overlap": int(s["tile_overlap"]),
        "temporal_size": int(s["temporal_size"]),
        "temporal_overlap": int(s["temporal_overlap"]),
    }}

    p["post"] = {"class_type": "SeedVR2PostProcessing", "inputs": {
        "images": ["decode", 0],
        "original_resized_images": ["resize", 0],
        "color_correction_method": s["color_correction_method"],
    }}

    p["create"] = {"class_type": "CreateVideo", "inputs": {
        "images": ["post", 0],
        "audio": ["components", 1],
        "fps": ["components", 2],
        "bit_depth": ["components", 3],
    }}
    p["save"] = {"class_type": "SaveVideo", "inputs": {
        "filename_prefix": out_prefix, "format": "auto", "codec": "auto",
        "video": ["create", 0]}}
    return p


def seedvr2_upscale(src: Path, dst: Path, cfg: dict, tag: str = "", log=print) -> None:
    s = build_seedvr2_config(cfg)
    if not src.is_file():
        hard_stop("W7", "seedvr2_src", str(src), "brak pliku wejsciowego do SeedVR2")

    safe_tag = (tag or src.stem).replace("\\", "_").replace("/", "_")
    staged = _stage_file_for_comfy(Path(s["comfy_input_dir"]), src, f"seedvr2_{safe_tag}")
    try:
        graph = build_seedvr2_prompt(
            video_filename=staged.name,
            out_prefix=f"wan_audio_seedvr2/{safe_tag}",
            s=s,
        )
        log(f"    SeedVR2: {src.name} -> x{s['scale_multiplier']} "
            f"({s['unet_name']}, {s['steps']} krok/cfg {s['cfg']})", flush=True)
        prompt_id = _queue_prompt(s["comfy_url"], graph)
        outputs = _wait_for_result(s["comfy_url"], prompt_id, "[W7-seedvr2]",
                                   timeout_s=s["wait_timeout_s"])
        _move_comfy_output_seedvr2(Path(s["comfy_output_dir"]), outputs, dst)
    finally:
        staged.unlink(missing_ok=True)


def _move_comfy_output_seedvr2(comfy_output_dir: Path, outputs: dict, dst: Path) -> None:
    info = outputs.get("save", {}).get("images", [{}])[0]
    if not info.get("filename"):
        hard_stop("W7", "seedvr2_output", str(outputs),
                  "ComfyUI nie zwrocilo nazwy pliku z node'a SaveVideo")
    src = comfy_output_dir / info.get("subfolder", "") / info["filename"]
    if not src.is_file():
        hard_stop("W7", "seedvr2_output", str(src),
                  "ComfyUI zglosilo sukces, ale pliku nie ma - sprawdz "
                  "wan_audio_seedvr2.comfy_output_dir w configu.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.move(str(src), str(dst))
