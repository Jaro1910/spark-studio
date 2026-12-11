from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import imageio_ffmpeg

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.rolki_wan_audio.episodes import (
    clip_video_rel,
    episode_dir,
    read_candidates,
    read_episode,
    scene_audio_rel,
)

CONFIG_KEY = "wan_audio_assembly"

DEFAULTS = {
    "final_resolution": [720, 1280],
    "scene_fade_s": 0.3,
    "scene_black_hold_s": 0.4,
    "scene_skip_black_hold": False,
    "upscale": True,
    "seedvr2": False,
}


def _load_upscale_model(model_path: str, device: str):
    from spandrel import ModelLoader

    path = Path(model_path)
    if not path.exists():
        hard_stop(
            phase="W7",
            field="wan_audio_assembly.upscale_model_path",
            value=model_path,
            reason="plik modelu upscalera nie istnieje (.pth/.safetensors)",
        )
    return ModelLoader().load_from_file(str(path)).eval().to(device)


def upscale_video(model, src: Path, dst: Path, target_res: tuple[int, int],
                  device: str, log=print) -> None:
    import numpy as np
    import torch
    import imageio.v3 as iio

    tw, th = target_res
    meta = iio.immeta(str(src), plugin="pyav")
    fps = float(meta.get("fps", 16))

    writer = imageio_ffmpeg.write_frames(
        str(dst), size=(tw, th), fps=fps, codec="libx264",
        output_params=["-crf", "18", "-preset", "medium"],
    )
    writer.send(None)
    n = 0
    with torch.no_grad():
        for frame in iio.imiter(str(src), plugin="pyav"):
            x = torch.from_numpy(frame).to(device).permute(2, 0, 1).float().div(255).unsqueeze(0)
            y = model(x).clamp(0, 1)

            _, _, sh, sw = y.shape
            scale = min(tw / sw, th / sh)
            new_w, new_h = round(sw * scale), round(sh * scale)
            y = torch.nn.functional.interpolate(
                y, size=(new_h, new_w), mode="bicubic", antialias=True
            ).clamp(0, 1)

            canvas = torch.zeros((1, 3, th, tw), device=y.device, dtype=y.dtype)
            off_x = (tw - new_w) // 2
            off_y = (th - new_h) // 2
            canvas[:, :, off_y:off_y + new_h, off_x:off_x + new_w] = y

            out = (canvas[0].permute(1, 2, 0) * 255).round().byte().cpu().numpy()
            writer.send(np.ascontiguousarray(out))
            n += 1
            if n % 160 == 0:
                log(f"    upscale: {n} klatek...", flush=True)
    writer.close()

SECTIONS = ("subtitles", "intro", "cta")

_LOOK_DEFAULTS = {
    "font_path": "",
    "font_size": 46,
    "text_color": "#FFFFFF",
    "outline_color": "#000000",
    "outline_width": 0,
    "glow": False,
    "glow_color": "#FFC864",
    "glow_radius": 0,
}

_ANIM_DEFAULTS = {
    "style": "single_line",
    "words_per_group": 3,
    "position": "bottom",
    "y_offset_pct": 0.0,
    "line_gap": 96,
    "pair_lead_s": 0.35,
    "fade_s": 0.25,
    "build_max_groups": 3,
}

SECTION_DEFAULTS = {
    "subtitles": {**_ANIM_DEFAULTS, **_LOOK_DEFAULTS},
    "intro": {**_ANIM_DEFAULTS, **_LOOK_DEFAULTS, "font_size": 60,
              "position": "center", "rotation": 0},
    "cta": {**_ANIM_DEFAULTS, **_LOOK_DEFAULTS, "font_size": 54,
            "position": "center", "rotation": 0,
            "url_bottom_pct": 0.82,
            "url_font_size": 40},
}

