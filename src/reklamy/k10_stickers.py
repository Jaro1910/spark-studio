from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

from src.reklamy import store

MAX_PER_SCENE = 3
ASSET_EXT = (".png", ".webp", ".jpg", ".jpeg")

ANIM_IN = {
    "none": "bez animacji", "fade": "przenikanie", "slide_left": "wjazd z lewej", "slide_right": "wjazd z prawej",
    "slide_top": "wjazd z góry", "slide_bottom": "wjazd z dołu", "pop": "pop-up (wyskok)", "zoom_in": "zoom in",
    "zoom_out": "zoom out", "spin": "obrót",
}
ANIM_OUT = {
    "none": "bez animacji", "fade": "przenikanie", "slide_left": "wyjazd w lewo", "slide_right": "wyjazd w prawo",
    "slide_top": "wyjazd w górę", "slide_bottom": "wyjazd w dół", "pop": "pop (zniknięcie)", "zoom_in": "zoom in",
    "zoom_out": "zoom out", "spin": "obrót",
}
LOOPS = {"none": "brak", "blink": "miganie", "pulse": "pulsowanie", "wobble": "kołysanie", "float": "unoszenie",
         "shake": "drżenie"}

STICKER_DEFAULT = {"file": None, "x": 0.5, "y": 0.3, "scale": 0.3, "rotation": 0.0, "opacity": 1.0,
                   "start_s": 0.0, "end_s": None, "anim_in": "pop", "anim_out": "fade", "anim_s": 0.4,
                   "loop": "none"}

WATERMARK_DEFAULTS = {"enabled": True, "source": "logo", "file": None, "x": 0.85, "y": 0.06,
                      "width_pct": 0.18, "opacity": 0.6}
_CORNERS = {"top-right": (0.85, 0.06), "top-left": (0.15, 0.06), "bottom-right": (0.85, 0.94),
            "bottom-left": (0.15, 0.94)}


def add_asset(episode_id: str, name: str, fileobj) -> dict:
    from PIL import Image

    ext = Path(name).suffix.lower()
    if ext not in ASSET_EXT:
        raise ValueError(f"grafika: tylko {', '.join(ASSET_EXT)} (dostałem {ext or 'brak rozszerzenia'})")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(name).stem)[:60] or "grafika"
    rel = f"montage/assets/{store.now().replace(':', '')}_{stem}{ext}"
    dest = store.episode_dir(episode_id) / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as out:
        shutil.copyfileobj(fileobj, out)
    try:
        with Image.open(dest) as im:
            im.verify()
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise ValueError(f"grafika „{name}” nie jest poprawnym obrazem ({exc})") from exc
    data = store.read_montage(episode_id)
    item = {"file": rel, "name": Path(name).name, "added_at": store.now()}
    data.setdefault("assets", []).append(item)
    store.write_montage(episode_id, data)
    return item


def assets(data: dict) -> list[dict]:
    return list(data.get("assets") or [])


