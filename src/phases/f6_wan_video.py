from __future__ import annotations

import argparse
import gc
import json
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

import torch

from src.common.errors import PipelineStopError, hard_stop
from src.common.cultures import read_podcast_culture, wan_negative_extra
from src.common.config import load_config
from src.common.project_paths import existing_podcast_paths, PodcastPaths
from src.common.venvs import venv_python

MAX_FRAMES_PER_SEGMENT = 81
MAX_LEN = 512

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_MAIN_PYTHON = venv_python(_REPO_ROOT / "venv")


def _run_f5_only_missing(podcast_id: str) -> None:
    print(f"[F6]   embedding brakuje — odpalam F5 --only-missing (subprocess, główny venv)...")
    result = subprocess.run(
        [str(_MAIN_PYTHON), "-m", "src.phases.f5_embed", podcast_id, "--only-missing"],
        capture_output=True, text=True,
    )
    if result.stdout:
        for line in result.stdout.splitlines():
            print(f"[F6]   [F5] {line}")
    if result.returncode != 0:
        hard_stop(
            phase="F6",
            field="f5_embed (subprocess --only-missing)",
            value=podcast_id,
            reason=f"F5 zakończyło się błędem (kod {result.returncode}): "
                   f"{result.stderr.strip()[-500:]}",
        )

_DIFFUSERS_BACKEND = {
    "cudnn": "_native_cudnn",
    "efficient": "_native_efficient",
    "flash": "_native_flash",
    "math": "_native_math",
    "sage": "sage",
    "sage_fp16_triton": "sage",
    "sage_fp16_cuda": "sage",
}


_SAGE_PATCHED = False


def _enable_sage_attention() -> bool:
    global _SAGE_PATCHED
    if _SAGE_PATCHED:
        return True
    try:
        import sageattention
        from diffusers.models import attention_dispatch as ad
        ad.sageattn = sageattention.sageattn
        ad._CAN_USE_SAGE_ATTN = True
        _SAGE_PATCHED = True
        print("[F6] SageAttention v1 (1.0.6) włączone w dispatcherze diffusers.",
              flush=True)
        return True
    except Exception as exc:
        print(f"[F6] SageAttention niedostępne ({exc}) — fallback na cudnn.",
              flush=True)
        return False


@contextmanager
def _attention_backend(backend_name: str):
    from diffusers.models.attention_dispatch import attention_backend
    be = _DIFFUSERS_BACKEND.get(backend_name, "_native_cudnn")
    if be == "sage" and not _enable_sage_attention():
        be = "_native_cudnn"
    with attention_backend(be):
        yield


def _lean_block_forward(self, hidden_states, encoder_hidden_states, temb, rotary_emb):
    dt = hidden_states.dtype
    if temb.ndim == 4:
        mods = (self.scale_shift_table.unsqueeze(0) + temb.float()).chunk(6, dim=2)
        (shift_msa, scale_msa, gate_msa,
         c_shift_msa, c_scale_msa, c_gate_msa) = [m.squeeze(2).to(dt) for m in mods]
    else:
        mods = (self.scale_shift_table + temb.float()).chunk(6, dim=1)
        (shift_msa, scale_msa, gate_msa,
         c_shift_msa, c_scale_msa, c_gate_msa) = [m.to(dt) for m in mods]

    norm_h = self.norm1(hidden_states) * (1 + scale_msa) + shift_msa
    hidden_states = hidden_states + self.attn1(norm_h, None, None, rotary_emb) * gate_msa

    norm_h = self.norm2(hidden_states)
    hidden_states = hidden_states + self.attn2(norm_h, encoder_hidden_states, None, None)

    norm_h = self.norm3(hidden_states) * (1 + c_scale_msa) + c_shift_msa
    hidden_states = hidden_states + self.ffn(norm_h) * c_gate_msa
    return hidden_states


def _apply_lean_blocks() -> None:
    from diffusers.models.transformers.transformer_wan import WanTransformerBlock
    WanTransformerBlock.forward = _lean_block_forward


