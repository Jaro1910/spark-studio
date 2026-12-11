from __future__ import annotations

import argparse
import inspect
import json
import sys
from pathlib import Path
from typing import Any

from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.project_paths import existing_podcast_paths

PORTRAIT_SUFFIX = ", portrait, facing camera, neutral expression, head and shoulders"


def round16(value: float) -> int:
    return max(16, int(round(value / 16)) * 16)


def _build_portrait_prompt(description: str, setting: str) -> str:
    return f"{description}{PORTRAIT_SUFFIX}, {setting}"


def _build_studio_prompt(description_a: str, description_b: str, setting: str) -> str:
    return (
        f"two people in a scene together, {description_a}, and {description_b}, "
        f"sitting across from each other, {setting}"
    )


def _filter_kwargs(fn, kwargs: dict, label: str) -> dict:
    accepted = set(inspect.signature(fn).parameters)
    dropped = [k for k in kwargs if k not in accepted]
    if dropped:
        print(f"  [info] {label}: wersja bindingów nie zna {dropped}, pomijam")
    return {k: v for k, v in kwargs.items() if k in accepted}


class QwenEngine:

    def __init__(self, client, img_cfg: dict):
        self.client = client
        self.img_cfg = img_cfg
        self.q_cfg = img_cfg.get("qwen21") or {}

    def size(self, scale: float) -> tuple[int, int]:
        w = self.img_cfg["width"] * scale
        h = self.img_cfg["height"] * scale
        lo, hi = QWEN_MIN_SIDE, QWEN_MAX_SIDE
        k = 1.0
        if min(w, h) < lo:
            k = lo / min(w, h)
        if max(w, h) * k > hi:
            k = hi / max(w, h)
        snap = lambda v: max(lo, min(hi, int(round(v * k / 32)) * 32))
        return snap(w), snap(h)

    def generate(self, prompt: str, negative_prompt: str, scale: float):
        from PIL import Image as PILImage
        width, height = self.size(scale)
        res = self.client.generate(
            prompt, width=width, height=height,
            steps=self.q_cfg.get("steps"),
            seed=self.img_cfg.get("seed"),
            negative_prompt=negative_prompt,
            true_cfg_scale=self.q_cfg.get("true_cfg_scale"),
        )
        print(f"  [qwen21] {res.get('width')}x{res.get('height')}, {res.get('steps')} kroków, "
              f"{res.get('seconds', 0):.0f} s", flush=True)
        with PILImage.open(res["path"]) as im:
            return im.convert("RGB")


QWEN_MIN_SIDE, QWEN_MAX_SIDE = 512, 1792


def image_engine_name(cfg: dict) -> str:
    return str(cfg["image_gen"].get("engine") or "sdcpp")


def _qwen_client(cfg: dict):
    import importlib
    qc = cfg.get("reklamy_cast") or {}
    d = str(qc.get("qwen_client_dir") or "")
    module = str(qc.get("qwen_client_module") or "qwen_client")
    if not d or not (Path(d) / f"{module}.py").is_file():
        hard_stop(
            phase="F2",
            field="reklamy_cast.qwen_client_dir",
            value=d,
            reason=f"nie ma tu {module}.py (usługa Qwen-Image 2.1)",
        )
    if d not in sys.path:
        sys.path.insert(0, d)
    return importlib.import_module(module)


def load_image_engine(cfg: dict):
    from src.common import backends
    if backends.is_api("image"):
        from src.common import api_image
        print("Silnik obrazów: przez API (fal.ai)")
        return QwenEngine(api_image, cfg["image_gen"])
    name = image_engine_name(cfg)
    if name == "qwen21":
        from src.reels.r5_motion import zwolnij_ollame
        zwolnij_ollame((cfg.get("llm") or {}).get("base_url", "http://localhost:11434"), tag="[F2]")
        print("Silnik obrazów: Qwen-Image 2.1 (usługa, port 8010) — pierwszy obraz czeka na załadowanie modelu")
        return QwenEngine(_qwen_client(cfg), cfg["image_gen"])
    if name == "sdcpp":
        print(f"Silnik obrazów: stable-diffusion.cpp — {cfg['image_gen']['diffusion_model_path']}")
        return load_stable_diffusion(cfg)
    hard_stop(
        phase="F2",
        field="config.image_gen.engine",
        value=name,
        reason='dozwolone: "qwen21" albo "sdcpp"',
    )


def release_image_engine(engine, cfg: dict) -> None:
    if not isinstance(engine, QwenEngine):
        return
    from src.reklamy.services import port_open, stop_port
    port = int((cfg.get("ads_frames") or {}).get("qwen_port", 8010))
    if port_open(port):
        stop_port(port, "[F2] Qwen:")


def load_stable_diffusion(cfg: dict):
    from stable_diffusion_cpp import StableDiffusion

    img_cfg = cfg["image_gen"]
    init_kwargs = _filter_kwargs(StableDiffusion.__init__, dict(
        diffusion_model_path=img_cfg["diffusion_model_path"],
        llm_path=img_cfg["llm_path"],
        vae_path=img_cfg["vae_path"],
        offload_params_to_cpu=img_cfg["offload_params_to_cpu"],
        diffusion_flash_attn=img_cfg["diffusion_flash_attn"],
        flow_shift=img_cfg["flow_shift"],
    ), "init")
    return StableDiffusion(**init_kwargs)


