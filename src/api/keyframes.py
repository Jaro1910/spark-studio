from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MANUAL_KEYFRAME_SLOTS: tuple[str, ...] = ("char_a", "char_b", "char_studio")

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass
class ManualKeyframeSlot:
    key: str
    filename: str
    available: bool
    path: str


def _manual_keyframe_path(slot_key: str) -> Path:
    return _REPO_ROOT / "src" / f"{slot_key}.png"


def list_manual_keyframes() -> list[ManualKeyframeSlot]:
    slots = []
    for key in MANUAL_KEYFRAME_SLOTS:
        path = _manual_keyframe_path(key)
        slots.append(
            ManualKeyframeSlot(
                key=key,
                filename=path.name,
                available=path.exists(),
                path=str(path),
            )
        )
    return slots


def build_override_args(selected_keys: list[str]) -> list[str]:
    args: list[str] = []
    for key in selected_keys:
        if key not in MANUAL_KEYFRAME_SLOTS:
            raise ValueError(
                f"Nieznany slot override: {key!r}. Dostępne: {MANUAL_KEYFRAME_SLOTS}"
            )
        path = _manual_keyframe_path(key)
        if not path.exists():
            raise ValueError(
                f"Plik dla slotu {key!r} nie istnieje: {path} "
                f"(wgraj go ręcznie do src/{key}.png, albo odznacz override)"
            )
        args.append(f"--override")
        args.append(f"{key}={path}")
    return args


def get_image_gen_settings() -> dict:
    from src.common.config import load_config

    cfg = load_config()
    img_cfg = cfg["image_gen"]
    return {
        "steps": img_cfg["steps"],
        "cfg_scale": img_cfg["cfg_scale"],
        "sample_method": img_cfg["sample_method"],
        "hires_scale": img_cfg["hires_scale"],
        "seed": img_cfg["seed"],
        "width": img_cfg["width"],
        "height": img_cfg["height"],
        "flow_shift": img_cfg["flow_shift"],
    }