class _VaeShim:

    def __init__(self, vae, home_device: str):
        object.__setattr__(self, "_vae", vae)
        object.__setattr__(self, "_home", torch.device(home_device))
        object.__setattr__(self, "_dev", next(vae.parameters()).device)

    def encode(self, x, return_dict: bool = True):
        from diffusers.models.autoencoders.vae import DiagonalGaussianDistribution
        from diffusers.models.modeling_outputs import AutoencoderKLOutput
        out = self._vae.encode(x.to(self._dev, self._vae.dtype), return_dict=True)
        params = out.latent_dist.parameters.to(self._home)
        dist = DiagonalGaussianDistribution(params)
        if return_dict:
            return AutoencoderKLOutput(latent_dist=dist)
        return (dist,)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_vae"), name)


def snap_frames(n: int) -> int:
    return max(5, round((n - 1) / 4) * 4 + 1)


def fragment_frames(duration_s: float, fps: int) -> int:
    n = snap_frames(int(round(duration_s * fps)))
    return min(n, MAX_FRAMES_PER_SEGMENT)


_PIPE = None


def api_video_on() -> bool:
    from src.common import backends
    return backends.is_api("video")


def build_pipeline(vg: dict, log: Callable[[str], None] = print):
    global _PIPE
    if api_video_on():
        return None
    if _PIPE is not None:
        return _PIPE

    from diffusers import FlowMatchEulerDiscreteScheduler, WanImageToVideoPipeline
    from src.common.gpu_utils import assert_two_gpus, vram_report
    from src.common.wan_loader import build_wan_expert, build_wan_vae
    from src.common.wan_device import GpuSlot, SwapProxy

    assert_two_gpus()
    if vg.get("lean_blocks", True):
        _apply_lean_blocks()

    slot_dev = vg["expert_slot_device"]
    vae_dev = vg["vae_device"]

    log(f"Ekspert LOW-NOISE -> RAM (konwersja na {slot_dev})")
    t_low = build_wan_expert(vg["low_noise_path"], "cpu", convert_device=slot_dev)
    log(f"Ekspert HIGH-NOISE -> GPU {slot_dev}")
    t_high = build_wan_expert(vg["high_noise_path"], slot_dev)
    vae = build_wan_vae(vg["vae_path"], vae_dev)
    vae.enable_tiling()

    cache_thr = float(vg.get("cache_threshold", 0.0))
    if cache_thr > 0.0:
        from diffusers import FirstBlockCacheConfig
        t_high.enable_cache(FirstBlockCacheConfig(threshold=cache_thr))
        t_low.enable_cache(FirstBlockCacheConfig(threshold=cache_thr))
        log(f"FirstBlockCache wlaczony (prog={cache_thr}) na obu ekspertach")

    scheduler = FlowMatchEulerDiscreteScheduler(shift=float(vg["flow_shift"]))
    pipe = WanImageToVideoPipeline(
        tokenizer=None, text_encoder=None, vae=vae, scheduler=scheduler,
        transformer=t_high, transformer_2=t_low,
        boundary_ratio=float(vg["boundary_ratio"]),
    )
    slot = GpuSlot(slot_dev)
    high_proxy = SwapProxy(t_high, slot)
    pipe.transformer = high_proxy
    pipe.transformer_2 = SwapProxy(t_low, slot)
    slot.owner = high_proxy
    pipe.vae = _VaeShim(vae, slot_dev)
    vram_report("pipeline gotowy")
    _PIPE = pipe
    return pipe


@torch.no_grad()
def _decode_latents(pipe, latents: torch.Tensor) -> list:
    vae = pipe.vae
    dev = next(vae.parameters()).device
    lat = latents.to(dev, vae.dtype)
    z = vae.config.z_dim
    mean = torch.tensor(vae.config.latents_mean, device=dev,
                        dtype=lat.dtype).view(1, z, 1, 1, 1)
    inv_std = 1.0 / torch.tensor(vae.config.latents_std, device=dev,
                                 dtype=lat.dtype).view(1, z, 1, 1, 1)
    lat = lat / inv_std + mean
    video = vae.decode(lat, return_dict=False)[0]
    frames = pipe.video_processor.postprocess_video(video, output_type="pil")[0]
    del lat, video
    torch.cuda.empty_cache()
    return frames


