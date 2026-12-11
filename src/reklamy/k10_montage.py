from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import k10_stickers as stk
from src.reklamy import store
from src.reklamy.k6_cast import chosen_script
from src.rolki_wan_audio import w7_assembly as w7

PHASE = "K10"
SECTIONS = ("hook", "narration", "popups", "cta")
SECTION_LABELS = {"hook": "Hook", "narration": "Napisy narracji", "popups": "Pop-upy (hasła)", "cta": "CTA + adres www"}
_SHADOW = {"shadow": False, "shadow_color": "#000000", "shadow_offset": 4, "shadow_blur": 6, "enabled": True}
SECTION_DEFAULTS = {
    "hook": {**w7.SECTION_DEFAULTS["intro"], **_SHADOW, "position": "top", "font_size": 58},
    "narration": {**w7.SECTION_DEFAULTS["subtitles"], **_SHADOW},
    "popups": {**w7.SECTION_DEFAULTS["intro"], **_SHADOW, "position": "center", "font_size": 52},
    "cta": {**w7.SECTION_DEFAULTS["cta"], **_SHADOW, "url_bottom_pct": 0.9},
}


def _cfg() -> dict:
    return load_config().get("reklamy_montage") or {}


def options(data: dict) -> dict:
    c = _cfg()
    base = {"seedvr2": bool(c.get("seedvr2", False)), "black_transition": bool(c.get("black_transition", True)),
            "voice_volume": float(c.get("voice_volume", 1.0)), "music_volume": float(c.get("music_volume", 0.22)),
            "watermark": stk.watermark(None)}
    o = data.get("options") or {}
    base.update({k: v for k, v in o.items() if k != "watermark" and v is not None})
    base["watermark"] = stk.watermark(o.get("watermark"))
    return base


def sections(data: dict) -> dict:
    return {s: {**SECTION_DEFAULTS[s], **{k: v for k, v in (data.get("sections") or {}).get(s, {}).items()
                                           if v not in (None, "")}} for s in SECTIONS}


def default_texts(episode_id: str) -> dict:
    concepts = store.read_concepts(episode_id)
    concept = next((c for c in concepts["concepts"] if c["id"] == concepts["chosen"]), {})
    su = store.read_form(episode_id)["screen_url"]
    scenes = {}
    for sc in chosen_script(episode_id)["scenes"]:
        spoken = sc.get("speech") if sc["kind"] == "s2v" else sc.get("narration")
        scenes[sc["id"]] = {"subtitle": spoken or "", "popup": sc.get("slogan") or ""}
    return {"hook": concept.get("hook", ""), "cta": concept.get("cta", ""),
            "url": su["value"] if su.get("use") else "", "scenes": scenes}


def texts(episode_id: str, data: dict) -> dict:
    t = default_texts(episode_id)
    saved = data.get("texts") or {}
    for k in ("hook", "cta", "url"):
        if saved.get(k) is not None:
            t[k] = saved[k]
    for sid, v in (saved.get("scenes") or {}).items():
        if sid in t["scenes"]:
            t["scenes"][sid].update({k: v[k] for k in ("subtitle", "popup") if v.get(k) is not None})
    return t


def scene_inputs(episode_id: str) -> list[dict]:
    script = chosen_script(episode_id)
    frags = store.fragment_index(episode_id)
    audio = store.read_audio(episode_id)["scenes"]
    video = store.read_video(episode_id)["scenes"]
    out = []
    for sc in script["scenes"]:
        a = (audio.get(sc["id"]) or {}).get("audio") or {}
        voice_s = float(a.get("duration_s") or 0)
        if sc["kind"] == "client_video":
            f = frags.get(sc.get("video"))
            if not f:
                hard_stop(PHASE, "fragment", sc.get("video"), f"{sc['id']}: nie ma tego fragmentu w karcie 2")
            src = {"type": "fragment", "file": f["file"], "start": f["start"], "end": f["end"]}
            length = max(f["duration"], voice_s)
        else:
            v = video.get(sc["id"]) or {}
            if not v.get("file"):
                hard_stop(PHASE, "wideo", sc["id"], "brak wideo sceny — karta 9")
            src = {"type": "generated", "file": v["file"], "created_at": v.get("created_at")}
            length = voice_s if sc["kind"] == "s2v" else max(float(v.get("length_s") or 0), voice_s)
        out.append({"id": sc["id"], "kind": sc["kind"], "src": src, "audio": a.get("file"),
                    "audio_at": a.get("created_at"), "voice_s": voice_s, "length_s": round(length, 3)})
    return out


