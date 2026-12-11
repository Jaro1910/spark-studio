from __future__ import annotations

from dataclasses import dataclass

from src.common.config import load_config


@dataclass
class ImageStylePreset:
    key: str
    label: str
    suffix: str


def get_image_style_presets() -> list[ImageStylePreset]:
    cfg = load_config()
    presets = cfg["narration"]["image_style_presets"]
    return [
        ImageStylePreset(key=key, label=preset["label"], suffix=preset["suffix"])
        for key, preset in presets.items()
    ]


@dataclass
class MotionEffect:
    id: str
    label: str


def get_motion_effects() -> list[MotionEffect]:
    cfg = load_config()
    effects = cfg["narration"]["motion_effects"]
    return [MotionEffect(id=e["id"], label=e["label"]) for e in effects]


def get_tone_choices() -> list[str]:
    from src.phases.f3_tts import TONE_PARAMS

    return sorted(TONE_PARAMS)


def get_narration_settings() -> dict:
    cfg = load_config()
    n = cfg["narration"]
    return {
        "default_image_style": n["default_image_style"],
        "target_word_count_min": n["target_word_count_min"],
        "target_word_count_max": n["target_word_count_max"],
        "voice": dict(n["voice"]),
        "fallback_motion_effect": n["fallback_motion_effect"],
        "final_resolution": list(n["final_resolution"]),
    }