def encode_negative(vg: dict, log: Callable[[str], None] = print) -> torch.Tensor:
    if api_video_on():
        return None
    from src.common.wan_loader import build_umt5, extract_tokenizer

    text = vg["negative_prompt"]
    dev = vg["vae_device"]
    work_dir = Path(__file__).resolve().parents[2] / ".cache"
    log(f"Enkodowanie negatywu (\"{text}\") na {dev}...")

    tokenizer = extract_tokenizer(vg["umt5_path"], work_dir)
    model = build_umt5(vg["umt5_path"], dev)

    inputs = tokenizer(
        text, padding="max_length", truncation=True, max_length=MAX_LEN,
        return_tensors="pt", add_special_tokens=True, return_attention_mask=True,
    )
    ids = inputs.input_ids.to(dev)
    mask = inputs.attention_mask.to(dev)
    with torch.no_grad():
        hidden = model(ids, mask).last_hidden_state
    seq_len = int(mask.sum())
    hidden = hidden[:, :seq_len]
    pad = torch.zeros(1, MAX_LEN - seq_len, hidden.shape[-1],
                      dtype=hidden.dtype, device=dev)
    neg = torch.cat([hidden, pad], dim=1).cpu()

    del model, tokenizer, ids, mask, hidden, pad
    gc.collect()
    for i in range(torch.cuda.device_count()):
        with torch.cuda.device(i):
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    return neg


def last_frame(mp4_path: str | Path):
    import imageio.v3 as iio
    from PIL import Image
    frames = iio.imread(str(mp4_path), plugin="pyav")
    return Image.fromarray(frames[-1])


@torch.no_grad()
def _write_video(frames, out_path: Path, fps: int) -> None:
    import numpy as np
    import imageio.v2 as imageio

    arrays = [np.asarray(f) for f in frames]
    writer = imageio.get_writer(
        str(out_path), fps=int(fps), codec="libx264",
        format="ffmpeg", macro_block_size=1, pixelformat="yuv420p",
    )
    try:
        for arr in arrays:
            writer.append_data(arr)
    finally:
        writer.close()

    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError(
            f"ZAPIS WIDEO NIEUDANY: po zapisie pliku nie ma albo jest pusty: "
            f"{out_path}. Najczestsza przyczyna to brak dzialajacego ffmpeg — "
            f"zainstaluj: pip install imageio-ffmpeg"
        )


def generate_fragment(
    pipe, init_image, embeds_path: Path, num_frames: int,
    neg: torch.Tensor | None, vg: dict, seed: int, out_path: Path,
    log: Callable[[str], None] = print, prompt: str | None = None, static: bool = False,
) -> Path:
    if api_video_on():
        import tempfile

        from src.common import api_video
        text = str(prompt or "").strip()
        if not text:
            hard_stop(phase="F6", field="motion_prompt", value=str(out_path.name), reason="brak opisu ruchu dla wideo przez API")
        if static:
            from src.phases.f5_embed import STATIC_DEFAULT_SUFFIX
            text = f"{text.rstrip('.')}. {STATIC_DEFAULT_SUFFIX}"
        with tempfile.TemporaryDirectory(prefix="spark-studio-klatka-") as tmp:
            frame = Path(tmp) / "start.png"
            init_image.save(frame)
            api_video.i2v(frame, text, (int(num_frames) - 1) / int(vg["fps"]), out_path, seed, "F6", log=log,
                          side=min(int(vg["width"]), int(vg["height"])))
        return out_path
    from diffusers.utils import export_to_video

    slot_dev = vg["expert_slot_device"]
    embeds = torch.load(embeds_path).to(slot_dev, torch.bfloat16)
    neg_dev = neg.to(slot_dev, torch.bfloat16) if neg is not None else None
    gen = torch.Generator(slot_dev).manual_seed(seed)

    torch.cuda.empty_cache()
    if float(vg.get("cache_threshold", 0.0)) > 0.0:
        for _tf in (pipe.transformer, pipe.transformer_2):
            if getattr(_tf, "is_cache_enabled", False):
                _tf._reset_stateful_cache()
    with torch.cuda.device(slot_dev), _attention_backend(vg.get("attention_backend", "cudnn")):
        result = pipe(
            image=init_image,
            prompt_embeds=embeds,
            negative_prompt_embeds=neg_dev,
            width=int(vg["width"]),
            height=int(vg["height"]),
            num_frames=num_frames,
            num_inference_steps=int(vg["steps"]),
            guidance_scale=float(vg["guidance"]),
            generator=gen,
            output_type="latent",
        )
    frames = _decode_latents(pipe, result.frames)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _write_video(frames, out_path, int(vg["fps"]))
    log(f"  zapisano {out_path.name} ({len(frames)} klatek)")
    return out_path


