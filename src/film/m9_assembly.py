from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.film import media, store

PHASE = "M9"
AUDIO_RATE = 48000


def log(msg: str) -> None:
    print(msg, flush=True)


def stamp(p: Path) -> list:
    st = p.stat()
    return [p.name, st.st_size, st.st_mtime_ns]


def fingerprint(obj) -> str:
    return hashlib.sha1(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def fresh(out: Path, fp: str) -> bool:
    mark = out.with_suffix(".fp")
    return out.is_file() and mark.is_file() and mark.read_text() == fp


def frames_of(shot: dict, fps: int) -> int:
    return max(1, round(float(shot["duration_s"]) * fps))


def upscale_shot(episode_id: str, shot: dict, cfg: dict, acfg: dict, force: bool) -> Path:
    d = store.episode_dir(episode_id)
    src, out = d / store.video_rel(shot["id"]), d / store.upscaled_rel(shot["id"])
    fps, w, h = int(acfg["fps"]), int(acfg["final_width"]), int(acfg["final_height"])
    frames = frames_of(shot, fps)
    fp = fingerprint([stamp(src), frames, fps, w, h, acfg["upscale"], acfg["crf"]])
    if not force and fresh(out, fp):
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    source = src
    if acfg["upscale"] == "seedvr2":
        from src.rolki_wan_audio.w7_seedvr2 import seedvr2_upscale
        source = out.with_suffix(".seedvr2.mp4")
        try:
            seedvr2_upscale(src, source, cfg, tag=f"film_{episode_id[-12:]}_{shot['id']}", log=print)
        except PipelineStopError:
            raise
        except Exception as exc:
            hard_stop(PHASE, "SeedVR2 (ComfyUI)", shot["id"], f"{exc} — czy ComfyUI działa? (albo film_assembly.upscale: lanczos)")
    elif acfg["upscale"] != "lanczos":
        hard_stop(PHASE, "film_assembly.upscale", acfg["upscale"], "dozwolone: seedvr2, lanczos")
    vf = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1,"
          f"tpad=stop_mode=clone:stop_duration=2,format=yuv420p")
    media.ffmpeg(PHASE, ["-i", str(source), "-vf", vf, "-frames:v", str(frames), "-an", "-c:v", "libx264",
                         "-crf", str(acfg["crf"]), "-pix_fmt", "yuv420p", "-video_track_timescale", "16000", str(out)])
    if source != src:
        source.unlink(missing_ok=True)
    out.with_suffix(".fp").write_text(fp)
    return out


def scene_tracks(episode_id: str, scene: dict, fps: int) -> tuple[list[dict], float, list]:
    cfg = load_config()
    lead, vol = float(cfg["film_tts"]["lead_s"]), cfg["film_audio"]
    d = store.episode_dir(episode_id)
    tracks, sig, t = [], [], 0.0
    for sh in scene["shots"]:
        length = frames_of(sh, fps) / fps
        line, nar = d / store.line_rel(sh["id"]), d / store.narration_rel(sh["id"])
        if sh.get("line") and line.is_file():
            tracks.append({"path": line, "start_s": t + lead, "max_s": None, "volume": float(vol["voice_volume"])})
        if sh.get("narration") and nar.is_file():
            tracks.append({"path": nar, "start_s": t + lead, "max_s": None, "volume": float(vol["narrator_volume"])})
        for f in sh.get("fx") or []:
            p = d / store.fx_rel(f["id"])
            if p.is_file():
                tracks.append({"path": p, "start_s": t + float(f["start_s"]), "max_s": float(f["duration_s"]),
                               "volume": float(vol["fx_volume"]), "fade": True})
        sig.append([sh["id"], frames_of(sh, fps)])
        t += length
    music = d / store.music_rel(scene["id"])
    if music.is_file():
        tracks.append({"path": music, "start_s": 0.0, "max_s": t, "volume": float(vol["music_volume"]), "loop": True,
                       "music": True})
    sig += [[stamp(x["path"]), round(x["start_s"], 3), x["max_s"], x["volume"]] for x in tracks]
    return tracks, t, sig


