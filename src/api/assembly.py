from __future__ import annotations

from src.common.config import load_config

QUALITY_FIELDS: tuple[str, ...] = (
    "final_resolution",
    "upscale_factor",
    "crossfade_s",
    "fps_interpolation",
    "upscale_device",
    "face_restore",
    "face_restore_device",
    "face_restore_only_center",
    "video_backend",
    "static_keyframe",
    "static_keyframe_source",
)


def get_assembly_settings() -> dict:
    cfg = load_config()
    asm = cfg["assembly"]
    result = {key: asm[key] for key in QUALITY_FIELDS if key in asm}
    if "video_backend" not in result:
        result["video_backend"] = "static" if bool(asm.get("static_keyframe", False)) else "wan"
    return result


def build_face_restore_argv(face_restore: bool | None) -> list[str]:
    if face_restore is None:
        return []
    return ["--face-restore"] if face_restore else ["--no-face-restore"]


def build_video_backend_argv(video_backend: str | None) -> list[str]:
    if video_backend is None:
        return []
    return ["--video-backend", video_backend]


def build_static_keyframe_argv(static_keyframe: bool | None,
                               static_keyframe_source: str | None) -> list[str]:
    argv: list[str] = []
    if static_keyframe is not None:
        argv += ["--static-keyframe"] if static_keyframe else ["--no-static-keyframe"]
    if static_keyframe_source is not None:
        argv += ["--static-keyframe-source", static_keyframe_source]
    return argv