STYLES = {
    "single_line":      "N słów w jednym wierszu, twarda zmiana",
    "fade_single":      "jak wyżej, ale z przenikaniem",
    "build_up":         "słowa dokładają się w wierszu i czyszczą co N grup",
    "two_line_rolling": "dwa wiersze, para wchodzi na zmianę góra/dół",
}


def migrate_legacy(settings: dict) -> dict:
    if not settings or not any(k in settings for k in ("intro", "cta")):
        return settings or {}
    if all(isinstance(settings.get(k), dict) for k in ("intro", "cta")) \
            and "font_size" not in settings:
        return settings
    base = {k: v for k, v in settings.items() if k not in ("intro", "cta")}
    out = {"subtitles": base}
    for role in ("intro", "cta"):
        merged = {k: v for k, v in base.items()
                  if k in _LOOK_DEFAULTS}
        merged.update(settings.get(role) or {})
        out[role] = merged
    return out


def _cfg(cfg: dict, episode_id: str | None = None) -> dict:
    merged = dict(DEFAULTS)
    section_cfg = dict(cfg.get(CONFIG_KEY) or {})
    from_config = {name: dict(section_cfg.pop(name, None) or {}) for name in SECTIONS}
    merged.update(section_cfg)

    from_episode: dict[str, dict] = {name: {} for name in SECTIONS}
    if episode_id:
        try:
            state = read_episode(episode_id)
        except FileNotFoundError:
            state = {}
        stored = migrate_legacy(state.get("subtitles") or {})
        for name in SECTIONS:
            from_episode[name] = dict(stored.get(name) or {})
        for key in ("upscale", "seedvr2", "scene_skip_black_hold"):
            if key in state:
                merged[key] = bool(state[key])

    for name in SECTIONS:
        section = dict(SECTION_DEFAULTS[name])
        section.update({k: v for k, v in from_config[name].items() if v is not None})
        section.update({k: v for k, v in from_episode[name].items() if v not in (None, "")})
        merged[name] = section
    return merged


def _resolve_font(path_from_cfg: str) -> str | None:
    from src.common.fonts import resolve_font
    return resolve_font(path_from_cfg)


def split_groups(text: str, per_group: int = 3) -> list[str]:
    words = text.split()
    n = max(1, int(per_group))
    return [" ".join(words[i:i + n]) for i in range(0, len(words), n)]


def _group_starts(groups: list[str], duration_s: float) -> list[float]:
    weights = [max(len(g), 1) for g in groups]
    total = sum(weights)
    starts, cursor = [], 0.0
    for w in weights:
        starts.append(round(cursor, 3))
        cursor += duration_s * (w / total)
    return starts


def build_cues(text: str, duration_s: float, scfg: dict) -> list[dict]:
    style = scfg.get("style", "single_line")
    if style not in STYLES:
        hard_stop("W7", "subtitles.style", style,
                  f"nieznany styl napisów — dostępne: {', '.join(STYLES)}")
    groups = split_groups(text, scfg.get("words_per_group", 3))
    if not groups:
        return []
    starts = _group_starts(groups, duration_s)
    cues: list[dict] = []

    if style == "two_line_rolling":
        lead = float(scfg.get("pair_lead_s", 0.35))
        shifted = [min(s + lead, duration_s) if i % 2 else s
                   for i, s in enumerate(starts)]
        for i, g in enumerate(groups):
            end = shifted[i + 2] if i + 2 < len(shifted) else duration_s
            cues.append({"text": g, "start": shifted[i],
                         "end": round(max(end, shifted[i] + 0.2), 3),
                         "row": i % 2, "fade": 0.0})
        return cues

    if style == "build_up":
        span = max(1, int(scfg.get("build_max_groups", 3)))
        for i, _ in enumerate(groups):
            block = i // span
            visible = groups[block * span: i + 1]
            end = starts[i + 1] if i + 1 < len(starts) else duration_s
            cues.append({"text": " ".join(visible), "start": starts[i],
                         "end": round(max(end, starts[i] + 0.2), 3),
                         "row": 0, "fade": 0.0})
        return cues

    fade = float(scfg.get("fade_s", 0.25)) if style == "fade_single" else 0.0
    for i, g in enumerate(groups):
        end = starts[i + 1] if i + 1 < len(starts) else duration_s
        end = round(max(end, starts[i] + 0.2), 3)
        cue_fade = min(fade, (end - starts[i]) / 2) if fade else 0.0
        cues.append({"text": g, "start": starts[i], "end": end,
                     "row": 0, "fade": round(cue_fade, 3)})
    return cues