def mix_audio(tracks: list[dict], length: float, dest: Path) -> None:
    fade = float(load_config()["film_audio"]["music_fade_s"])
    args, filters, labels = ["-f", "lavfi", "-t", f"{length:.3f}", "-i", f"anullsrc=r={AUDIO_RATE}:cl=stereo"], [], ["[0:a]"]
    for n, tr in enumerate(tracks, 1):
        if tr.get("loop"):
            args += ["-stream_loop", "-1"]
        args += ["-i", str(tr["path"])]
        chain = [f"aresample={AUDIO_RATE}", "aformat=sample_fmts=fltp:channel_layouts=stereo", f"volume={tr['volume']}"]
        if tr.get("max_s"):
            chain.append(f"atrim=0:{tr['max_s']:.3f}")
        if tr.get("music"):
            f = min(fade, length / 4)
            chain += [f"afade=t=in:st=0:d={f:.2f}", f"afade=t=out:st={max(0.0, length - f):.3f}:d={f:.2f}"]
        elif tr.get("fade") and tr.get("max_s"):
            f = min(0.3, tr["max_s"] / 4)
            chain.append(f"afade=t=out:st={max(0.0, tr['max_s'] - f):.3f}:d={f:.2f}")
        if tr["start_s"] > 0:
            chain.append(f"adelay={int(round(tr['start_s'] * 1000))}:all=1")
        filters.append(f"[{n}:a]{','.join(chain)}[a{n}]")
        labels.append(f"[a{n}]")
    filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first,alimiter=limit=0.95[out]")
    script = dest.with_suffix(".filter.txt")
    script.write_text(";\n".join(filters), encoding="utf-8")
    media.ffmpeg(PHASE, [*args, "-filter_complex_script", str(script), "-map", "[out]", "-t", f"{length:.3f}",
                         "-c:a", "pcm_s16le", "-ar", str(AUDIO_RATE), str(dest)])
    script.unlink(missing_ok=True)


def concat_copy(files: list[Path], dest: Path, extra: list[str]) -> None:
    lst = dest.with_suffix(".list.txt")
    lst.write_text("".join("file '{}'\n".format(str(f).replace("'", "'\\''")) for f in files), encoding="utf-8")
    media.ffmpeg(PHASE, ["-f", "concat", "-safe", "0", "-i", str(lst), *extra, str(dest)])
    lst.unlink(missing_ok=True)


def build_scene(episode_id: str, scene: dict, cfg: dict, acfg: dict, force: bool) -> None:
    d = store.episode_dir(episode_id)
    fps = int(acfg["fps"])
    videos = [upscale_shot(episode_id, sh, cfg, acfg, force) for sh in scene["shots"]]
    tracks, length, sig = scene_tracks(episode_id, scene, fps)
    out, wav = d / store.segment_rel(scene["id"]), (d / store.segment_rel(scene["id"])).with_suffix(".wav")
    fp = fingerprint([[stamp(v) for v in videos], sig, cfg["film_audio"]])
    if not force and fresh(out, fp) and wav.is_file():
        log(f"[{PHASE}] {scene['id']}: segment aktualny")
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    mix_audio(tracks, length, wav)
    silent = out.with_suffix(".video.mp4")
    concat_copy(videos, silent, ["-c", "copy", "-an"])
    media.ffmpeg(PHASE, ["-i", str(silent), "-i", str(wav), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                         "-b:a", "256k", "-shortest", str(out)])
    silent.unlink(missing_ok=True)
    out.with_suffix(".fp").write_text(fp)
    log(f"[{PHASE}] {scene['id']} „{scene['title']}”: {len(videos)} ujęć, {length:.1f} s, ścieżek dźwięku {len(tracks)} "
        f"-> {store.segment_rel(scene['id'])}")