def render(text: str, width: int, band: int, st: dict):
    from PIL import Image, ImageFilter

    font_path = w7._resolve_font(st.get("font_path", ""))
    size = int(st.get("font_size", 46))
    img = w7.render_text_image(text, width, band, font_path, size, st)
    if not st.get("shadow"):
        return img
    color = st.get("shadow_color") or "#000000"
    ghost = w7.render_text_image(text, width, band, font_path, size,
                                 {**st, "text_color": color, "outline_color": color, "glow": False})
    blur = int(st.get("shadow_blur") or 0)
    if blur:
        ghost = ghost.filter(ImageFilter.GaussianBlur(blur))
    off = int(st.get("shadow_offset") or 0)
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.alpha_composite(ghost, (max(0, off), max(0, off)) if off >= 0 else (0, 0))
    out.alpha_composite(img)
    return out


def _band(st: dict) -> int:
    size = int(st.get("font_size", 46))
    band = int(size * 1.6)
    if st.get("glow"):
        band += 2 * (int(st.get("glow_radius") or 0) or max(4, size // 5))
    if st.get("shadow"):
        band += 2 * (int(st.get("shadow_offset") or 0) + int(st.get("shadow_blur") or 0))
    return band


def strip_url(text: str, url: str) -> str:
    import re

    core = re.sub(r"^(https?://)?(www\.)?", "", url.strip(), flags=re.I).rstrip("/")
    if not core:
        return text.strip()
    out = re.sub(r"(https?://)?(www\.)?" + re.escape(core) + r"/?", "", text, flags=re.I)
    return re.sub(r"\s{2,}", " ", out).strip(" \t-—–:|,")


def overlays(scene: dict, idx: int, count: int, txt: dict, secs: dict, tw: int, th: int, work: Path) -> tuple[list, list]:
    pngs, items = [], []
    L = scene["length_s"]

    def add(name: str, text: str, start: float, end: float, fade: float = 0.0, row: int = 0, st: dict | None = None,
            y: int | None = None):
        st = st or secs[name]
        band = _band(st)
        img = render(text, tw, band, st)
        png = work / f"{scene['id']}_{name}_{len(pngs):03d}.png"
        img.save(png)
        pngs.append(png)
        items.append({"y": y if y is not None else w7.subtitle_rows_y(st, th, band)[row], "start": start,
                      "end": end, "fade": fade})

    def cues(name: str, text: str, span: float):
        for cue in w7.build_cues(text, span, secs[name]):
            add(name, cue["text"], cue["start"], cue["end"], cue["fade"], cue["row"])

    url = txt["url"].strip()
    cta_scene = idx == count - 1 and secs["cta"]["enabled"] and bool(txt["cta"].strip() or url)
    if not cta_scene:
        sub = (txt["scenes"].get(scene["id"]) or {}).get("subtitle", "").strip()
        if secs["narration"]["enabled"] and sub:
            cues("narration", sub, scene["voice_s"] or L)
        pop = (txt["scenes"].get(scene["id"]) or {}).get("popup", "").strip()
        if secs["popups"]["enabled"] and pop:
            cues("popups", pop, L)
    if idx == 0 and secs["hook"]["enabled"] and txt["hook"].strip():
        cues("hook", txt["hook"].strip(), L)
    if cta_scene:
        cta = strip_url(txt["cta"], url) if url else txt["cta"].strip()
        if cta:
            cues("cta", cta, L)
        if url:
            st = {**secs["cta"], "font_size": int(secs["cta"].get("url_font_size", 40)), "rotation": 0}
            add("cta", url, 0.0, L, st=st, y=int(th * float(secs["cta"].get("url_bottom_pct", 0.82))))
    return pngs, items


FIT_VERSION = "cover2"
FRAMING_DEFAULT = {"zoom": 1.0, "x": 0.0, "y": 0.0, "rotation": 0.0}


def framing(data: dict, scene_id: str) -> dict:
    saved = (data.get("framing") or {}).get(scene_id) or {}
    return {k: float(saved.get(k) if saved.get(k) is not None else v) for k, v in FRAMING_DEFAULT.items()}


def fit_vf(tw: int, th: int, fr: dict | None = None) -> str:
    fr = {**FRAMING_DEFAULT, **(fr or {})}
    z = min(4.0, max(0.25, float(fr["zoom"])))
    px, py = (min(1.0, max(-1.0, float(fr[k]))) for k in ("x", "y"))
    zw, zh = int(round(tw * z / 2)) * 2, int(round(th * z / 2)) * 2
    vf = (f"scale=trunc(iw*sar/2)*2:ih,setsar=1,"
          f"scale={zw}:{zh}:flags=lanczos:force_original_aspect_ratio=increase:force_divisible_by=2")
    if float(fr["rotation"]):
        vf += f",rotate={float(fr['rotation']):.2f}*PI/180:ow=iw:oh=ih:c=black"
    vf += (f",pad=w='max(iw,{tw})':h='max(ih,{th})':x='(ow-iw)/2':y='(oh-ih)/2':color=black"
           f",crop={tw}:{th}:x='(iw-{tw})*{(1 + px) / 2:.4f}':y='(ih-{th})*{(1 + py) / 2:.4f}'")
    return vf


def ordered(scenes: list[dict], saved: list | None) -> list[dict]:
    by = {sc["id"]: sc for sc in scenes}
    ids = [i for i in dict.fromkeys(saved or []) if i in by]
    return [by[i] for i in ids] + [sc for sc in scenes if sc["id"] not in ids]


def scenes_framed(episode_id: str, data: dict) -> list[dict]:
    return [{**sc, "framing": framing(data, sc["id"]), "stickers": stk.scene_stickers(data, sc["id"])}
            for sc in ordered(scene_inputs(episode_id), data.get("order"))]


def _fingerprint(scene: dict, idx: int, count: int, txt: dict, secs: dict, opts: dict, res: list) -> str:
    raw = json.dumps([scene, idx == 0, idx == count - 1, txt["scenes"].get(scene["id"]), txt["hook"] if idx == 0 else "",
                      [txt["cta"], txt["url"]] if idx == count - 1 else "", secs, opts["seedvr2"] if scene["kind"] != "client_video" else False,
                      res, FIT_VERSION], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _final_sig(fps_: list[str], opts: dict, music: dict | None, logo: str | None) -> str:
    raw = json.dumps([fps_, opts, (music or {}).get("file"), logo], sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _logo(episode_id: str, opts: dict) -> str | None:
    wm = opts["watermark"]
    return stk.watermark_file(episode_id, wm) if wm.get("enabled") else None


def view(episode_id: str) -> dict:
    data = store.read_montage(episode_id)
    secs, opts, txt = sections(data), options(data), texts(episode_id, data)
    res = list(_cfg().get("final_resolution") or [720, 1280])
    scenes = scenes_framed(episode_id, data)
    fps_ = [_fingerprint(s, i, len(scenes), txt, secs, opts, res) for i, s in enumerate(scenes)]
    final = data.get("final")
    music = store.read_audio(episode_id).get("music")
    current = bool(final and final.get("sig") == _final_sig(fps_, opts, music, _logo(episode_id, opts))
                   and (store.episode_dir(episode_id) / final["file"]).is_file())
    return {"sections": secs, "section_labels": SECTION_LABELS, "styles": w7.STYLES, "options": opts, "texts": txt,
            "scenes": [{"id": s["id"], "kind": s["kind"], "length_s": s["length_s"], "framing": s["framing"],
                        "stickers": s["stickers"]} for s in scenes],
            "final": final, "final_current": current, "logo": (store.read_form(episode_id).get("logo") or {}).get("file"), "resolution": res,
            "assets": stk.assets(data), "anim_in": stk.ANIM_IN, "anim_out": stk.ANIM_OUT, "loops": stk.LOOPS,
            "max_stickers": stk.MAX_PER_SCENE,
            "music": music}


def check_ready(episode_id: str) -> None:
    if not view(episode_id)["final_current"]:
        raise ValueError("brak aktualnej reklamy — uruchom montaż")


def save(episode_id: str, sections_in: dict | None, texts_in: dict | None, options_in: dict | None,
         framing_in: dict | None = None, order_in: list | None = None, stickers_in: dict | None = None) -> dict:
    data = store.read_montage(episode_id)
    if sections_in is not None:
        data["sections"] = {s: dict(sections_in.get(s) or {}) for s in SECTIONS}
    if texts_in is not None:
        data["texts"] = texts_in
    if options_in is not None:
        data["options"] = options_in
    if stickers_in is not None:
        data["stickers"] = {sid: [stk.sticker(x) for x in (lst or [])[:stk.MAX_PER_SCENE]]
                            for sid, lst in stickers_in.items()}
    if order_in is not None:
        data["order"] = [str(i) for i in order_in]
    if framing_in is not None:
        data["framing"] = {sid: {k: fr.get(k) for k in FRAMING_DEFAULT} for sid, fr in framing_in.items()}
    store.write_montage(episode_id, data)
    store.clear_approvals_from(episode_id, "k10")
    return view(episode_id)


def preview_png(episode_id: str, section: str, style: dict, text: str | None) -> bytes:
    if section not in SECTIONS:
        raise ValueError(f"nieznana sekcja: {section}")
    data = store.read_montage(episode_id)
    st = {**sections(data)[section], **{k: v for k, v in (style or {}).items() if v not in (None, "")}}
    tw, th = (_cfg().get("final_resolution") or [720, 1280])
    scenes = scenes_framed(episode_id, data)
    sc = scenes[-1] if section == "cta" else scenes[0]
    txt = texts(episode_id, data)
    full = text or {"hook": txt["hook"], "cta": txt["cta"],
                    "popups": next((v["popup"] for v in txt["scenes"].values() if v["popup"]), "Hasło"),
                    "narration": next((v["subtitle"] for v in txt["scenes"].values() if v["subtitle"]), "Przykładowe napisy")}[section]
    cues = w7.build_cues(full or "—", 3.0, st)
    sample = cues[0]["text"] if cues else full
    frame = _frame(episode_id, sc, tw, th)
    band = _band(st)
    frame.alpha_composite(render(sample or "—", tw, band, st), (0, max(0, min(th - band, w7.subtitle_rows_y(st, th, band)[0]))))
    if section == "cta" and txt["url"]:
        u = {**st, "font_size": int(st.get("url_font_size", 40)), "rotation": 0}
        ub = _band(u)
        frame.alpha_composite(render(txt["url"], tw, ub, u), (0, min(th - ub, int(th * float(st.get("url_bottom_pct", 0.82))))))
    buf = io.BytesIO()
    frame.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def _frame(episode_id: str, sc: dict, tw: int, th: int):
    from PIL import Image

    d = store.episode_dir(episode_id)
    t = float(sc["src"].get("start", 0)) + 0.5
    proc = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}",
                           "-i", str(d / sc["src"]["file"]), "-frames:v", "1", "-vf",
                           fit_vf(tw, th, sc.get("framing")),
                           "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        return Image.new("RGBA", (tw, th), (40, 40, 40, 255))
    return Image.open(io.BytesIO(proc.stdout)).convert("RGBA")


def preview_frame_png(episode_id: str, scene_id: str, fr: dict | None) -> bytes:
    data = store.read_montage(episode_id)
    sc = next((s for s in scenes_framed(episode_id, data) if s["id"] == scene_id), None)
    if sc is None:
        raise ValueError(f"nieznana scena: {scene_id}")
    if fr:
        sc["framing"] = {**sc["framing"], **{k: v for k, v in fr.items() if k in FRAMING_DEFAULT and v is not None}}
    tw, th = (_cfg().get("final_resolution") or [720, 1280])
    buf = io.BytesIO()
    _frame(episode_id, sc, tw, th).convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def preview_watermark_png(episode_id: str, wm_in: dict | None) -> bytes:
    data = store.read_montage(episode_id)
    wm = stk.watermark({**(options(data)["watermark"]), **(wm_in or {})})
    tw, th = (_cfg().get("final_resolution") or [720, 1280])
    frame = _frame(episode_id, scenes_framed(episode_id, data)[0], tw, th)
    f = stk.watermark_file(episode_id, wm)
    if f:
        stk.draw_watermark(frame, stk.load(episode_id, f), wm)
    buf = io.BytesIO()
    frame.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def preview_sticker_png(episode_id: str, scene_id: str, stickers_in: list | None, t: float | None) -> bytes:
    data = store.read_montage(episode_id)
    sc = next((s for s in scenes_framed(episode_id, data) if s["id"] == scene_id), None)
    if sc is None:
        raise ValueError(f"nieznana scena: {scene_id}")
    tw, th = (_cfg().get("final_resolution") or [720, 1280])
    frame = _frame(episode_id, sc, tw, th)
    lst = [stk.sticker(x) for x in (stickers_in if stickers_in is not None else sc["stickers"])[:stk.MAX_PER_SCENE]]
    for st in lst:
        if st:
            if t is None:
                st = {**st, "loop": "none"}
            stk.draw(frame, stk.load(episode_id, st["file"]), st,
                     t if t is not None else stk.rest_time(st, sc["length_s"]), sc["length_s"])
    buf = io.BytesIO()
    frame.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def build_segment(episode_id: str, scene: dict, idx: int, count: int, txt: dict, secs: dict, opts: dict,
                  tw: int, th: int, fps: int, work: Path, dest: Path, log) -> None:
    from src.phases import f7_assembly as engine

    d = store.episode_dir(episode_id)
    sid, L = scene["id"], scene["length_s"]
    src = work / f"{sid}_src.mp4"
    if scene["src"]["type"] == "fragment":
        a, b = scene["src"]["start"], scene["src"]["end"]
        engine._run_ffmpeg(["-ss", f"{a:.3f}", "-i", str(d / scene["src"]["file"]), "-t", f"{b - a:.3f}", "-an",
                            "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(src)], what=f"fragment {sid}")
    else:
        src = d / scene["src"]["file"]
        if opts["seedvr2"]:
            from src.rolki_wan_audio.w7_seedvr2 import seedvr2_upscale
            enhanced = work / f"{sid}_seedvr2.mp4"
            seedvr2_upscale(src, enhanced, load_config(), tag=f"reklama_{sid}", log=log)
            src = enhanced
    scaled = work / f"{sid}_scaled.mp4"
    engine._run_ffmpeg(["-i", str(src), "-vf",
                        f"fps={fps},{fit_vf(tw, th, scene.get('framing'))},setsar=1,settb=AVTB,format=yuv420p",
                        "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-an", str(scaled)],
                       what=f"kadrowanie {sid}")
    if any(scene.get("stickers") or []):
        stickered = work / f"{sid}_stk.mp4"
        stk.burn(episode_id, scaled, stickered, scene["stickers"], L, fps, tw, th, work, engine._run_ffmpeg, sid)
        scaled = stickered
    pngs, items = overlays(scene, idx, count, txt, secs, tw, th, work)
    subtitled = work / f"{sid}_sub.mp4"
    w7.burn_overlays(scaled, subtitled, pngs, items, engine._run_ffmpeg)
    voice = work / f"{sid}_voice.wav"
    if scene["audio"]:
        engine._run_ffmpeg(["-i", str(d / scene["audio"]), "-af", f"apad=whole_dur={L:.3f}", "-ar", "48000", "-ac", "2",
                            "-t", f"{L:.3f}", str(voice)], what=f"audio {sid}")
    else:
        engine._run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{L:.3f}", str(voice)],
                           what=f"cisza {sid}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    engine.mux_audio_fit(subtitled, voice, L, dest)
    log(f"  segment {sid}: {L:.2f} s, napisów {len(pngs)}")


def final_mix(episode_id: str, assembled: Path, total: float, opts: dict, music: dict | None, logo: str | None,
              tw: int, dest: Path) -> None:
    from src.phases import f7_assembly as engine

    d = store.episode_dir(episode_id)
    args = ["-i", str(assembled)]
    vf, af, n = None, None, 1
    if logo:
        from PIL import Image

        th = int((_cfg().get("final_resolution") or [720, 1280])[1])
        layer = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        stk.draw_watermark(layer, stk.load(episode_id, logo), opts["watermark"])
        png = dest.parent / "work" / "watermark.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        layer.save(png)
        args += ["-i", str(png)]
        vf = f"[0:v][{n}:v]overlay=0:0:format=auto[vout]"
        n += 1
    fade = float(_cfg().get("music_fade_out_s", 1.5))
    if music:
        args += ["-stream_loop", "-1", "-i", str(d / music["file"])]
        af = (f"[0:a]volume={opts['voice_volume']:.3f}[vo];"
              f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total:.3f},"
              f"volume={opts['music_volume']:.3f},afade=t=out:st={max(0.0, total - fade):.3f}:d={fade:.3f}[mu];"
              f"[vo][mu]amix=inputs=2:duration=first:normalize=0[aout]")
    else:
        af = f"[0:a]volume={opts['voice_volume']:.3f}[aout]"
    graph = ";".join(x for x in (vf, af) if x)
    args += ["-filter_complex", graph, "-map", "[vout]" if vf else "0:v", "-map", "[aout]"]
    args += (["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"] if vf else ["-c:v", "copy"])
    args += ["-c:a", "aac", "-b:a", "256k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(dest)]
    engine._run_ffmpeg(args, what=f"muzyka / znak wodny -> {dest.name}")


def run(episode_id: str) -> int:
    from src.phases import f7_assembly as engine

    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k9"):
        hard_stop(PHASE, "karta 9", None, "najpierw zatwierdź kartę 9 (Wideo)")
    data = store.read_montage(episode_id)
    data["request"] = None
    store.write_montage(episode_id, data)
    log = lambda msg, **kw: print(msg, flush=True)
    secs, opts, txt = sections(data), options(data), texts(episode_id, data)
    cfg = _cfg()
    tw, th = (int(v) for v in (cfg.get("final_resolution") or [720, 1280]))
    if th <= tw:
        hard_stop(PHASE, "reklamy_montage.final_resolution", f"{tw}x{th}", "reklama pionowa — wysokość > szerokość")
    fps = int((load_config().get("wan_audio_video") or {}).get("fps") or load_config()["video_gen"]["fps"])
    scenes = scenes_framed(episode_id, data)
    if not scenes:
        hard_stop(PHASE, "scenariusz", None, "brak scen")
    d = store.episode_dir(episode_id)
    work = d / "montage" / "work"
    work.mkdir(parents=True, exist_ok=True)
    log(f"montaż: {len(scenes)} scen, {tw}x{th} @ {fps} fps, SeedVR2 {'tak' if opts['seedvr2'] else 'nie'}, "
        f"czarne przejście {'tak' if opts['black_transition'] else 'nie'}")
    res = [tw, th]
    fps_, segs = [], []
    for i, sc in enumerate(scenes):
        fp = _fingerprint(sc, i, len(scenes), txt, secs, opts, res)
        fps_.append(fp)
        seg = d / "montage" / "segments" / f"{sc['id']}.mp4"
        if seg.is_file() and (data["segments"].get(sc["id"]) or {}).get("fp") == fp:
            log(f"  segment {sc['id']}: bez zmian, pomijam")
        else:
            build_segment(episode_id, sc, i, len(scenes), txt, secs, opts, tw, th, fps, work, seg, log)
            data["segments"][sc["id"]] = {"fp": fp, "at": store.now()}
            store.write_montage(episode_id, data)
        segs.append(seg)
    fade, hold = float(cfg.get("scene_fade_s", 0.15)), float(cfg.get("scene_black_hold_s", 0.2))
    durations = [s["length_s"] for s in scenes]
    assembled = work / "assembled.mp4"
    engine.assemble_segments_black_gap(segs, durations, assembled, fps, (tw, th), fade, hold,
                                       skip_black_hold=not opts["black_transition"])
    total = sum(durations) + ((len(segs) - 1) * hold if opts["black_transition"] else 0.0)
    music = store.read_audio(episode_id).get("music")
    logo = _logo(episode_id, opts)
    stamp = store.now().replace(":", "")
    dest = d / "montage" / f"reklama_{stamp}.mp4"
    final_mix(episode_id, assembled, total, opts, music, logo, tw, dest)
    data = store.read_montage(episode_id)
    data["final"] = {"file": str(dest.relative_to(d)).replace("\\", "/"), "duration_s": round(total, 2),
                     "sig": _final_sig(fps_, opts, music, logo), "created_at": store.now()}
    store.write_montage(episode_id, data)
    store.clear_approvals_from(episode_id, "k10")
    log(f"GOTOWE -> {data['final']['file']} (~{total:.1f} s)")
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 10: Montaż")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except (PipelineStopError, RuntimeError) as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