def defensive_alternation_check(turns: list[dict]) -> None:
    for i in range(1, len(turns)):
        if turns[i - 1]["speaker"] == turns[i]["speaker"]:
            hard_stop(
                phase="F6",
                field=f"turns[{i}].speaker",
                value=turns[i]["speaker"],
                reason=(
                    "ANOMALIA: naruszenie alternacji wykryte w F6, mimo że "
                    "F1d powinno to złapać jako pierwsze. Sprawdź F1d."
                ),
            )


def _keyframe_for(paths: PodcastPaths, speaker: str) -> Path:
    return paths.char_a_png if speaker == "A" else paths.char_b_png


def _run_f5n_only_missing(podcast_id: str) -> None:
    print(f"[F6n]   embedding brakuje — odpalam F5 --only-missing --mode narration (subprocess)...")
    result = subprocess.run(
        [str(_MAIN_PYTHON), "-m", "src.phases.f5_embed", podcast_id,
         "--only-missing", "--mode", "narration"],
        capture_output=True, text=True,
    )
    if result.stdout:
        for line in result.stdout.splitlines():
            print(f"[F6n]   [F5n] {line}")
    if result.returncode != 0:
        hard_stop(
            phase="F6n",
            field="f5_embed (subprocess --only-missing --mode narration)",
            value=podcast_id,
            reason=f"F5n zakończyło się błędem (kod {result.returncode}): "
                   f"{result.stderr.strip()[-500:]}",
        )


