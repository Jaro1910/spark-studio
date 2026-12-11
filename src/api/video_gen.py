from __future__ import annotations

from src.common.config import load_config

ATTENTION_BACKEND_CHOICES: list[str] = [
    "cudnn",
    "efficient",
    "flash",
    "math",
    "sage",
    "sage_fp16_triton",
    "sage_fp16_cuda",
]


QUALITY_FIELDS: tuple[str, ...] = (
    "width",
    "height",
    "fps",
    "steps",
    "guidance",
    "flow_shift",
    "boundary_ratio",
    "lean_blocks",
    "attention_backend",
    "cache_threshold",
    "seed",
    "negative_prompt",
)


def get_video_gen_settings() -> dict:
    cfg = load_config()
    vg = cfg["video_gen"]
    return {key: vg[key] for key in QUALITY_FIELDS}


def get_attention_backend_choices() -> list[str]:
    return ATTENTION_BACKEND_CHOICES