def subtitle_rows_y(scfg: dict, height: int, band: int) -> list[int]:
    position = scfg.get("position", "bottom")
    gap = int(scfg.get("line_gap", 96))
    if position == "top":
        base = int(height * 0.12)
        rows = [base + gap, base]
    elif position == "center":
        base = (height - band) // 2
        rows = [base + gap // 2, base - gap // 2]
    else:
        base = height - band - int(height * 0.12)
        rows = [base, base - gap]
    offset = int(height * float(scfg.get("y_offset_pct", 0.0)))
    return [r + offset for r in rows]


def _hex_rgb(value: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) != 6:
        return fallback
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return fallback


def _load_font(font_path: str | None, size: int):
    from PIL import ImageFont

    if font_path:
        try:
            return ImageFont.truetype(font_path, size), None
        except Exception as exc:
            return ImageFont.load_default(), f"{Path(font_path).name}: {exc}"
    return ImageFont.load_default(), None


def fit_font(text: str, font_path: str | None, size: int, max_width: int,
             draw=None):
    from PIL import Image, ImageDraw

    if draw is None:
        draw = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    limit = max_width * 0.92
    current = max(12, int(size))
    while current > 12:
        font, warn = _load_font(font_path, current)
        box = draw.textbbox((0, 0), text, font=font)
        if (box[2] - box[0]) <= limit:
            return font, current, warn
        current -= 2
    font, warn = _load_font(font_path, 12)
    return font, 12, warn


def _hex_rgb(value: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) != 6:
        return fallback
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return fallback


_RENDER_ASCII_MAP = {
    "\u2014": "-", "\u2013": "-", "\u2212": "-",
    "\u2018": "'", "\u2019": "'", "\u201a": ",",
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2026": "...", "\u00a0": " ", "\u202f": " ",
    "\u00d7": "x", "\u2022": "*", "\u2192": "->",
}

_FONT_CHARSET_CACHE: dict[str, set[int] | None] = {}


def _font_charset(font_path: str | None) -> set[int] | None:
    if not font_path:
        return set()
    if font_path in _FONT_CHARSET_CACHE:
        return _FONT_CHARSET_CACHE[font_path]
    charset: set[int] | None = None
    try:
        from fontTools.ttLib import TTFont
        with TTFont(font_path, fontNumber=0, lazy=True) as tt:
            charset = set(tt.getBestCmap())
    except Exception:
        charset = None
    _FONT_CHARSET_CACHE[font_path] = charset
    return charset


def font_safe_text(text: str, font_path: str | None) -> str:
    import unicodedata

    charset = _font_charset(font_path)
    out: list[str] = []
    for ch in text:
        if ord(ch) < 128:
            out.append(ch)
            continue
        if charset and ord(ch) in charset:
            out.append(ch)
            continue
        if ch in _RENDER_ASCII_MAP:
            out.append(_RENDER_ASCII_MAP[ch])
            continue
        decomposed = unicodedata.normalize("NFKD", ch)
        ascii_only = "".join(
            c for c in decomposed
            if not unicodedata.combining(c) and ord(c) < 128
        )
        out.append(ascii_only)
    return "".join(out)


def render_text_image(text: str, width: int, height: int,
                      font_path: str | None, font_size: int,
                      style: dict | None = None, log=None):
    from PIL import Image, ImageDraw, ImageFilter

    scfg = style or {}
    fill = _hex_rgb(scfg.get("text_color"), (255, 255, 255))
    outline = _hex_rgb(scfg.get("outline_color"), (0, 0, 0))
    glow_on = bool(scfg.get("glow"))
    glow_rgb = _hex_rgb(scfg.get("glow_color"), (255, 200, 100))

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    measure = ImageDraw.Draw(img)
    text = font_safe_text(text, font_path)
    font, used_size, warn = fit_font(text, font_path, font_size, width, measure)
    if warn and log:
        log(f"[W7] UWAGA: nie udało się wczytać czcionki ({warn}) — "
            "użyto fontu domyślnego")

    ring = int(scfg.get("outline_width") or 0) or max(2, used_size // 12)
    glow_radius = int(scfg.get("glow_radius") or 0) or max(4, used_size // 5)

    box = measure.textbbox((0, 0), text, font=font)
    x = (width - (box[2] - box[0])) // 2 - box[0]
    y = (height - (box[3] - box[1])) // 2 - box[1]

    if glow_on:
        halo = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        hdraw = ImageDraw.Draw(halo)
        spread = max(ring, glow_radius // 2)
        for dx in range(-spread, spread + 1):
            for dy in range(-spread, spread + 1):
                if dx * dx + dy * dy <= spread * spread:
                    hdraw.text((x + dx, y + dy), text, font=font,
                               fill=(*glow_rgb, 255))
        halo = halo.filter(ImageFilter.GaussianBlur(glow_radius))
        img.alpha_composite(halo)
        img.alpha_composite(halo)

    draw = ImageDraw.Draw(img)
    if ring > 0:
        for dx in range(-ring, ring + 1):
            for dy in range(-ring, ring + 1):
                if dx * dx + dy * dy <= ring * ring:
                    draw.text((x + dx, y + dy), text, font=font,
                              fill=(*outline, 235))
    draw.text((x, y), text, font=font, fill=(*fill, 255))

    angle = max(-90.0, min(90.0, float(scfg.get("rotation") or 0)))
    if angle:
        rotated = img.rotate(angle, expand=True, resample=Image.BICUBIC)
        canvas = Image.new("RGBA", (width, rotated.height), (0, 0, 0, 0))
        canvas.paste(rotated, ((width - rotated.width) // 2, 0), rotated)
        img = canvas
    return img


def render_text_png(text: str, out_path: Path, width: int, height: int,
                    font_path: str | None, font_size: int,
                    style: dict | None = None, log=None) -> None:
    img = render_text_image(text, width, height, font_path, font_size, style, log)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def _overlay_graph(items: list[dict], base_label: str = "[0:v]") -> str:
    pre, chain = [], []
    prev = base_label
    for i, item in enumerate(items):
        src = f"[{i + 1}:v]"
        if item.get("fade"):
            d = float(item["fade"])
            span = float(item["end"]) - float(item["start"])
            pre.append(
                f"{src}format=rgba,fade=t=in:st=0:d={d:.3f}:alpha=1,"
                f"fade=t=out:st={max(span - d, 0):.3f}:d={d:.3f}:alpha=1,"
                f"setpts=PTS-STARTPTS+{float(item['start']):.3f}/TB[f{i}]"
            )
            src = f"[f{i}]"
        label = f"[ov{i}]" if i < len(items) - 1 else "[vout]"
        chain.append(
            f"{prev}{src}overlay=x=0:y={item['y']}"
            f":enable='between(t,{float(item['start']):.3f},{float(item['end']):.3f})'{label}"
        )
        prev = label
    return ";".join(pre + chain)


def burn_overlays(src: Path, out_path: Path, pngs: list[Path],
                  items: list[dict], run_ffmpeg) -> None:
    if not pngs:
        shutil.copy(src, out_path)
        return
    args = ["-i", str(src)]
    for png, item in zip(pngs, items):
        if item.get("fade"):
            span = float(item["end"]) - float(item["start"])
            args += ["-loop", "1", "-t", f"{span:.3f}"]
        args += ["-i", str(png)]
    args += [
        "-filter_complex", _overlay_graph(items),
        "-map", "[vout]",
    ]
    args += ["-map", "0:a?", "-c:a", "copy"]
    args += ["-c:v", "libx264", "-crf", "18", "-preset", "medium",
             "-pix_fmt", "yuv420p", str(out_path)]
    run_ffmpeg(args, what=f"napisy -> {out_path.name}")


def segment_rel(candidate_id: str, scene_id: str) -> str:
    return f"segments/{candidate_id}/{scene_id}.mp4"


def final_rel(candidate_id: str) -> str:
    return f"final/{candidate_id}.mp4"


def _concat_clips(clip_paths: list[Path], out_path: Path, fps: int, run_ffmpeg) -> None:
    missing = [p for p in clip_paths if not p.exists()]
    if missing:
        hard_stop("W7", "clips/*.mp4", ", ".join(p.name for p in missing),
                  "brak klipów fragmentów — czy R6 zakończyło tę scenę?")

    args: list[str] = []
    for path in clip_paths:
        args += ["-i", str(path)]
    n = len(clip_paths)
    norm = "".join(
        f"[{i}:v]fps={fps},settb=AVTB,format=yuv420p,setsar=1[v{i}];"
        for i in range(n)
    )
    joined = "".join(f"[v{i}]" for i in range(n))
    graph = f"{norm}{joined}concat=n={n}:v=1:a=0[out]"
    args += [
        "-filter_complex", graph, "-map", "[out]",
        "-c:v", "libx264", "-crf", "18", "-preset", "medium",
        "-pix_fmt", "yuv420p", "-an", str(out_path),
    ]
    run_ffmpeg(args, what=f"sklejka clipów -> {out_path.name}")


def _segment_fingerprint(candidate: dict, scene: dict, acfg: dict,
                         ep_dir: Path) -> str:
    import hashlib

    section = {"intro": "intro", "cta": "cta"}.get(scene.get("scene_intent"), "subtitles")
    parts: list[str] = [section, str(acfg.get("final_resolution")), str(acfg.get("fps"))]
    parts.append(json.dumps(acfg.get(section, {}), sort_keys=True, ensure_ascii=False))
    parts.append(str(scene.get("narration_text_en", "")))
    parts.append(str(scene.get("duration_s", "")))
    if section == "cta":
        parts.append(str((candidate.get("cta") or {}).get("url", "")))

    for rel in [scene_audio_rel(candidate["id"], scene["id"])] + [
        clip_video_rel(candidate["id"], c["id"])
        for c in sorted(scene.get("clips") or [], key=lambda c: c["index"])
    ]:
        path = ep_dir / rel
        if path.is_file():
            stat = path.stat()
            parts.append(f"{rel}:{stat.st_size}:{int(stat.st_mtime)}")

    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _fingerprint_path(segment: Path) -> Path:
    return segment.with_suffix(".fp")


def build_scene_segment(
    ep_dir: Path, candidate: dict, scene: dict, acfg: dict,
    upscale_model, work_dir: Path, engine, log=print, cfg_all: dict | None = None,
) -> Path:
    cand_id = candidate["id"]
    scene_id = scene["id"]
    tw, th = acfg["final_resolution"]
    fps = int(acfg["fps"])

    clips = sorted(scene.get("clips") or [], key=lambda c: c["index"])
    if not clips:
        hard_stop("W7", "clips", f"{cand_id}/{scene_id}",
                  "scena nie ma clipów — uruchom R5")
    clip_paths = [ep_dir / clip_video_rel(cand_id, c["id"]) for c in clips]
    missing = [p.name for p in clip_paths if not p.is_file()]
    if missing:
        hard_stop("W7", "clips/*.mp4", ", ".join(missing),
                  f"brak klipów sceny {scene_id} — czy R6 ją policzyło?")

    audio = ep_dir / scene_audio_rel(cand_id, scene_id)
    if not audio.is_file():
        hard_stop("W7", "audio", str(audio),
                  f"brak audio sceny {scene_id} — uruchom R4")
    duration_s = float(scene.get("duration_s") or 0)
    if duration_s <= 0:
        hard_stop("W7", "duration_s", duration_s,
                  f"scena {scene_id} bez czasu narracji — uruchom R4")

    log(f"[W7] segment {cand_id}/{scene_id}: {len(clip_paths)} clip/y "
        f"-> {tw}x{th}, {duration_s:.2f}s")

    silent = work_dir / f"{cand_id}_{scene_id}_silent.mp4"
    _concat_clips(clip_paths, silent, fps, engine._run_ffmpeg)

    stage_src = silent
    if acfg.get("seedvr2", False):
        from src.rolki_wan_audio.w7_seedvr2 import seedvr2_upscale

        enhanced = work_dir / f"{cand_id}_{scene_id}_seedvr2.mp4"
        seedvr2_upscale(silent, enhanced, cfg_all,
                        tag=f"{cand_id}_{scene_id}", log=log)
        stage_src = enhanced

    use_esrgan = (acfg.get("upscale", True) and upscale_model is not None
                  and not acfg.get("seedvr2", False))
    if acfg.get("upscale", True) and acfg.get("seedvr2", False):
        log("    (ESRGAN pominiety — SeedVR2 juz podniosl rozdzielczosc, "
            "kaskada obu = 64x pikseli i OOM)")

    if use_esrgan:
        scaled = work_dir / f"{cand_id}_{scene_id}_up.mp4"
        upscale_video(upscale_model, stage_src, scaled, (tw, th),
                      acfg["upscale_device"], log=log)
    else:
        scaled = work_dir / f"{cand_id}_{scene_id}_scaled.mp4"
        engine._run_ffmpeg(
            ["-i", str(stage_src), "-vf",
             f"scale={tw}:{th}:flags=lanczos:force_original_aspect_ratio=decrease,"
             f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,settb=AVTB,format=yuv420p",
             "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-an",
             str(scaled)],
            what=f"skalowanie (letterbox) -> {scaled.name}",
        )

    subtitled = scaled
    text = str(scene.get("narration_text_en", "")).strip()
    section = {"intro": "intro", "cta": "cta"}.get(scene.get("scene_intent"), "subtitles")
    scfg = acfg[section]
    if text:
        font_path = _resolve_font(scfg.get("font_path", ""))
        if font_path is None:
            log("[W7] UWAGA: nie znaleziono pliku .ttf — napisy fontem "
                "domyślnym PIL (wybierz czcionkę w karcie R7)")
        cues = build_cues(text, duration_s, scfg)
        size = int(scfg.get("font_size", 46))
        band = int(size * 1.6)
        if scfg.get("glow"):
            band += 2 * (int(scfg.get("glow_radius") or 0) or max(4, size // 5))
        rows_y = subtitle_rows_y(scfg, th, band)
        pngs, items = [], []
        for i, cue in enumerate(cues):
            png = work_dir / f"{cand_id}_{scene_id}_sub{i:03d}.png"
            render_text_png(cue["text"], png, tw, band, font_path, size, scfg,
                            log=log if i == 0 else None)
            pngs.append(png)
            y = rows_y[cue["row"]]
            if i == 0 and (y + band > th or y < 0):
                log(f"[W7] UWAGA: napisy wychodzą poza kadr (y={y}, "
                    f"wys={band}, kadr={th}) — popraw pozycję lub rozmiar")
            items.append({"y": y, "start": cue["start"],
                          "end": cue["end"], "fade": cue["fade"]})
        if section == "cta":
            url = str((candidate.get("cta") or {}).get("url", "")).strip()
            if url:
                url_size = int(scfg.get("url_font_size", 40))
                url_band = int(url_size * 1.6)
                png = work_dir / f"{cand_id}_{scene_id}_url.png"
                image = render_text_image(url, tw, url_band, font_path, url_size, scfg)
                image.save(png)
                pngs.append(png)
                items.append({"y": int(th * float(scfg.get("url_bottom_pct", 0.82))),
                              "start": 0.0, "end": duration_s, "fade": 0.0})
                log(f"[W7]   adres strony: {url}")

        subtitled = work_dir / f"{cand_id}_{scene_id}_sub.mp4"
        log(f"[W7]   napisy: {len(cues)} grup, styl {scfg.get('style')}, "
            f"{scfg.get('words_per_group')} słów/grupa [sekcja {section}]")
        burn_overlays(scaled, subtitled, pngs, items, engine._run_ffmpeg)

    out_path = ep_dir / segment_rel(cand_id, scene_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    engine.mux_audio_fit(subtitled, audio, duration_s, out_path)
    return out_path


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("W7", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (są: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("W7", "production_status", "approved",
                  "żaden kandydat nie jest zatwierdzony — zatwierdź w karcie R1 "
                  "(albo podaj --candidate)")
    return approved


def run_r7(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
    scenes_only: bool = False,
    resume: bool = True,
    upscale: bool | None = None,
    seedvr2: bool | None = None,
    skip_black_hold: bool | None = None,
) -> None:
    from src.phases import f7_assembly as engine

    cfg = load_config()
    acfg = _cfg(cfg, episode_id)
    if upscale is not None:
        acfg["upscale"] = upscale
    if seedvr2 is not None:
        acfg["seedvr2"] = seedvr2
    if skip_black_hold is not None:
        acfg["scene_skip_black_hold"] = skip_black_hold
    acfg["fps"] = int(
        acfg.get("fps")
        or (cfg.get("wan_audio_video") or {}).get("fps")
        or cfg["video_gen"]["fps"]
    )
    acfg["upscale_device"] = acfg.get("upscale_device", "cuda:0")
    tw, th = acfg["final_resolution"]
    if th <= tw:
        hard_stop("W7", "wan_audio_assembly.final_resolution", f"{tw}x{th}",
                  "rolki są PIONOWE — wysokość musi być większa niż szerokość")

    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("W7", "candidates.json", episode_id, str(exc))
    if only_scene and not candidate_id:
        hard_stop("W7", "only_scene", only_scene, "--only-scene wymaga --candidate")

    targets = _select_candidates(data, candidate_id)
    ep_dir = episode_dir(episode_id)
    work_dir = ep_dir / "work_r7"
    work_dir.mkdir(parents=True, exist_ok=True)

    upscale_model = None
    if acfg.get("upscale", True):
        model_path = acfg.get("upscale_model_path")
        if not model_path:
            hard_stop("W7", "wan_audio_assembly.upscale_model_path", model_path,
                      "brak modelu upscalera — ustaw ścieżkę albo wyłącz "
                      "wan_audio_assembly.upscale")
        upscale_model = _load_upscale_model(model_path, acfg["upscale_device"])

    try:
        produced = 0
        skipped_candidates: list[str] = []
        for candidate in targets:
            scenes = candidate.get("scenes", [])
            if only_scene:
                scenes = [s for s in scenes if s.get("id") == only_scene]
                if not scenes:
                    hard_stop("W7", "only_scene", only_scene,
                              f"kandydat {candidate['id']} nie ma sceny o tym id")

            missing = [s["id"] for s in scenes if not (s.get("clips") or [])]
            if missing:
                print(f"[W7] {candidate['id']}: POMIJAM — sceny bez clipów "
                      f"({', '.join(missing)}); uruchom R5/R6 dla tego kandydata")
                skipped_candidates.append(candidate["id"])
                continue

            segments: list[Path] = []
            for scene in scenes:
                seg = ep_dir / segment_rel(candidate["id"], scene["id"])
                fingerprint = _segment_fingerprint(candidate, scene, acfg, ep_dir)
                fp_file = _fingerprint_path(seg)
                current = fp_file.read_text(encoding="utf-8").strip() if fp_file.is_file() else ""
                if resume and seg.is_file() and current == fingerprint:
                    print(f"[W7] segment {candidate['id']}/{scene['id']}: "
                          "już istnieje, pomijam")
                else:
                    if resume and seg.is_file():
                        print(f"[W7] segment {candidate['id']}/{scene['id']}: "
                              "napisy/narracja zmienione — przebudowuję")
                    seg = build_scene_segment(ep_dir, candidate, scene, acfg,
                                              upscale_model, work_dir, engine,
                                              cfg_all=cfg)
                    fp_file.write_text(fingerprint, encoding="utf-8")
                segments.append(seg)

            if scenes_only or only_scene:
                produced += 1
                print(f"[W7] {candidate['id']}: gotowe segmenty scen "
                      f"({len(segments)}) -> {ep_dir / 'segments' / candidate['id']}")
                continue

            if not segments:
                hard_stop("W7", "scenes", candidate["id"], "kandydat nie ma scen")

            durations = [float(s.get("duration_s") or 0) for s in scenes]

            out_path = ep_dir / final_rel(candidate["id"])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            skip_black_hold = bool(acfg.get("scene_skip_black_hold", False))
            engine.assemble_segments_black_gap(
                segments, durations, out_path, int(acfg["fps"]),
                (tw, th), float(acfg["scene_fade_s"]),
                float(acfg["scene_black_hold_s"]),
                skip_black_hold=skip_black_hold,
            )
            total = sum(durations)
            if not skip_black_hold:
                total += (len(segments) - 1) * float(acfg["scene_black_hold_s"])
            produced += 1
            print(f"[W7] {candidate['id']}: GOTOWE -> {out_path} (~{total:.1f}s)")
        if skipped_candidates:
            print(f"[W7] pominięci kandydaci (niepoliczeni): "
                  f"{', '.join(skipped_candidates)}")
        if not produced:
            hard_stop("W7", "kandydaci", skipped_candidates or "brak",
                      "żadnego kandydata nie dało się zmontować — uruchom R5/R6 "
                      "dla wybranego kandydata albo wskaż go przez --candidate")
    finally:
        if upscale_model is not None:
            del upscale_model
            try:
                import torch
                torch.cuda.empty_cache()
            except Exception:
                pass


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="W7 — montaż (tryb Rolki Wan Audio)")
    parser.add_argument("episode_id", help="ID odcinka")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="zbuduj TYLKO tę scenę (wymaga --candidate)")
    parser.add_argument("--scenes-only", action="store_true",
                        help="zbuduj segmenty wszystkich scen, bez montażu całości")
    parser.add_argument("--no-resume", action="store_true",
                        help="przebuduj segmenty, które już istnieją")
    parser.add_argument("--upscale", dest="upscale", action="store_true", default=None,
                        help="wymuś Real-ESRGAN (domyślnie: wartość z configu)")
    parser.add_argument("--no-upscale", dest="upscale", action="store_false",
                        help="wymuś BRAK Real-ESRGAN")
    parser.add_argument("--seedvr2", dest="seedvr2", action="store_true", default=None,
                        help="wymuś SeedVR2 (generatywny upscale przez ComfyUI)")
    parser.add_argument("--no-seedvr2", dest="seedvr2", action="store_false",
                        help="wymuś BRAK SeedVR2")
    parser.add_argument("--skip-black-hold", dest="skip_black_hold", action="store_true",
                        default=None,
                        help="twarde cięcie między scenami — bez fade, bez czerni "
                             "(domyślnie: z configu)")
    parser.add_argument("--no-skip-black-hold", dest="skip_black_hold", action="store_false",
                        help="wymuś wstawkę czerni między scenami")
    args = parser.parse_args()
    try:
        run_r7(args.episode_id, candidate_id=args.candidate,
               only_scene=args.only_scene, scenes_only=args.scenes_only,
               resume=not args.no_resume,
               upscale=args.upscale, seedvr2=args.seedvr2,
               skip_black_hold=args.skip_black_hold)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()