def generate_keyframe_image(sd, prompt: str, negative_prompt: str, cfg: dict):
    img_cfg = cfg["image_gen"]

    if isinstance(sd, QwenEngine):
        try:
            return sd.generate(prompt, negative_prompt, img_cfg["hires_scale"])
        except Exception as exc:
            print(f"  [warn] Qwen 2.1: {exc}")
            print("  [warn] próba ratunkowa w rozdzielczości bazowej...")
            try:
                return sd.generate(prompt, negative_prompt, 1.0)
            except Exception as exc2:
                print(f"  [warn] Qwen 2.1: {exc2}")
                return None

    def try_generate(scale: float):
        gen_kwargs = _filter_kwargs(sd.generate_image, dict(
            prompt=prompt,
            negative_prompt=negative_prompt,
            width=round16(img_cfg["width"] * scale),
            height=round16(img_cfg["height"] * scale),
            cfg_scale=img_cfg["cfg_scale"],
            sample_method=img_cfg["sample_method"],
            sample_steps=img_cfg["steps"],
            seed=img_cfg["seed"],
        ), "generate_image")
        try:
            imgs = sd.generate_image(**gen_kwargs)
        except ValueError as exc:
            print(f"  [warn] generacja {gen_kwargs['width']}x{gen_kwargs['height']} "
                  f"nie powiodła się ({exc})")
            return None
        return imgs[0] if isinstance(imgs, list) else imgs

    img = try_generate(img_cfg["hires_scale"])
    if img is None:
        print("  [warn] próba ratunkowa w rozdzielczości bazowej...")
        img = try_generate(1.0)
    return img


def save_keyframe(img, output_path: Path, target_width: int, target_height: int) -> None:
    if img.size != (target_width, target_height):
        from PIL import Image as PILImage
        img = img.resize((target_width, target_height), PILImage.LANCZOS)
    img.save(output_path)


def run_f2(podcast_id: str, manual_overrides: dict[str, str] | None = None) -> None:
    manual_overrides = manual_overrides or {}
    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    negative_prompt = cfg["image_gen"]["negative_prompt"]

    if negative_prompt != " ":
        hard_stop(
            phase="F2",
            field="config.image_gen.negative_prompt",
            value=negative_prompt,
            reason="negative prompt musi być literalną spacją \" \"",
        )

    if not paths.characters_json.exists():
        hard_stop(
            phase="F2",
            field="scenario/characters.json",
            value=str(paths.characters_json),
            reason="plik nie istnieje — czy F1d zakończyło się poprawnie?",
        )

    with paths.characters_json.open("r", encoding="utf-8") as f:
        characters = json.load(f)

    description_a = characters["character_a"]["description"]
    description_b = characters["character_b"]["description"]
    setting = characters["setting"]

    targets = {
        "char_a": (paths.char_a_png, _build_portrait_prompt(description_a, setting)),
        "char_b": (paths.char_b_png, _build_portrait_prompt(description_b, setting)),
        "char_studio": (
            paths.char_studio_png,
            _build_studio_prompt(description_a, description_b, setting),
        ),
    }

    to_generate = {}
    for key, (output_path, prompt) in targets.items():
        if key in manual_overrides:
            override_path = Path(manual_overrides[key])
            if not override_path.exists():
                hard_stop(
                    phase="F2",
                    field=f"manual_overrides.{key}",
                    value=str(override_path),
                    reason="podany plik nie istnieje",
                )
            output_path.write_bytes(override_path.read_bytes())
            print(f"[{key}] użyto pliku podanego ręcznie: {override_path}")
        else:
            to_generate[key] = (output_path, prompt)

    if not to_generate:
        print("Wszystkie keyframe'y dostarczone ręcznie — generacja pominięta.")
        return

    sd = load_image_engine(cfg)

    img_cfg = cfg["image_gen"]
    try:
        for i, (key, (output_path, prompt)) in enumerate(to_generate.items(), 1):
            print(f"[{i}/{len(to_generate)}] {key}...", flush=True)
            img = generate_keyframe_image(sd, prompt, negative_prompt, cfg)
            if img is None:
                hard_stop(
                    phase="F2",
                    field=f"keyframe.{key}",
                    value=None,
                    reason=(
                        f"silnik obrazów ({image_engine_name(cfg)}) nie zwrócił obrazu nawet "
                        "w bazowej rozdzielczości — najpewniej brak VRAM (Strata/ComfyUI "
                        "na GPU? sprawdź nvidia-smi) albo usługa Qwen nie wstała "
                        "(log: ubnt_qwen_service.log w katalogu usługi)."
                    ),
                )
            save_keyframe(img, output_path, img_cfg["width"], img_cfg["height"])
            print(f"  zapisano {output_path}")
    finally:
        release_image_engine(sd, cfg)

    print("F2 — gotowe.")


def main() -> None:
    parser = argparse.ArgumentParser(description="F2 — Keyframe'y postaci")
    parser.add_argument("podcast_id")
    parser.add_argument(
        "--override", action="append", default=[],
        metavar="KEY=PATH",
        help="Użyj pliku podanego ręcznie zamiast generować (np. --override char_a=moj_portret.png). "
             "Można podać wielokrotnie.",
    )
    args = parser.parse_args()

    manual_overrides: dict[str, str] = {}
    for item in args.override:
        if "=" not in item:
            print(f"[BŁĄD] --override musi być w formacie KEY=PATH, otrzymano: {item}", file=sys.stderr)
            sys.exit(1)
        key, value = item.split("=", 1)
        manual_overrides[key] = value

    try:
        run_f2(args.podcast_id, manual_overrides=manual_overrides)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()