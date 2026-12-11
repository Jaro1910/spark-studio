from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import common
from src.reklamy.episodes import (
    PLATFORMS,
    episode_dir,
    read_artifact,
    read_brief,
    read_episode,
    read_form,
    resolve_input,
    write_artifact,
)

PHASE = "K9"
SR = 48000


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _cfg() -> dict:
    return load_config().get("ads_assembly") or {}


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def ff(args: list[str], what: str) -> str:
    proc = subprocess.run([_ffmpeg(), "-hide_banner", "-y", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        hard_stop(PHASE, "ffmpeg", what, proc.stderr[-800:])
    return proc.stderr


def final_size(fmt: str) -> tuple[int, int]:
    w, h = (_cfg().get("sizes") or {}).get(fmt) or {"9:16": [1080, 1920], "1:1": [1080, 1080],
                                                     "16:9": [1920, 1080]}[fmt]
    return int(w), int(h)


def safe_zone(platform: str) -> dict:
    zones = _cfg().get("safe_zones") or {}
    z = dict(zones.get("default") or {"top": 0.1, "bottom": 0.2, "left": 0.06, "right": 0.06})
    z.update(zones.get(platform) or {})
    return z


def _font(size: int, bold: bool = True):
    from src.common.fonts import pil_font
    cfg = _cfg()
    return pil_font(size, cfg.get("font_path") if bold else cfg.get("font_path_regular"))


def _wrap(draw, text: str, font, max_w: int, max_lines: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,") + "…"
    return lines


def text_png(text: str, size: tuple[int, int], zone: dict, where: str, out: Path, style: str) -> Path:
    from PIL import Image, ImageDraw
    w, h = size
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cfg = _cfg()
    rel = float(cfg.get("onscreen_font_rel" if style == "onscreen" else "subtitle_font_rel",
                        0.065 if style == "onscreen" else 0.045))
    font = _font(int(w * rel))
    left, right = int(w * zone["left"]), int(w * (1 - zone["right"]))
    lines = _wrap(d, text.upper() if style == "onscreen" else text, font, right - left,
                  2 if style == "onscreen" else int(cfg.get("subtitle_max_lines", 2)))
    line_h = int(font.size * 1.25)
    block_h = line_h * len(lines)
    y = int(h * zone["top"]) + int(h * 0.04) if where == "top" else int(h * (1 - zone["bottom"])) - block_h - int(h * 0.02)
    stroke = max(2, font.size // 12)
    for line in lines:
        tw = d.textlength(line, font=font)
        x = left + ((right - left) - tw) / 2
        if style == "subtitle":
            pad = font.size * 0.25
            d.rounded_rectangle([x - pad, y - pad * 0.4, x + tw + pad, y + line_h - pad * 0.2],
                                radius=int(pad), fill=(0, 0, 0, 150))
            d.text((x, y), line, font=font, fill=(255, 255, 255, 255))
        else:
            d.text((x, y), line, font=font, fill=(255, 255, 255, 255), stroke_width=stroke,
                   stroke_fill=(0, 0, 0, 255))
        y += line_h
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def _colors(form: dict) -> tuple[tuple, tuple]:
    found = re.findall(r"#([0-9a-fA-F]{6})", form["brand"].get("colors") or "")
    conv = [tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) for c in found]
    bg = conv[0] if conv else (17, 17, 17)
    accent = conv[1] if len(conv) > 1 else (200, 16, 46)
    return bg, accent


def _load_logo(episode_id: str) -> "object | None":
    from PIL import Image
    d = episode_dir(episode_id) / "inputs" / "logo"
    files = sorted(p for p in d.glob("*") if p.is_file()) if d.exists() else []
    for p in files:
        if p.suffix.lower() == ".svg":
            try:
                import cairosvg
                import io
                return Image.open(io.BytesIO(cairosvg.svg2png(url=str(p), output_width=1024))).convert("RGBA")
            except ImportError:
                print(f"[{PHASE}] uwaga: logo SVG ({p.name}) wymaga cairosvg — wgraj PNG albo zainstaluj cairosvg",
                      flush=True)
                continue
        return Image.open(p).convert("RGBA")
    return None


def card_png(episode_id: str, form: dict, brief: dict, script: dict, size: tuple[int, int], zone: dict,
             out: Path) -> tuple[Path, list[str]]:
    from PIL import Image, ImageDraw, ImageOps
    w, h = size
    bg, accent = _colors(form)
    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)
    warn = []
    top, bottom = int(h * zone["top"]), int(h * (1 - zone["bottom"]))
    left, right = int(w * zone["left"]), int(w * (1 - zone["right"]))
    width = right - left
    gap = int(h * 0.025)

    logo = _load_logo(episode_id)
    if logo:
        logo.thumbnail((int(width * 0.5), int(h * 0.09)))
    else:
        warn.append("brak logo (K0 → Logo)")
    p = form["product"]
    price_ok = form.get("price_confirmed") or (form.get("provenance") or {}).get("product.price") != "web"
    if p["price"] and not price_ok:
        warn.append("cena ze strony niepotwierdzona — pominięta na planszy")
    blocks = []
    for text, rel, color, upper in (((script.get("cta") or {}).get("on_screen") or "", 0.075, (255, 255, 255), True),
                                    (" · ".join(x for x in ((p["price"] if price_ok else ""), p["offer"]) if x),
                                     0.048, accent, False)):
        if text:
            font = _font(int(w * rel))
            blocks.append((_wrap(d, text.upper() if upper else text, font, width, 2), font, color))
    text_h = sum(int(f.size * 1.25) * len(ls) for ls, f, _c in blocks) + gap * len(blocks)
    disc_font = _font(int(w * 0.026), bold=False)
    disc_lines = [ln for dl in form["product"].get("disclaimers") or [] for ln in _wrap(d, dl, disc_font, width, 2)]
    disc_h = int(disc_font.size * 1.3) * len(disc_lines)

    y = top + int(h * 0.02)
    logo_h = (logo.height + gap) if logo else 0
    room = (bottom - disc_h - gap) - (y + logo_h) - text_h - gap
    photos = brief.get("photos") or []
    pack = next((ph for ph in photos if ph.get("tag") == "packshot"), photos[0] if photos else None)
    if logo:
        img.paste(logo, (left + (width - logo.width) // 2, y), logo)
        y += logo.height + gap
    if pack and room > h * 0.08:
        ph = Image.open(resolve_input(episode_id, pack["file"])).convert("RGB")
        ph = ImageOps.contain(ph, (int(width * 0.8) - 16, int(room) - 16))
        frame = Image.new("RGB", (ph.width + 16, ph.height + 16), (255, 255, 255))
        frame.paste(ph, (8, 8))
        img.paste(frame, (left + (width - frame.width) // 2, y))
        y += frame.height + gap
    elif pack:
        warn.append("za mało miejsca na packshot (skróć teksty/disclaimery)")
    else:
        warn.append("brak packshotu (K0 → zdjęcia)")

    for lines, font, color in blocks:
        for line in lines:
            tw = d.textlength(line, font=font)
            d.text((left + (width - tw) / 2, y), line, font=font, fill=color)
            y += int(font.size * 1.25)
        y += gap
    yy = bottom - disc_h
    for line in disc_lines:
        tw = d.textlength(line, font=disc_font)
        d.text((left + (width - tw) / 2, yy), line, font=disc_font, fill=(220, 220, 220))
        yy += int(disc_font.size * 1.3)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out, warn


def timeline(board: dict, script: dict, audio: dict, hook_id: str) -> list[dict]:
    r = common.rules()
    pause = float(r.get("line_pause_s", 0.3))
    lead = float(_cfg().get("line_lead_s", 0.1))
    lines_audio = (audio.get("scripts", {}).get(script["id"]) or {}).get("lines") or {}
    texts = {h["id"]: h for h in script.get("hooks") or []}
    texts.update({b["id"]: b for b in script.get("body") or []})
    texts["cta"] = script.get("cta") or {}
    t = 0.0
    out = []
    for shot in board.get("shots") or []:
        placed = []
        cursor = lead
        for lid in shot.get("lines") or []:
            key = hook_id if lid == "hook" else lid
            a = lines_audio.get(key)
            if not a:
                hard_stop(PHASE, "audio", f"{script['id']}:{key}", "brak audio linii — uruchom K7")
            placed.append({"line": key, "file": a["file"], "start": t + cursor, "end": t + cursor + a["duration_s"],
                           "spoken": texts.get(key, {}).get("spoken", ""),
                           "on_screen": texts.get(key, {}).get("on_screen", "")})
            cursor += a["duration_s"] + pause
        dur = max(cursor, float(r.get("card_min_s", 2.5)) if shot["type"] == "card" else 0.0,
                  float(r.get("shot_min_s", 1.5)))
        out.append({**shot, "start": t, "dur": round(dur, 3), "placed": placed})
        t += dur
    return out


def shot_segment(episode_id: str, sid: str, shot: dict, hook_id: str, video: dict, size: tuple[int, int],
                 rate: int, card: Path | None, work: Path) -> Path:
    w, h = size
    seg = work / f"seg_{shot['id']}_{hook_id if shot['type'] == 's2v' else 'x'}.mp4"
    fit = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1,fps={rate}"
    if shot["type"] == "card":
        ff(["-loop", "1", "-i", str(card), "-t", f"{shot['dur']:.3f}", "-vf", fit, "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-crf", "16", str(seg)], f"plansza {shot['id']}")
        return seg
    key = f"{shot['id']}@{hook_id}" if shot["type"] == "s2v" and "hook" in (shot.get("lines") or []) else shot["id"]
    e = ((video.get("boards") or {}).get(sid) or {}).get(key) or {}
    if e.get("selected") is None or not e.get("candidates"):
        hard_stop(PHASE, "video", f"{sid}:{key}", "ujęcie bez wybranego klipu — uruchom/wybierz w K8")
    src = episode_dir(episode_id) / "video" / e["candidates"][e["selected"]]["file"]
    ff(["-i", str(src), "-an", "-vf", f"{fit},tpad=stop_mode=clone:stop_duration=10",
        "-t", f"{shot['dur']:.3f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", str(seg)],
       f"ujęcie {sid}:{key}")
    return seg


def voice_track(episode_id: str, tl: list[dict], total: float, out: Path) -> Path:
    import soundfile as sf
    track = np.zeros(int(total * SR) + SR, dtype=np.float32)
    for shot in tl:
        for p in shot["placed"]:
            data, sr = sf.read(str(episode_dir(episode_id) / "audio" / p["file"]), dtype="float32")
            if data.ndim > 1:
                data = data.mean(axis=1)
            if sr != SR:
                idx = np.linspace(0, len(data) - 1, int(len(data) * SR / sr))
                data = np.interp(idx, np.arange(len(data)), data).astype(np.float32)
            a = int(p["start"] * SR)
            track[a:a + len(data)] += data[: max(0, len(track) - a)]
    sf.write(str(out), track[: int(total * SR)], SR)
    return out


def mix(voice: Path, music: Path | None, total: float, lufs: float, out: Path) -> None:
    cfg = _cfg()
    fade = float(cfg.get("music_fade_out_s", 0.8))
    if music and music.is_file():
        graph = (f"[1:a]aresample={SR},atrim=0:{total:.3f},asetpts=N/SR/TB,"
                 f"volume={float(cfg.get('music_gain_db', -14))}dB,"
                 f"afade=t=out:st={max(0.0, total - fade):.3f}:d={fade}[m];"
                 f"[0:a]aresample={SR},asplit=2[v][sc];"
                 f"[m][sc]sidechaincompress=threshold={cfg.get('duck_threshold', 0.03)}:"
                 f"ratio={cfg.get('duck_ratio', 8)}:attack=15:release=350[md];"
                 f"[v][md]amix=inputs=2:normalize=0:duration=first,"
                 f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample={SR}[a]")
        ff(["-i", str(voice), "-i", str(music), "-filter_complex", graph, "-map", "[a]", "-t", f"{total:.3f}",
            "-c:a", "pcm_s16le", str(out)], "miks audio")
    else:
        ff(["-i", str(voice), "-af", f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample={SR}", "-t", f"{total:.3f}",
            "-c:a", "pcm_s16le", str(out)], "audio (bez muzyki)")


def measure_lufs(path: Path) -> float | None:
    log = ff(["-i", str(path), "-af", "ebur128", "-f", "null", "-"], "pomiar głośności")
    m = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", log)
    return float(m[-1]) if m else None


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(episode_id: str, sid: str, hook: str, platform: str, tl: list[dict], out: Path,
             checklist: dict) -> dict:
    ep = episode_dir(episode_id)

    def art(name):
        try:
            return read_artifact(episode_id, name)
        except FileNotFoundError:
            return {}
    frames, video, audio = art("frames"), art("video"), art("audio")
    inputs = {}
    for p in sorted((ep / "inputs").rglob("*")):
        if p.is_file() and not p.name.startswith("."):
            inputs[p.relative_to(ep / "inputs").as_posix()] = _sha(p)
    shots = []
    for s in tl:
        item = {"id": s["id"], "type": s["type"], "start": round(s["start"], 3), "duration": s["dur"],
                "lines": [p["line"] for p in s["placed"]]}
        fe = ((frames.get("boards") or {}).get(sid) or {}).get(s["id"]) or {}
        if fe.get("candidates") and fe.get("selected") is not None:
            c = fe["candidates"][fe["selected"]]
            item["frame"] = {k: c.get(k) for k in ("file", "seed", "mode", "prompt", "model")}
        key = f"{s['id']}@{hook}" if s["type"] == "s2v" and "hook" in (s.get("lines") or []) else s["id"]
        ve = ((video.get("boards") or {}).get(sid) or {}).get(key) or {}
        if ve.get("candidates") and ve.get("selected") is not None:
            c = ve["candidates"][ve["selected"]]
            item["clip"] = {k: c.get(k) for k in ("file", "kind", "seed", "prompt")}
        if s["type"] == "footage":
            item["footage"] = s.get("footage")
        shots.append(item)
    models = {}
    for name in ("candidates", "scripts", "storyboard", "dossier"):
        if art(name).get("model"):
            models[name] = art(name)["model"]
    cfg = load_config()
    models.update({"frames": "qwen-image-2.1", "i2v": "wan2.2-i2v (video_gen)",
                   "s2v": (cfg.get("wan_audio_video") or {}).get("diffusion_model", "wan2.2-s2v"),
                   "tts": "xtts_v2", "music": "ACE-Step 1.5",
                   "llm_selected_per_phase": read_episode(episode_id).get("models") or {}})
    music = ((audio.get("scripts") or {}).get(sid) or {}).get("music") or {}
    return {"output": out.name, "sha256": _sha(out), "created_at": _now(), "script_id": sid, "hook": hook,
            "platform": platform, "shots": shots, "music": {k: music.get(k) for k in ("file", "prompt", "seed")},
            "models": models, "inputs_sha256": inputs, "checklist": checklist,
            "assembly_config": _cfg()}


def run(episode_id: str, only: str | None = None) -> dict:
    common.require_ready(episode_id, PHASE)
    form = read_form(episode_id)
    brief = read_brief(episode_id)
    fmt = form["market"]["format"]
    size = final_size(fmt)
    rate = int(_cfg().get("output_fps", 30))
    frames = read_artifact(episode_id, "frames")
    video = read_artifact(episode_id, "video")
    audio = read_artifact(episode_id, "audio")
    scripts = {s["id"]: s for s in read_artifact(episode_id, "scripts").get("scripts") or []}
    boards = [b for b in read_artifact(episode_id, "storyboard").get("storyboards") or []
              if (frames.get("approved") or {}).get(b["script_id"]) and (not only or b["script_id"] == only)]
    if not boards:
        hard_stop(PHASE, "storyboard", only, "brak storyboardów z zatwierdzonymi klatkami (K6) i klipami (K8)")
    platforms = form["market"]["platforms"] or ["instagram_reels"]
    limit = float(form["market"]["duration_s"])
    try:
        final = read_artifact(episode_id, "final")
    except FileNotFoundError:
        final = {"outputs": []}
    final["outputs"] = [o for o in final.get("outputs") or [] if not any(o["script_id"] == b["script_id"] for b in boards)]

    for board in boards:
        sid = board["script_id"]
        script = scripts[sid]
        errors = [i for i in board.get("issues") or [] if i["level"] == "error"]
        if errors:
            hard_stop(PHASE, "storyboard", sid, "storyboard ma błędy — popraw w K5: "
                      + "; ".join(i["message"] for i in errors))
        music_rel = (((audio.get("scripts") or {}).get(sid) or {}).get("music") or {}).get("file")
        music = episode_dir(episode_id) / "audio" / music_rel if music_rel else None
        if not music:
            print(f"[{PHASE}] {sid}: brak muzyki (K7) — montaż z samym lektorem", flush=True)
        for hook in [h["id"] for h in script.get("hooks") or []]:
            tl = timeline(board, script, audio, hook)
            total = round(sum(s["dur"] for s in tl), 3)
            work = episode_dir(episode_id) / "final" / "_work" / f"{sid}_{hook}"
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            voice = voice_track(episode_id, tl, total, work / "voice.wav")
            for platform in platforms:
                zone = safe_zone(platform)
                pw = work / platform
                pw.mkdir()
                card, card_warn = None, []
                if any(s["type"] == "card" for s in tl):
                    card, card_warn = card_png(episode_id, form, brief, script, size, zone, pw / "card.png")
                segs = [shot_segment(episode_id, sid, s, hook, video, size, rate, card, pw) for s in tl]
                concat = pw / "concat.txt"
                concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in segs), encoding="utf-8")
                raw = pw / "raw.mp4"
                ff(["-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(raw)], "sklejanie ujęć")

                overlays = []
                for s in tl:
                    if s["type"] == "card":
                        continue
                    for p in s["placed"]:
                        if p["on_screen"]:
                            overlays.append((text_png(p["on_screen"], size, zone, "top",
                                                      pw / f"os_{p['line']}.png", "onscreen"),
                                             p["start"] - 0.05, p["end"] + 0.25))
                        if p["spoken"] and _cfg().get("subtitles", True):
                            overlays.append((text_png(p["spoken"], size, zone, "bottom",
                                                      pw / f"sub_{p['line']}.png", "subtitle"),
                                             p["start"], p["end"]))
                vid = pw / "video.mp4"
                if overlays:
                    args = ["-i", str(raw)]
                    chain, last = [], "0:v"
                    for i, (png, a, b) in enumerate(overlays, start=1):
                        args += ["-i", str(png)]
                        tag = f"v{i}"
                        chain.append(f"[{last}][{i}:v]overlay=0:0:enable='between(t,{max(0.0, a):.3f},{b:.3f})'[{tag}]")
                        last = tag
                    ff([*args, "-filter_complex", ";".join(chain), "-map", f"[{last}]", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-crf", str(_cfg().get("crf", 18)), str(vid)], "nakładki tekstu")
                else:
                    shutil.copyfile(raw, vid)

                lufs_target = float((_cfg().get("loudness_lufs") or {}).get(platform, -14))
                mixed = pw / "audio.wav"
                mix(voice, music, total, lufs_target, mixed)
                out_dir = episode_dir(episode_id) / "final" / sid
                out_dir.mkdir(parents=True, exist_ok=True)
                out = out_dir / f"{sid}_{hook}_{platform}.mp4"
                ff(["-i", str(vid), "-i", str(mixed), "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(out)],
                   "eksport")

                lufs = measure_lufs(out)
                sb_errors = [i["message"] for i in board.get("issues") or [] if i["level"] == "error"]
                qc_bad = [k for k, e in ((video.get("boards") or {}).get(sid) or {}).items()
                          if e.get("candidates") and e.get("selected") is not None
                          and not e["candidates"][e["selected"]]["qc"]["pass"]]
                checks = {
                    "hook_le_3s": tl[0]["dur"] <= float(common.rules().get("hook_max_s", 3)) + 0.05,
                    "product_by_3s": not any("Produkt" in m for m in sb_errors),
                    "subtitles": (any(str(png.name).startswith("sub_") for png, _a, _b in overlays)
                                  if _cfg().get("subtitles", True) else True),
                    "cta_last": tl[-1]["type"] == "card",
                    "within_limit": total <= limit + 0.05,
                    "loudness_ok": lufs is not None and abs(lufs - lufs_target) <= 1.5,
                    "disclaimers_on_card": not form["product"].get("disclaimers") or tl[-1]["type"] == "card",
                    "clips_qc": not qc_bad,
                }
                checklist = {"pass": all(checks.values()), "checks": checks, "duration_s": total,
                             "lufs": lufs, "lufs_target": lufs_target, "warnings": card_warn,
                             "clips_with_qc_issues": qc_bad}
                man = manifest(episode_id, sid, hook, platform, tl, out, checklist)
                (out_dir / f"{out.stem}.manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2),
                                                                   encoding="utf-8")
                final["outputs"].append({"script_id": sid, "hook": hook, "platform": platform,
                                         "platform_label": PLATFORMS.get(platform, platform),
                                         "file": f"{sid}/{out.name}", "manifest": f"{sid}/{out.stem}.manifest.json",
                                         "duration_s": total, "checklist": checklist, "approved": False,
                                         "created_at": _now()})
                write_artifact(episode_id, "final", final)
                failed = [k for k, v in checks.items() if not v]
                print(f"[{PHASE}] {out.name}: {total:.1f} s, {lufs if lufs is not None else '?'} LUFS"
                      + (f" | do sprawdzenia: {', '.join(failed)}" if failed else " | checklista OK")
                      + (f" | {'; '.join(card_warn)}" if card_warn else ""), flush=True)
            if not _cfg().get("keep_work", False):
                shutil.rmtree(work, ignore_errors=True)
    final["generated_at"] = _now()
    write_artifact(episode_id, "final", final)
    print(f"[{PHASE}] OK — plików: {len(final['outputs'])}. Obejrzyj i zatwierdź w UI; publikacja ręcznie.",
          flush=True)
    return final


def main() -> None:
    parser = argparse.ArgumentParser(description="K9 — montaż i eksport (tryb Reklamy)")
    parser.add_argument("episode_id")
    parser.add_argument("--only", default=None, help="tylko ten storyboard (script_id, np. c1_en)")
    args = parser.parse_args()
    try:
        run(args.episode_id, args.only)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"[HARD-STOP @ {PHASE}] {exc}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
