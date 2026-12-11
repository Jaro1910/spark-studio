from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.project_paths import existing_podcast_paths

from src.phases.f2_keyframes import (
    load_image_engine, release_image_engine, image_engine_name,
    generate_keyframe_image, save_keyframe,
)


def resolve_style_suffix(style_key: str, narration_cfg: dict) -> str:
    presets = narration_cfg.get("image_style_presets", {})
    preset = presets.get(style_key)
    if preset is None:
        hard_stop(
            phase="F2n-keyframes",
            field="narration.image_style_presets",
            value=style_key,
            reason=f"nieznany preset stylu, dostępne: {sorted(presets)}",
        )
    return preset["suffix"]


def _build_subscene_prompt(visual_description: str, style_suffix: str) -> str:
    return f"{visual_description}{style_suffix}"


def run_f2n_keyframes(
    podcast_id: str,
    style_key: str | None = None,
    manual_overrides: dict[tuple[int, int], str] | None = None,
) -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    else:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, AttributeError):
            pass

    manual_overrides = manual_overrides or {}
    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    negative_prompt = cfg["image_gen"]["negative_prompt"]
    narration_cfg = cfg["narration"]

    if negative_prompt != " ":
        hard_stop(
            phase="F2n-keyframes",
            field="config.image_gen.negative_prompt",
            value=negative_prompt,
            reason="negative prompt musi być literalną spacją \" \" — Qwen Image "
                   "POTWIERDZONO nie reaguje na ten parametr niezależnie od "
                   "jego wartości",
        )

    if not paths.scenes_json.exists():
        hard_stop(
            phase="F2n-keyframes",
            field="scenario/scenes.json",
            value=str(paths.scenes_json),
            reason="plik nie istnieje — czy F1n/F4-split/F2n zakończyło się poprawnie?",
        )

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)

    scenes = data["scenes"]
    effective_style = style_key or narration_cfg["default_image_style"]
    style_suffix = resolve_style_suffix(effective_style, narration_cfg)
    print(f"[F2n-keyframes] styl: {effective_style}")

    targets: dict[tuple[int, int], tuple] = {}
    for scene in scenes:
        idx = scene["scene_index"]
        subscenes = scene.get("subscenes")
        if not subscenes:
            hard_stop(
                phase="F2n-keyframes",
                field=f"scenes[{idx}].subscenes",
                value=subscenes,
                reason="brak pod-fragmentów — czy F4-split zakończyło się dla tej sceny?",
            )
        for subscene in subscenes:
            sub_idx = subscene["subscene_index"]
            visual_description = subscene.get("visual_description")
            if not visual_description:
                hard_stop(
                    phase="F2n-keyframes",
                    field=f"scenes[{idx}].subscenes[{sub_idx}].visual_description",
                    value=visual_description,
                    reason="brak visual_description — czy F2n zakończyło się dla tego pod-fragmentu?",
                )
            output_path = paths.scene_subscene_png(idx, sub_idx)
            prompt = _build_subscene_prompt(visual_description, style_suffix)
            targets[(idx, sub_idx)] = (output_path, prompt, subscene)

    to_generate: dict[tuple[int, int], tuple] = {}
    for key, (output_path, prompt, subscene) in targets.items():
        if key in manual_overrides:
            override_path = Path(manual_overrides[key])
            if not override_path.exists():
                hard_stop(
                    phase="F2n-keyframes",
                    field=f"manual_overrides[{key}]",
                    value=str(override_path),
                    reason="podany plik nie istnieje",
                )
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(override_path.read_bytes())
            subscene["image_path"] = str(output_path)
            print(f"[scena {key[0]}/{key[1]}] użyto pliku podanego ręcznie: {override_path}")
        else:
            to_generate[key] = (output_path, prompt, subscene)

    if not to_generate:
        print("Wszystkie keyframe'y dostarczone ręcznie — generacja pominięta.")
    else:
        sd = load_image_engine(cfg)
        img_cfg = cfg["image_gen"]
        try:
            for i, (key, (output_path, prompt, subscene)) in enumerate(to_generate.items(), 1):
                print(f"[{i}/{len(to_generate)}] scena {key[0]}/{key[1]}...", flush=True)
                img = generate_keyframe_image(sd, prompt, negative_prompt, cfg)
                if img is None:
                    hard_stop(
                        phase="F2n-keyframes",
                        field=f"keyframe.scene_{key[0]}_{key[1]}",
                        value=None,
                        reason=(
                            f"silnik obrazów ({image_engine_name(cfg)}) nie zwrócił obrazu "
                            "nawet w bazowej rozdzielczości — najpewniej brak VRAM "
                            "(sprawdź nvidia-smi) albo usługa Qwen nie wstała."
                        ),
                    )
                output_path.parent.mkdir(parents=True, exist_ok=True)
                save_keyframe(img, output_path, img_cfg["width"], img_cfg["height"])
                subscene["image_path"] = str(output_path)
                print(f"  zapisano {output_path}")
        finally:
            release_image_engine(sd, cfg)

    with paths.scenes_json.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"F2n-keyframes — gotowe ({len(targets)} pod-fragmentów).")


def main() -> None:
    parser = argparse.ArgumentParser(description="F2n — Keyframe'y per pod-fragment (tryb Rolki)")
    parser.add_argument("podcast_id")
    parser.add_argument(
        "--style", default=None,
        help="klucz presetu stylu z narration.image_style_presets (domyślnie: "
             "narration.default_image_style z configu)",
    )
    parser.add_argument(
        "--override", action="append", default=[],
        metavar="SCENE_INDEX:SUBSCENE_INDEX=PATH",
        help="Użyj pliku podanego ręcznie zamiast generować dla danego "
             "pod-fragmentu (np. --override 3:0=moj_obraz.png). "
             "Można podać wielokrotnie.",
    )
    args = parser.parse_args()

    manual_overrides: dict[tuple[int, int], str] = {}
    for item in args.override:
        if "=" not in item or ":" not in item.split("=", 1)[0]:
            print(
                f"[BŁĄD] --override musi być w formacie SCENE_INDEX:SUBSCENE_INDEX=PATH, "
                f"otrzymano: {item}", file=sys.stderr,
            )
            sys.exit(1)
        key_part, value = item.split("=", 1)
        scene_str, subscene_str = key_part.split(":", 1)
        manual_overrides[(int(scene_str), int(subscene_str))] = value

    try:
        run_f2n_keyframes(args.podcast_id, style_key=args.style, manual_overrides=manual_overrides)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()