def run_f6n(
    podcast_id: str,
    only_scene: int | None = None,
    max_clips: int | None = None,
    max_scenes: int | None = None,
    attention_backend: str | None = None,
    steps: int | None = None,
    guidance: float | None = None,
    device: str | None = None,
    cache_threshold: float | None = None,
    resume: bool = False,
) -> None:
    from PIL import Image

    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    vg = dict(cfg["video_gen"])

    if attention_backend is not None:
        vg["attention_backend"] = attention_backend
    if steps is not None:
        vg["steps"] = steps
    if guidance is not None:
        vg["guidance"] = guidance
    if cache_threshold is not None:
        vg["cache_threshold"] = cache_threshold
    if device is not None:
        vg["expert_slot_device"] = device
        vg["vae_device"] = device

    tag = f"[F6n {device}]" if device else "[F6n]"
    print(f"{tag} attention={vg.get('attention_backend')} steps={vg.get('steps')} "
          f"guidance={vg.get('guidance')} cache={vg.get('cache_threshold', 0.0)}",
          flush=True)

    if not paths.scenes_json.exists():
        hard_stop(phase="F6n", field="scenario/scenes.json",
                  value=str(paths.scenes_json),
                  reason="plik nie istnieje — czy F4-motion zakończyło się poprawnie?")

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)
    scenes = data.get("scenes", [])
    if not scenes:
        hard_stop(phase="F6n", field="scenes_json.scenes", value="[]",
                  reason="brak scen w scenes.json")

    _neg_extra = wan_negative_extra(read_podcast_culture(paths))
    if _neg_extra:
        vg["negative_prompt"] = f"{vg['negative_prompt'].rstrip().rstrip(',')}, {_neg_extra}"
        print(f"{tag} negatyw: dopisek kulturowy aktywny ({len(_neg_extra)} znaków)", flush=True)

    cfg_scale = float(vg["guidance"])
    neg = encode_negative(vg) if cfg_scale > 1.0 else None
    if cfg_scale <= 1.0:
        print(f"{tag} UWAGA: CFG={cfg_scale} <= 1.0 => negatyw nieaktywny.")

    pipe = None

    clips_made = 0
    clips_skipped = 0
    for scene in scenes:
        idx = scene["scene_index"]
        if only_scene is not None and idx != only_scene:
            continue
        if max_scenes is not None and idx > max_scenes:
            print(f"{tag} osiągnięto limit --max-scenes={max_scenes}, kończę.")
            break

        subscenes = scene.get("subscenes", [])
        if not subscenes:
            print(f"{tag} scena {idx}: brak pod-fragmentów — pomijam")
            continue
        duration_s = float(scene["duration_s"])
        n = len(subscenes)
        frag_dur = duration_s / n
        n_frames = fragment_frames(frag_dur, int(vg["fps"]))
        print(f"{tag} scena {idx}: {n} pod-fragmentów x {frag_dur:.2f}s "
              f"({n_frames} klatek/fragment), KAŻDY niezależny (bez chainingu)")

        for subscene in subscenes:
            k = subscene["subscene_index"]
            out_path = paths.scene_clip_mp4(idx, k)

            if resume and out_path.exists():
                print(f"{tag}   pod-fragment {k}: już istnieje, pomijam ({out_path.name})")
                clips_skipped += 1
                continue

            embeds_path = paths.scene_embed_pt(idx, k)
            if not api_video_on() and not embeds_path.exists():
                if resume:
                    _run_f5n_only_missing(podcast_id)
                    if not embeds_path.exists():
                        hard_stop(
                            phase="F6n", field=f"embeds/scene_{idx:04d}_{k}.pt",
                            value=str(embeds_path),
                            reason="F5n --only-missing zakończyło się bez błędu, "
                                   "ale embedding wciąż nie istnieje — sprawdź, "
                                   "czy ten pod-fragment ma motion_prompt w scenes.json",
                        )
                else:
                    hard_stop(phase="F6n", field=f"embeds/scene_{idx:04d}_{k}.pt",
                              value=str(embeds_path),
                              reason="brak embeddingu — czy F5n zakończyło się poprawnie?")

            kf = paths.scene_subscene_png(idx, k)
            if not kf.exists():
                hard_stop(phase="F6n", field=f"raw/{kf.name}",
                          value=str(kf),
                          reason="brak keyframe'a — czy F2n-keyframes zakończyło się poprawnie?")
            init_image = Image.open(kf).convert("RGB")

            if pipe is None:
                pipe = build_pipeline(vg)

            seed = int(vg.get("seed", 42)) + idx * 100 + k
            generate_fragment(
                pipe, init_image, embeds_path, n_frames, neg, vg, seed, out_path,
                prompt=subscene.get("motion_prompt"), static=True,
            )
            clips_made += 1
            if max_clips is not None and clips_made >= max_clips:
                print(f"{tag} osiągnięto limit --max-clips={max_clips}, kończę.")
                return

    skip_msg = f", pominięto {clips_skipped} już istniejących" if resume else ""
    print(f"{tag} gotowe — wygenerowano {clips_made} klipów do {paths.clips_dir}{skip_msg}")