def _num(v, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def sticker(raw: dict | None) -> dict | None:
    if not raw or not raw.get("file"):
        return None
    st = {**STICKER_DEFAULT, **{k: v for k, v in raw.items() if k in STICKER_DEFAULT and v not in (None, "")}}
    for k in ("x", "y", "scale", "rotation", "opacity", "start_s", "anim_s"):
        st[k] = _num(st[k], STICKER_DEFAULT[k])
    st["end_s"] = None if raw.get("end_s") in (None, "") else _num(raw["end_s"], 0)
    st["anim_in"] = st["anim_in"] if st["anim_in"] in ANIM_IN else "none"
    st["anim_out"] = st["anim_out"] if st["anim_out"] in ANIM_OUT else "none"
    st["loop"] = st["loop"] if st["loop"] in LOOPS else "none"
    return st


def scene_stickers(data: dict, scene_id: str) -> list[dict | None]:
    raw = list((data.get("stickers") or {}).get(scene_id) or [])[:MAX_PER_SCENE]
    raw += [None] * (MAX_PER_SCENE - len(raw))
    return [sticker(r) for r in raw]


def watermark(opts_wm: dict | None) -> dict:
    saved = dict(opts_wm or {})
    wm = {**WATERMARK_DEFAULTS, **{k: v for k, v in saved.items() if k in WATERMARK_DEFAULTS and v is not None}}
    if "x" not in saved and saved.get("corner") in _CORNERS:
        wm["x"], wm["y"] = _CORNERS[saved["corner"]]
    for k in ("x", "y", "width_pct", "opacity"):
        wm[k] = _num(wm[k], WATERMARK_DEFAULTS[k])
    return wm


def watermark_file(episode_id: str, wm: dict) -> str | None:
    if wm.get("source") == "file" and wm.get("file"):
        return wm["file"] if (store.episode_dir(episode_id) / wm["file"]).is_file() else None
    lg = store.read_form(episode_id).get("logo")
    return lg["file"] if lg and lg.get("file") else None


def _ease(q: float) -> float:
    return 1 - (1 - q) ** 3


def _back(q: float) -> float:
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (q - 1) ** 3 + c1 * (q - 1) ** 2


def _phase(kind: str, q: float, st: dict, pos: list, w: float, h: float, tw: int, th: int) -> None:
    if kind == "none" or q >= 1:
        return
    e = _ease(q)
    cx, cy = st["x"] * tw, st["y"] * th
    if kind == "fade":
        pos[4] *= q
    elif kind == "slide_left":
        pos[0] -= (cx + w) * (1 - e)
    elif kind == "slide_right":
        pos[0] += (tw - cx + w) * (1 - e)
    elif kind == "slide_top":
        pos[1] -= (cy + h) * (1 - e)
    elif kind == "slide_bottom":
        pos[1] += (th - cy + h) * (1 - e)
    elif kind == "pop":
        pos[2] *= max(0.0, _back(q))
        pos[4] *= min(1.0, q * 3)
    elif kind == "zoom_in":
        pos[2] *= 0.3 + 0.7 * e
        pos[4] *= q
    elif kind == "zoom_out":
        pos[2] *= 2.0 - e
        pos[4] *= q
    elif kind == "spin":
        pos[2] *= e
        pos[3] += 360 * (1 - e)


def state(st: dict, t: float, L: float, tw: int, th: int, w: float, h: float) -> tuple | None:
    start = max(0.0, st["start_s"])
    end = min(L, st["end_s"]) if st["end_s"] is not None else L
    if t < start or t > end or end <= start:
        return None
    a_s = max(0.05, min(st["anim_s"], (end - start) / 2))
    pos = [0.0, 0.0, 1.0, st["rotation"], st["opacity"]]
    _phase(st["anim_in"], (t - start) / a_s, st, pos, w, h, tw, th)
    _phase(st["anim_out"], (end - t) / a_s, st, pos, w, h, tw, th)
    tt = t - start
    loop = st["loop"]
    if loop == "blink":
        pos[4] *= 1.0 if (tt * 4) % 2 < 1.2 else 0.0
    elif loop == "pulse":
        pos[2] *= 1 + 0.08 * math.sin(2 * math.pi * 1.2 * tt)
    elif loop == "wobble":
        pos[3] += 6 * math.sin(2 * math.pi * 1.5 * tt)
    elif loop == "float":
        pos[1] += 0.012 * th * math.sin(2 * math.pi * 0.6 * tt)
    elif loop == "shake":
        pos[0] += 0.006 * tw * math.sin(2 * math.pi * 9 * tt)
        pos[1] += 0.004 * th * math.sin(2 * math.pi * 7 * tt + 1)
    return st["x"] * tw + pos[0], st["y"] * th + pos[1], pos[2], pos[3], max(0.0, min(1.0, pos[4]))


def paste(frame, img, cx: float, cy: float, width: float, rotation: float, alpha: float) -> None:
    from PIL import Image

    if width < 2 or alpha <= 0:
        return
    h = max(1, int(round(img.height * width / img.width)))
    im = img.resize((max(1, int(round(width))), h), Image.LANCZOS)
    if rotation:
        im = im.rotate(-rotation, resample=Image.BICUBIC, expand=True)
    if alpha < 1:
        a = im.getchannel("A").point(lambda v: int(v * alpha))
        im.putalpha(a)
    x, y = int(round(cx - im.width / 2)), int(round(cy - im.height / 2))
    sx, sy = max(0, -x), max(0, -y)
    if sx >= im.width or sy >= im.height or x >= frame.width or y >= frame.height:
        return
    crop = im.crop((sx, sy, min(im.width, frame.width - x), min(im.height, frame.height - y)))
    frame.alpha_composite(crop, (max(0, x), max(0, y)))


def load(episode_id: str, rel: str):
    from PIL import Image

    return Image.open(store.episode_dir(episode_id) / rel).convert("RGBA")


def draw(frame, img, st: dict, t: float, L: float) -> None:
    tw, th = frame.size
    w = st["scale"] * tw
    s = state(st, t, L, tw, th, w, w * img.height / img.width)
    if s:
        cx, cy, k, rot, a = s
        paste(frame, img, cx, cy, w * k, rot, a)


def rest_time(st: dict, L: float) -> float:
    start = max(0.0, st["start_s"])
    end = min(L, st["end_s"]) if st["end_s"] is not None else L
    return min(max(start, end - 0.01), start + max(0.05, st["anim_s"]) + 0.01)


def draw_watermark(frame, img, wm: dict) -> None:
    tw, th = frame.size
    w = max(8.0, tw * wm["width_pct"])
    h = w * img.height / img.width
    cx = min(max(wm["x"] * tw, w / 2), tw - w / 2)
    cy = min(max(wm["y"] * th, h / 2), th - h / 2)
    paste(frame, img, cx, cy, w, 0.0, wm["opacity"])


def burn(episode_id: str, src: Path, dest: Path, stickers: list[dict], L: float, fps: int, tw: int, th: int,
         work: Path, run_ffmpeg, tag: str) -> None:
    from PIL import Image

    active = [s for s in stickers if s]
    if not active:
        shutil.copy(src, dest)
        return
    args, graph, last = ["-i", str(src)], [], "0:v"
    for k, st in enumerate(active, 1):
        img = load(episode_id, st["file"])
        seq = work / f"{tag}_stk{k}"
        shutil.rmtree(seq, ignore_errors=True)
        seq.mkdir(parents=True)
        start = max(0.0, st["start_s"])
        end = min(L, st["end_s"]) if st["end_s"] is not None else L
        n = max(1, int(math.ceil((end - start) * fps)))
        for i in range(n):
            frame = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            draw(frame, img, st, start + i / fps, L)
            frame.save(seq / f"{i:05d}.png", compress_level=1)
        args += ["-framerate", str(fps), "-i", str(seq / "%05d.png")]
        graph.append(f"[{k}:v]format=rgba,setpts=PTS-STARTPTS+{start:.3f}/TB[s{k}]")
        graph.append(f"[{last}][s{k}]overlay=0:0:eof_action=pass:format=auto[v{k}]")
        last = f"v{k}"
    args += ["-filter_complex", ";".join(graph), "-map", f"[{last}]", "-an", "-c:v", "libx264", "-crf", "18",
             "-preset", "medium", "-pix_fmt", "yuv420p", "-t", f"{L:.3f}", str(dest)]
    run_ffmpeg(args, what=f"grafiki {tag}")