def build_final(episode_id: str, scenes: list[dict]) -> None:
    d = store.episode_dir(episode_id)
    segs = [d / store.segment_rel(sc["id"]) for sc in scenes]
    out = d / store.FINAL_REL
    out.parent.mkdir(parents=True, exist_ok=True)
    video, audio = out.with_suffix(".video.mp4"), out.with_suffix(".audio.wav")
    concat_copy(segs, video, ["-c", "copy", "-an"])
    concat_copy([s.with_suffix(".wav") for s in segs], audio, ["-c:a", "pcm_s16le", "-rf64", "auto"])
    media.ffmpeg(PHASE, ["-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                         "-b:a", "256k", "-movflags", "+faststart", str(out)])
    video.unlink(missing_ok=True)
    audio.unlink(missing_ok=True)
    log(f"[{PHASE}] film: {len(segs)} scen -> {store.FINAL_REL}")


def scene_ready(episode_id: str, scene: dict) -> list[str]:
    d = store.episode_dir(episode_id)
    out = []
    for sh in scene.get("shots") or []:
        if not (d / store.video_rel(sh["id"])).is_file():
            out.append(f"{sh['id']}: brak wideo (M7)")
        elif sh.get("line") and sh.get("speaker") and not (d / store.line_rel(sh["id"])).is_file():
            out.append(f"{sh['id']}: brak nagrania kwestii (M4)")
        elif sh.get("narration") and not (d / store.narration_rel(sh["id"])).is_file():
            out.append(f"{sh['id']}: brak nagrania narracji (M4)")
    return out


def run(episode_id: str, only: list[str], scenes_only: bool, partial: bool, force: bool) -> int:
    cfg = load_config()
    acfg = cfg["film_assembly"]
    data = store.read_scenes(episode_id)
    d = store.episode_dir(episode_id)
    with_shots = [sc for sc in data["scenes"] if sc.get("shots")]
    if not with_shots:
        hard_stop(PHASE, "sceny", None, "brak scen z ujęciami — najpierw M1 i M2")
    selected = [sc for sc in with_shots if not only or sc["id"] in only]
    problems = {sc["id"]: scene_ready(episode_id, sc) for sc in selected}
    blocked = [p for ps in problems.values() for p in ps]
    if blocked and not partial:
        hard_stop(PHASE, "ujęcia", blocked[:12], f"niegotowe do montażu: {len(blocked)} (uruchom brakujące fazy albo użyj --partial)")
    if acfg["upscale"] == "seedvr2":
        from src.reels.r5_motion import zwolnij_ollame
        zwolnij_ollame(cfg["film_llm"]["base_url"], tag=f"[{PHASE}]")
    ready = [sc for sc in selected if not problems[sc["id"]]]
    log(f"[{PHASE}] scen do montażu: {len(ready)}" + (f" (pominięte niegotowe: {len(selected) - len(ready)})" if partial else ""))
    for sc in ready:
        build_scene(episode_id, sc, cfg, acfg, force)
    if scenes_only or only:
        log(f"[{PHASE}] OK (bez filmu końcowego)")
        return 0
    have = [sc for sc in with_shots if (d / store.segment_rel(sc["id"])).is_file()
            and (d / store.segment_rel(sc["id"])).with_suffix(".wav").is_file()]
    if len(have) < len(with_shots) and not partial:
        hard_stop(PHASE, "segmenty scen", [sc["id"] for sc in with_shots if sc not in have][:12],
                  "nie wszystkie sceny mają segment")
    if not have:
        hard_stop(PHASE, "segmenty scen", None, "żadna scena nie jest gotowa")
    build_final(episode_id, have)
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M9: upscale i montaż")
    ap.add_argument("episode_id")
    ap.add_argument("--scene", default="")
    ap.add_argument("--scenes-only", action="store_true")
    ap.add_argument("--partial", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id, [s for s in args.scene.split(",") if s], args.scenes_only, args.partial, args.force))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