def run_f6(
    podcast_id: str,
    only_turn: int | None = None,
    max_clips: int | None = None,
    max_turns: int | None = None,
    attention_backend: str | None = None,
    steps: int | None = None,
    guidance: float | None = None,
    device: str | None = None,
    shard_index: int | None = None,
    shard_count: int | None = None,
    cache_threshold: float | None = None,
    resume: bool = False,
) -> None:
    from PIL import Image

    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    vg = dict(cfg["video_gen"])

    if attention_backend is not None:
        vg["attention_backend"] = attention_backend
    if steps is not None:
        vg["steps"] = steps
    if guidance is not None:
        vg["guidance"] = guidance
    if cache_threshold is not None:
        vg["cache_threshold"] = cache_threshold
    if device is not None:
        vg["expert_slot_device"] = device
        vg["vae_device"] = device

    if shard_count is not None:
        if shard_index is None or not (0 <= shard_index < shard_count):
            hard_stop(phase="F6", field="--shard-index",
                      value=str(shard_index),
                      reason=f"wymagane 0 <= shard-index < shard-count={shard_count}")

    tag = f"[F6 {device}]" if device else "[F6]"
    print(f"{tag} attention={vg.get('attention_backend')} steps={vg.get('steps')} "
          f"guidance={vg.get('guidance')} cache={vg.get('cache_threshold', 0.0)}"
          + (f" shard={shard_index}/{shard_count}" if shard_count else ""),
          flush=True)

    if not paths.scenario_json.exists():
        hard_stop(phase="F6", field="scenario/scenario.json",
                  value=str(paths.scenario_json),
                  reason="plik nie istnieje — czy F4 zakończyło się poprawnie?")

    with paths.scenario_json.open("r", encoding="utf-8") as f:
        scenario = json.load(f)
    turns = scenario.get("turns", [])
    if not turns:
        hard_stop(phase="F6", field="scenario.turns", value="[]",
                  reason="brak tur w scenariuszu")

    defensive_alternation_check(turns)

    _neg_extra = wan_negative_extra(read_podcast_culture(paths))
    if _neg_extra:
        vg["negative_prompt"] = f"{vg['negative_prompt'].rstrip().rstrip(',')}, {_neg_extra}"
        print(f"{tag} negatyw: dopisek kulturowy aktywny ({len(_neg_extra)} znaków)", flush=True)

    cfg_scale = float(vg["guidance"])
    neg = encode_negative(vg) if cfg_scale > 1.0 else None
    if cfg_scale <= 1.0:
        print(f"[F6] UWAGA: CFG={cfg_scale} <= 1.0 => negatyw nieaktywny.")

    pipe = None

    clips_made = 0
    clips_skipped = 0
    for idx, turn in enumerate(turns, start=1):
        if only_turn is not None and idx != only_turn:
            continue
        if max_turns is not None and idx > max_turns:
            print(f"{tag} osiągnięto limit --max-turns={max_turns}, kończę.")
            break
        if shard_count is not None and (idx - 1) % shard_count != shard_index:
            continue
        speaker = turn["speaker"]
        prompts = turn.get("motion_prompts", [])
        duration_s = float(turn["duration_s"])
        n = len(prompts)
        if n == 0:
            print(f"{tag} tura {idx}{speaker}: brak motion_prompts — pomijam")
            continue
        frag_dur = duration_s / n
        n_frames = fragment_frames(frag_dur, int(vg["fps"]))
        chunk_id = f"{idx}{speaker}"
        print(f"{tag} tura {idx}{speaker}: {n} fragmentów x {frag_dur:.2f}s "
              f"({n_frames} klatek/fragment)")

        prev_clip: Path | None = None
        for k in range(n):
            out_path = paths.clip_mp4(idx, speaker, k)

            if resume and out_path.exists():
                print(f"{tag}   fragment {k}: już istnieje, pomijam ({out_path.name})")
                prev_clip = out_path
                clips_skipped += 1
                continue

            embeds_path = paths.embed_pt(chunk_id, k)
            if not api_video_on() and not embeds_path.exists():
                if resume:
                    _run_f5_only_missing(podcast_id)
                    if not embeds_path.exists():
                        hard_stop(
                            phase="F6", field=f"embeds/{chunk_id}_{k}.pt",
                            value=str(embeds_path),
                            reason="F5 --only-missing zakończyło się bez błędu, "
                                   "ale embedding wciąż nie istnieje — sprawdź, "
                                   "czy ten fragment ma motion_prompt w scenario.json",
                        )
                else:
                    hard_stop(phase="F6", field=f"embeds/{chunk_id}_{k}.pt",
                              value=str(embeds_path),
                              reason="brak embeddingu — czy F5 zakończyło się poprawnie?")

            if k == 0:
                kf = _keyframe_for(paths, speaker)
                if not kf.exists():
                    hard_stop(phase="F6", field=f"keyframes/{kf.name}",
                              value=str(kf),
                              reason="brak keyframe'a — czy F2 zakończyło się poprawnie?")
                init_image = Image.open(kf).convert("RGB")
            else:
                init_image = last_frame(prev_clip)

            if pipe is None:
                pipe = build_pipeline(vg)

            seed = int(vg.get("seed", 42)) + idx * 100 + k
            prev_clip = generate_fragment(
                pipe, init_image, embeds_path, n_frames, neg, vg, seed, out_path,
                prompt=prompts[k].get("prompt"),
            )
            clips_made += 1
            if max_clips is not None and clips_made >= max_clips:
                print(f"{tag} osiągnięto limit --max-clips={max_clips}, kończę.")
                return

    skip_msg = f", pominięto {clips_skipped} już istniejących" if resume else ""
    print(f"{tag} gotowe — wygenerowano {clips_made} klipów do {paths.clips_dir}{skip_msg}")


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    else:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, AttributeError):
            pass

    parser = argparse.ArgumentParser(description="F6 — WAN 2.2 i2v")
    parser.add_argument("podcast_id")
    parser.add_argument(
        "--mode",
        choices=["dialog", "narration"],
        default="dialog",
        help="dialog (domyślnie, scenario.json A/B) albo narration "
             "(tryb Rolki, scenes.json).",
    )
    parser.add_argument("--only-turn", type=int, default=None,
                        help="generuj tylko wskazaną turę (1-based, tryb dialog) — do testów")
    parser.add_argument("--only-scene", type=int, default=None,
                        help="generuj tylko wskazaną scenę (1-based, tryb narration) — do testów")
    parser.add_argument("--max-clips", type=int, default=None,
                        help="zatrzymaj po N klipach — do testów")
    parser.add_argument("--max-turns", type=int, default=None,
                        help="generuj tylko pierwsze N pełnych tur (tryb dialog) — do testów")
    parser.add_argument("--max-scenes", type=int, default=None,
                        help="generuj tylko sceny do tego scene_index (tryb narration) — do testów")
    parser.add_argument("--attention-backend", default=None,
                        help="override backendu attention (np. sage, sage_fp16_triton, cudnn)")
    parser.add_argument("--steps", type=int, default=None,
                        help="override liczby kroków denoisingu — do testów A/B")
    parser.add_argument("--guidance", type=float, default=None,
                        help="override CFG (1.0 = bez CFG, 1 przebieg/krok)")
    parser.add_argument("--device", default=None,
                        help="tryb jednokartowy: expert+VAE+negatyw na tej karcie "
                             "(np. cuda:0 lub cuda:1) — do dwuprocesu")
    parser.add_argument("--shard-index", type=int, default=None,
                        help="indeks sharda (0-based) — ten proces bierze tury "
                             "gdzie (turn-1) %% shard-count == shard-index")
    parser.add_argument("--shard-count", type=int, default=None,
                        help="liczba shardów (procesów) dzielących tury")
    parser.add_argument("--cache-threshold", type=float, default=None,
                        help="override FirstBlockCache (0=off, ~0.05 near-lossless) — A/B")
    parser.add_argument("--resume", action="store_true",
                        help="pomiń klipy, które już istnieją na dysku (kontynuacja "
                             "przerwanego przebiegu) — zachowuje łańcuch prev_clip "
                             "nawet przy 'dziurach' w środku tury")
    args = parser.parse_args()

    try:
        if args.mode == "narration":
            run_f6n(args.podcast_id, only_scene=args.only_scene,
                    max_clips=args.max_clips, max_scenes=args.max_scenes,
                    attention_backend=args.attention_backend, steps=args.steps,
                    guidance=args.guidance, device=args.device,
                    cache_threshold=args.cache_threshold, resume=args.resume)
        else:
            run_f6(args.podcast_id, only_turn=args.only_turn,
                   max_clips=args.max_clips, max_turns=args.max_turns,
                   attention_backend=args.attention_backend, steps=args.steps,
                   guidance=args.guidance, device=args.device,
                   shard_index=args.shard_index, shard_count=args.shard_count,
                   cache_threshold=args.cache_threshold, resume=args.resume)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()