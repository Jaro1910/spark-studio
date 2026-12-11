from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.project_paths import PodcastPaths, existing_podcast_paths

import imageio_ffmpeg


def _ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run_ffmpeg(args: list[str], what: str) -> None:
    proc = subprocess.run([_ffmpeg(), "-y", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-1800:]
        raise RuntimeError(
            f"ffmpeg ({what}) zakończył się kodem {proc.returncode}.\n"
            f"Ostatnie linie stderr:\n{tail}"
        )


def build_dialog_order(turns: list[dict], require_fragments: bool = True) -> list[dict]:
    order: list[dict] = []
    for idx, turn in enumerate(turns, start=1):
        speaker = turn.get("speaker")
        if speaker not in ("A", "B"):
            hard_stop(
                phase="F7",
                field=f"scenario.turns[{idx - 1}].speaker",
                value=speaker,
                reason="speaker musi być 'A' albo 'B' (kolejność dialogu)",
            )
        n_fragments = len(turn.get("motion_prompts", []))
        if require_fragments and n_fragments < 1:
            hard_stop(
                phase="F7",
                field=f"scenario.turns[{idx - 1}].motion_prompts",
                value=n_fragments,
                reason="tura nie ma żadnego fragmentu — F4 nie wygenerowało motion_prompts?",
            )
        order.append({"turn_index": idx, "speaker": speaker, "n_fragments": n_fragments})
    return order


def build_scene_order(scenes: list[dict], require_fragments: bool = True) -> list[dict]:
    order: list[dict] = []
    for scene in sorted(scenes, key=lambda s: s["scene_index"]):
        idx = scene["scene_index"]
        n_fragments = len(scene.get("subscenes", []))
        if require_fragments and n_fragments < 1:
            hard_stop(
                phase="F7",
                field=f"scenes[scene_index={idx}].subscenes",
                value=n_fragments,
                reason="scena nie ma żadnego pod-fragmentu — F4-split nie zostało wykonane?",
            )
        order.append({"scene_index": idx, "n_fragments": n_fragments})
    return order


def _turn_clip_paths(paths: PodcastPaths, turn: dict) -> list[Path]:
    return [
        paths.clip_mp4(turn["turn_index"], turn["speaker"], k)
        for k in range(turn["n_fragments"])
    ]


def _audio_duration(paths: PodcastPaths, turn: dict) -> float:
    meta_path = paths.audio_meta_json(turn["turn_index"], turn["speaker"])
    if not meta_path.exists():
        hard_stop(
            phase="F7",
            field="audio/*_meta.json",
            value=str(meta_path),
            reason="brak meta audio — czy F3 zakończyło się dla tej tury?",
        )
    with meta_path.open("r", encoding="utf-8") as f:
        meta = json.load(f)
    return float(meta["duration_s"])


def concat_fragments(clip_paths: list[Path], out_path: Path, fps: int) -> None:
    missing = [p for p in clip_paths if not p.exists()]
    if missing:
        hard_stop(
            phase="F7",
            field="clips/*.mp4",
            value=", ".join(p.name for p in missing),
            reason="brak klipów fragmentów — czy F6 zakończyło tę turę?",
        )

    list_file = out_path.with_name(out_path.stem + "_concat.txt")
    list_file.write_text(
        "".join(f"file '{p.as_posix()}'\n" for p in clip_paths),
        encoding="utf-8",
    )
    try:
        _run_ffmpeg(
            [
                "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-vf", f"fps={fps},settb=AVTB,format=yuv420p",
                "-c:v", "libx264", "-crf", "18", "-preset", "medium",
                "-pix_fmt", "yuv420p", "-an",
                str(out_path),
            ],
            what=f"concat fragmentów -> {out_path.name}",
        )
    finally:
        list_file.unlink(missing_ok=True)


def _load_upscale_model(model_path: str, device: str):
    from spandrel import ModelLoader

    path = Path(model_path)
    if not path.exists():
        hard_stop(
            phase="F7",
            field="assembly.upscale_model_path",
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
            y = torch.nn.functional.interpolate(
                y, size=(th, tw), mode="bicubic", antialias=True
            ).clamp(0, 1)
            out = (y[0].permute(1, 2, 0) * 255).round().byte().cpu().numpy()
            writer.send(np.ascontiguousarray(out))
            n += 1
            if n % 160 == 0:
                log(f"    upscale: {n} klatek...", flush=True)
    writer.close()


class FaceRestorer:

    def __init__(self, model_path: str, device: str, only_center: bool = False,
                 log=print) -> None:
        from spandrel import ModelLoader
        from facexlib.utils.face_restoration_helper import FaceRestoreHelper

        path = Path(model_path)
        if not path.exists():
            hard_stop(
                phase="F7",
                field="assembly.face_restore_model_path",
                value=model_path,
                reason="plik modelu GFPGAN nie istnieje (.pth)",
            )
        self.device = device
        self.only_center = only_center
        self.log = log
        self.model = ModelLoader().load_from_file(str(path)).eval().to(device)
        self.helper = FaceRestoreHelper(
            upscale_factor=1,
            face_size=512,
            crop_ratio=(1, 1),
            det_model="retinaface_resnet50",
            save_ext="png",
            use_parse=True,
            device=device,
        )

    def _restore_crop(self, cropped_bgr):
        import cv2
        import torch

        rgb = cv2.cvtColor(cropped_bgr, cv2.COLOR_BGR2RGB)
        x = (
            torch.from_numpy(rgb).to(self.device)
            .permute(2, 0, 1).float().div(255).unsqueeze(0)
        )
        with torch.no_grad():
            y = self.model(x).clamp(0, 1)
        out = (y[0].permute(1, 2, 0) * 255).round().byte().cpu().numpy()
        return cv2.cvtColor(out, cv2.COLOR_RGB2BGR)

    def restore_frame(self, frame_rgb):
        import cv2

        h = self.helper
        h.clean_all()
        bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
        h.read_image(bgr)
        n_faces = h.get_face_landmarks_5(
            only_center_face=self.only_center, resize=640, eye_dist_threshold=5
        )
        if n_faces == 0:
            return frame_rgb
        h.align_warp_face()
        for cropped in h.cropped_faces:
            restored = self._restore_crop(cropped)
            h.add_restored_face(restored)
        h.get_inverse_affine(None)
        pasted_bgr = h.paste_faces_to_input_image()
        return cv2.cvtColor(pasted_bgr, cv2.COLOR_BGR2RGB)

    def restore_video(self, src: Path, dst: Path, fps: float | None = None,
                      log=print) -> None:
        import numpy as np
        import imageio.v3 as iio

        meta = iio.immeta(str(src), plugin="pyav")
        f = float(fps if fps is not None else meta.get("fps", 16))
        first = next(iio.imiter(str(src), plugin="pyav"))
        th, tw = first.shape[:2]

        writer = imageio_ffmpeg.write_frames(
            str(dst), size=(tw, th), fps=f, codec="libx264",
            output_params=["-crf", "18", "-preset", "medium"],
        )
        writer.send(None)
        n = 0
        for frame in iio.imiter(str(src), plugin="pyav"):
            out = self.restore_frame(frame)
            writer.send(np.ascontiguousarray(out))
            n += 1
            if n % 80 == 0:
                log(f"    face-restore: {n} klatek...", flush=True)
        writer.close()


def mux_audio_fit(video: Path, audio: Path, audio_dur: float, out_path: Path) -> None:
    if not audio.exists():
        hard_stop(
            phase="F7",
            field="audio/*.wav",
            value=str(audio),
            reason="brak pliku audio tury — czy F3 zakończyło się?",
        )
    _run_ffmpeg(
        [
            "-i", str(video), "-i", str(audio),
            "-filter_complex", "[0:v]tpad=stop_mode=clone:stop_duration=3600[v]",
            "-map", "[v]", "-map", "1:a",
            "-t", f"{audio_dur:.3f}",
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k",
            str(out_path),
        ],
        what=f"mux audio -> {out_path.name}",
    )


def upscale_stage(model, silent: Path, work_dir: Path, tag: str,
                  target_res: tuple[int, int], device: str,
                  seedvr2_cfg: dict | None = None, log=print) -> Path:
    upscaled = work_dir / f"{tag}_up.mp4"
    if seedvr2_cfg is None:
        upscale_video(model, silent, upscaled, target_res, device, log=log)
        return upscaled

    from src.rolki_wan_audio.w7_seedvr2 import seedvr2_upscale
    enhanced = work_dir / f"{tag}_seedvr2.mp4"
    seedvr2_upscale(silent, enhanced, seedvr2_cfg, tag=f"f7_{tag}", log=log)
    tw, th = target_res
    _run_ffmpeg(
        ["-i", str(enhanced), "-vf",
         f"scale={tw}:{th}:flags=lanczos:force_original_aspect_ratio=decrease,"
         f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,format=yuv420p",
         "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-an",
         str(upscaled)],
        what=f"skalowanie po SeedVR2 -> {upscaled.name}",
    )
    return upscaled


def build_turn_segment(paths: PodcastPaths, turn: dict, model, work_dir: Path,
                       fps: int, target_res: tuple[int, int], device: str,
                       restorer: "FaceRestorer | None" = None, log=print,
                       seedvr2_cfg: dict | None = None) -> Path:
    tag = f"{turn['turn_index']}{turn['speaker']}"
    log(f"  [F7] segment {tag}: {turn['n_fragments']} fragm. -> {target_res[0]}x{target_res[1]}", flush=True)

    silent = work_dir / f"{tag}_silent.mp4"
    concat_fragments(_turn_clip_paths(paths, turn), silent, fps)

    upscaled = upscale_stage(model, silent, work_dir, tag, target_res, device,
                             seedvr2_cfg=seedvr2_cfg, log=log)

    muxed_src = upscaled
    if restorer is not None:
        log(f"  [F7] segment {tag}: naprawa twarzy (GFPGAN)...", flush=True)
        restored = work_dir / f"{tag}_face.mp4"
        restorer.restore_video(upscaled, restored, fps=fps, log=log)
        muxed_src = restored

    audio_dur = _audio_duration(paths, turn)
    seg = work_dir / f"{tag}_seg.mp4"
    mux_audio_fit(muxed_src, paths.audio_wav(turn["turn_index"], turn["speaker"]), audio_dur, seg)
    return seg


def _scene_clip_paths(paths: PodcastPaths, scene: dict) -> list[Path]:
    return [
        paths.scene_clip_mp4(scene["scene_index"], k)
        for k in range(scene["n_fragments"])
    ]


def _scene_audio_duration(paths: PodcastPaths, scene: dict) -> float:
    meta_path = paths.scene_audio_meta_json(scene["scene_index"])
    if not meta_path.exists():
        hard_stop(
            phase="F7",
            field="audio/scene_*_meta.json",
            value=str(meta_path),
            reason="brak meta audio — czy F3n zakończyło się dla tej sceny?",
        )
    with meta_path.open("r", encoding="utf-8") as f:
        meta = json.load(f)
    return float(meta["duration_s"])


def build_scene_segment(paths: PodcastPaths, scene: dict, model, work_dir: Path,
                        fps: int, target_res: tuple[int, int], device: str,
                        restorer: "FaceRestorer | None" = None, log=print,
                        seedvr2_cfg: dict | None = None) -> Path:
    tag = f"scene_{scene['scene_index']:04d}"
    log(f"  [F7n] segment {tag}: {scene['n_fragments']} fragm. -> {target_res[0]}x{target_res[1]}", flush=True)

    silent = work_dir / f"{tag}_silent.mp4"
    concat_fragments(_scene_clip_paths(paths, scene), silent, fps)

    upscaled = upscale_stage(model, silent, work_dir, tag, target_res, device,
                             seedvr2_cfg=seedvr2_cfg, log=log)

    muxed_src = upscaled
    if restorer is not None:
        log(f"  [F7n] segment {tag}: naprawa twarzy (GFPGAN)...", flush=True)
        restored = work_dir / f"{tag}_face.mp4"
        restorer.restore_video(upscaled, restored, fps=fps, log=log)
        muxed_src = restored

    audio_dur = _scene_audio_duration(paths, scene)
    seg = work_dir / f"{tag}_seg.mp4"
    mux_audio_fit(muxed_src, paths.scene_audio_wav(scene["scene_index"]), audio_dur, seg)
    return seg


def _static_image_for(paths: PodcastPaths, turn: dict, source: str) -> Path:
    if source == "per_speaker":
        return paths.char_a_png if turn["speaker"] == "A" else paths.char_b_png
    return paths.char_studio_png


def build_static_segment(paths: PodcastPaths, turn: dict, work_dir: Path,
                         fps: int, target_res: tuple[int, int],
                         image_path: Path, log=print) -> Path:
    tag = f"{turn['turn_index']}{turn['speaker']}"
    if not image_path.exists():
        hard_stop(
            phase="F7",
            field="keyframes/*.png",
            value=str(image_path),
            reason="brak keyframe'a do trybu statycznego — czy F2 zakończyło się?",
        )

    audio_path = paths.audio_wav(turn["turn_index"], turn["speaker"])
    if not audio_path.exists():
        hard_stop(
            phase="F7",
            field="audio/*.wav",
            value=str(audio_path),
            reason="brak pliku audio tury — czy F3 zakończyło się?",
        )

    audio_dur = _audio_duration(paths, turn)
    tw, th = target_res
    log(f"  [F7] segment {tag} (statyczny {image_path.name}): {audio_dur:.2f}s -> {tw}x{th}", flush=True)

    seg = work_dir / f"{tag}_seg.mp4"
    _run_ffmpeg(
        [
            "-loop", "1", "-framerate", str(fps), "-i", str(image_path),
            "-i", str(audio_path),
            "-t", f"{audio_dur:.3f}",
            "-vf", f"scale={tw}:{th}:flags=lanczos,settb=AVTB,format=yuv420p",
            "-r", str(fps),
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k",
            str(seg),
        ],
        what=f"statyczny segment -> {seg.name}",
    )
    return seg


def _seg_duration(path: Path) -> float:
    import imageio.v3 as iio
    return float(iio.immeta(str(path), plugin="pyav")["duration"])


def assemble_segments(segments: list[Path], durations: list[float],
                      out_path: Path, crossfade_s: float, log=print) -> None:
    if len(segments) == 1:
        import shutil
        shutil.copy(segments[0], out_path)
        return

    if crossfade_s <= 0:
        list_file = out_path.with_name(out_path.stem + "_segs.txt")
        list_file.write_text(
            "".join(f"file '{p.as_posix()}'\n" for p in segments),
            encoding="utf-8",
        )
        try:
            _run_ffmpeg(
                ["-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(out_path)],
                what="concat segmentów (twarde cięcia)",
            )
        finally:
            list_file.unlink(missing_ok=True)
        return

    fade = crossfade_s
    bad = [(segments[i].name, durations[i]) for i in range(len(segments)) if durations[i] <= fade + 0.05]
    if bad:
        msg = ", ".join(f"{n} ({d:.2f}s)" for n, d in bad)
        raise RuntimeError(
            f"Segmenty krótsze/równe czasowi przejścia ({fade}s) — xfade ich nie złączy:\n  {msg}"
        )

    inputs: list[str] = []
    for seg in segments:
        inputs += ["-i", str(seg)]

    pre = []
    for i in range(len(segments)):
        pre.append(f"[{i}:v]settb=AVTB,format=yuv420p[nv{i}]")

    vparts, vprev, offset = [], "[nv0]", 0.0
    for i in range(1, len(segments)):
        offset += durations[i - 1] - fade
        label = f"[vx{i}]" if i < len(segments) - 1 else "[vout]"
        vparts.append(
            f"{vprev}[nv{i}]xfade=transition=fade:duration={fade}:offset={offset:.3f}{label}"
        )
        vprev = label

    aparts, aprev = [], "[0:a]"
    for i in range(1, len(segments)):
        label = f"[ax{i}]" if i < len(segments) - 1 else "[aout]"
        aparts.append(f"{aprev}[{i}:a]acrossfade=d={fade}{label}")
        aprev = label

    graph = ";".join(pre + vparts + aparts)
    total = sum(durations) - (len(segments) - 1) * fade
    log(f"  [F7] montaż: {len(segments)} segm., {len(segments) - 1} przejść po {fade}s, ~{total:.0f}s", flush=True)
    _run_ffmpeg(
        [
            *inputs, "-filter_complex", graph,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k",
            str(out_path),
        ],
        what="montaż xfade+acrossfade",
    )


def assemble_segments_black_gap(segments: list[Path], durations: list[float],
                                out_path: Path, fps: int,
                                target_res: tuple[int, int],
                                fade_s: float, black_hold_s: float,
                                skip_black_hold: bool = False,
                                log=print) -> None:
    if len(segments) == 1:
        import shutil
        shutil.copy(segments[0], out_path)
        return

    n = len(segments)
    w, h = target_res

    if not skip_black_hold:
        bad = [(segments[i].name, durations[i]) for i in range(n) if durations[i] <= fade_s * 2 + 0.05]
        if bad:
            msg = ", ".join(f"{nm} ({d:.2f}s)" for nm, d in bad)
            raise RuntimeError(
                f"Segmenty krótsze niż 2x czas fade ({fade_s}s) — przejścia by się nałożyły:\n  {msg}"
            )

    inputs: list[str] = []
    for seg in segments:
        inputs += ["-i", str(seg)]

    parts: list[str] = []
    afmt = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"

    for i in range(n):
        vf = [f"[{i}:v]settb=AVTB", f"fps={fps}", "format=yuv420p"]
        af = [f"[{i}:a]{afmt}"]
        if not skip_black_hold:
            if i > 0:
                vf.append(f"fade=t=in:st=0:d={fade_s:.3f}")
            if i < n - 1:
                st = max(durations[i] - fade_s, 0.0)
                vf.append(f"fade=t=out:st={st:.3f}:d={fade_s:.3f}")
        parts.append(",".join(vf) + f"[v{i}]")
        parts.append(",".join(af) + f"[a{i}]")

    if skip_black_hold:
        concat_in = "".join(f"[v{i}][a{i}]" for i in range(n))
        total_units = n
        total = sum(durations)
        log(f"  [F7n] montaż: {n} scen, {n - 1} twardych cięć (bez fade, bez czerni), ~{total:.0f}s", flush=True)
    else:
        k = n - 1
        inputs += ["-f", "lavfi", "-t", f"{black_hold_s:.3f}",
                   "-i", f"color=black:s={w}x{h}:r={fps}"]
        inputs += ["-f", "lavfi", "-t", f"{black_hold_s:.3f}",
                   "-i", "anullsrc=r=48000:cl=stereo"]
        black_v_idx, black_a_idx = n, n + 1

        gv = "".join(f"[gv{j}]" for j in range(k))
        ga = "".join(f"[ga{j}]" for j in range(k))
        parts.append(f"[{black_v_idx}:v]settb=AVTB,fps={fps},format=yuv420p,split={k}{gv}")
        parts.append(f"[{black_a_idx}:a]{afmt},asplit={k}{ga}")

        order: list[str] = []
        for i in range(n):
            order.append(f"[v{i}][a{i}]")
            if i < n - 1:
                order.append(f"[gv{i}][ga{i}]")
        concat_in = "".join(order)
        total_units = 2 * n - 1
        total = sum(durations) + k * black_hold_s
        log(f"  [F7n] montaż: {n} scen, {k} przejść fade {fade_s}s -> czerń {black_hold_s}s -> fade, ~{total:.0f}s", flush=True)

    parts.append(f"{concat_in}concat=n={total_units}:v=1:a=1[vout][aout]")

    graph = ";".join(parts)
    _run_ffmpeg(
        [
            *inputs, "-filter_complex", graph,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k",
            str(out_path),
        ],
        what="montaż fade->czerń->fade" if not skip_black_hold else "montaż twarde cięcia (bez fade, bez czerni)",
    )


_VALID_VIDEO_BACKENDS = ("wan", "static")


def resolve_video_backend(asm: dict, video_backend_override: str | None,
                           static_keyframe_override: bool | None) -> str:
    if video_backend_override is not None:
        backend = video_backend_override
    elif static_keyframe_override is not None:
        backend = "static" if static_keyframe_override else "wan"
    elif "video_backend" in asm:
        backend = asm["video_backend"]
    else:
        backend = "static" if bool(asm.get("static_keyframe", False)) else "wan"

    if backend not in _VALID_VIDEO_BACKENDS:
        hard_stop(
            phase="F7",
            field="video_backend",
            value=backend,
            reason=f"dozwolone wartości: {sorted(_VALID_VIDEO_BACKENDS)}",
        )
    return backend


def _seedvr2_cfg(cfg: dict, asm: dict, seedvr2: bool | None, tag: str) -> dict | None:
    on = bool(asm.get("seedvr2", False)) if seedvr2 is None else seedvr2
    if not on:
        print(f"[{tag}] upscale: Real-ESRGAN", flush=True)
        return None
    print(f"[{tag}] upscale: SeedVR2 (ComfyUI) — ESRGAN pominięty", flush=True)
    return cfg


def run_f7_narration(
    podcast_id: str,
    only_scene: int | None = None,
    max_scenes: int | None = None,
    face_restore: bool | None = None,
    seedvr2: bool | None = None,
) -> None:
    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    narration_cfg = cfg["narration"]

    if not paths.scenes_json.exists():
        hard_stop(
            phase="F7n",
            field="scenario/scenes.json",
            value=str(paths.scenes_json),
            reason="plik nie istnieje — czy F1n zakończyło się poprawnie?",
        )

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)
    scenes = data.get("scenes", [])
    if not scenes:
        hard_stop(phase="F7n", field="scenes_json.scenes", value="[]", reason="brak scen")

    order = build_scene_order(scenes, require_fragments=True)
    if only_scene is not None:
        order = [s for s in order if s["scene_index"] == only_scene]
        if not order:
            hard_stop(phase="F7n", field="--only-scene", value=only_scene,
                      reason="nie ma takiej sceny w scenes.json")
    if max_scenes is not None:
        order = [s for s in order if s["scene_index"] <= max_scenes]
        if not order:
            hard_stop(phase="F7n", field="--max-scenes", value=max_scenes,
                      reason="po filtrze nie zostały żadne sceny do montażu")

    fps = int(cfg["video_gen"]["fps"])
    target_res = (int(narration_cfg["final_resolution"][0]), int(narration_cfg["final_resolution"][1]))
    asm = cfg["assembly"]
    device = asm.get("upscale_device", "cuda:0")
    scene_fade_s = float(narration_cfg.get("scene_fade_s", 0.3))
    scene_black_hold_s = float(narration_cfg.get("scene_black_hold_s", 0.5))
    scene_skip_black_hold = bool(narration_cfg.get("scene_skip_black_hold", False))

    paths.final_dir.mkdir(parents=True, exist_ok=True)

    print("[F7n] face_restore: WYMUSZONE wyłączone (sceny bez gadających głów)", flush=True)
    restorer = None

    print(f"[F7n] {len(order)} scen do montażu -> {target_res[0]}x{target_res[1]}", flush=True)
    seedvr2_cfg = _seedvr2_cfg(cfg, asm, seedvr2, "F7n")
    model = None if seedvr2_cfg else _load_upscale_model(asm["upscale_model_path"], device)

    with tempfile.TemporaryDirectory(prefix="f7n_") as td:
        work_dir = Path(td)
        segments: list[Path] = []
        durations: list[float] = []
        for scene in order:
            seg = build_scene_segment(
                paths, scene, model, work_dir, fps, target_res, device,
                restorer=restorer, log=print, seedvr2_cfg=seedvr2_cfg,
            )
            segments.append(seg)
            durations.append(_scene_audio_duration(paths, scene))

        out_path = paths.final_video_narration
        if scene_black_hold_s > 0 or scene_fade_s > 0:
            assemble_segments_black_gap(
                segments, durations, out_path, fps, target_res,
                fade_s=scene_fade_s, black_hold_s=scene_black_hold_s,
                skip_black_hold=scene_skip_black_hold, log=print,
            )
        else:
            assemble_segments(segments, durations, out_path, 0.0, log=print)

    print(f"[F7n] OK — zapisano {paths.final_video_narration}", flush=True)


def run_f7(podcast_id: str, only_turn: int | None = None,
           max_turns: int | None = None, face_restore: bool | None = None,
           static_keyframe: bool | None = None,
           static_keyframe_source: str | None = None,
           video_backend: str | None = None,
           pipeline_mode: str = "dialog",
           only_scene: int | None = None,
           max_scenes: int | None = None,
           seedvr2: bool | None = None) -> None:
    if pipeline_mode == "narration":
        run_f7_narration(podcast_id, only_scene=only_scene, max_scenes=max_scenes,
                          face_restore=face_restore, seedvr2=seedvr2)
        return

    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    asm = cfg["assembly"]

    backend = resolve_video_backend(asm, video_backend, static_keyframe)
    static_enabled = backend == "static"

    if not paths.scenario_json.exists():
        hard_stop(
            phase="F7",
            field="scenario/scenario.json",
            value=str(paths.scenario_json),
            reason="plik nie istnieje — czy F1d zakończyło się poprawnie?",
        )

    with paths.scenario_json.open("r", encoding="utf-8") as f:
        scenario = json.load(f)
    turns = scenario["turns"] if isinstance(scenario, dict) else scenario

    order = build_dialog_order(turns, require_fragments=(backend == "wan"))
    if only_turn is not None:
        order = [t for t in order if t["turn_index"] == only_turn]
        if not order:
            hard_stop(
                phase="F7",
                field="--only-turn",
                value=only_turn,
                reason="nie ma takiej tury w scenariuszu",
            )
    if max_turns is not None:
        order = [t for t in order if t["turn_index"] <= max_turns]
        if not order:
            hard_stop(
                phase="F7",
                field="--max-turns",
                value=max_turns,
                reason="po filtrze nie zostały żadne tury do montażu",
            )

    fps = int(cfg["video_gen"]["fps"])
    target_res = (int(asm["final_resolution"][0]), int(asm["final_resolution"][1]))
    device = asm.get("upscale_device", "cuda:0")
    crossfade_s = float(asm.get("crossfade_s", 0.0))

    paths.final_dir.mkdir(parents=True, exist_ok=True)

    static_source = static_keyframe_source or asm.get("static_keyframe_source", "studio")
    if static_source not in ("studio", "per_speaker"):
        hard_stop(
            phase="F7",
            field="static_keyframe_source",
            value=static_source,
            reason="dozwolone wartości: 'studio' albo 'per_speaker'",
        )

    if static_enabled:
        print("[F7] TRYB STATYCZNY → wyłączam crossfade (twarde cięcia)", flush=True)
        crossfade_s = 0.0

    if static_enabled:
        print(
            f"[F7] TRYB STATYCZNY ({static_source}): nieruchomy keyframe zamiast "
            f"klipów WAN, {len(order)} tur -> {target_res[0]}x{target_res[1]}",
            flush=True,
        )
        with tempfile.TemporaryDirectory(prefix="f7_") as td:
            work_dir = Path(td)
            segments: list[Path] = []
            durations: list[float] = []
            for turn in order:
                image_path = _static_image_for(paths, turn, static_source)
                seg = build_static_segment(
                    paths, turn, work_dir, fps, target_res, image_path, log=print,
                )
                segments.append(seg)
                durations.append(_audio_duration(paths, turn))
            assemble_segments(segments, durations, paths.final_video, crossfade_s, log=print)
        print(f"[F7] OK — zapisano {paths.final_video}", flush=True)
        return

    fr_enabled = bool(asm.get("face_restore", False)) if face_restore is None else face_restore
    restorer = None
    if fr_enabled:
        fr_device = asm.get("face_restore_device", device)
        fr_model = asm.get(
            "face_restore_model_path",
            "D:/StabilityMatrix/Data/Models/GFPGAN/GFPGANv1.4.pth",
        )
        restorer = FaceRestorer(
            fr_model, fr_device,
            only_center=bool(asm.get("face_restore_only_center", False)),
            log=print,
        )
        print(f"[F7] naprawa twarzy: WŁĄCZONA (GFPGAN @ {fr_device})", flush=True)
    else:
        print("[F7] naprawa twarzy: wyłączona", flush=True)

    print(f"[F7] {len(order)} tur do montażu -> {target_res[0]}x{target_res[1]}", flush=True)
    seedvr2_cfg = _seedvr2_cfg(cfg, asm, seedvr2, "F7")
    model = None if seedvr2_cfg else _load_upscale_model(asm["upscale_model_path"], device)

    with tempfile.TemporaryDirectory(prefix="f7_") as td:
        work_dir = Path(td)
        segments: list[Path] = []
        durations: list[float] = []
        for turn in order:
            seg = build_turn_segment(
                paths, turn, model, work_dir, fps, target_res, device,
                restorer=restorer, log=print, seedvr2_cfg=seedvr2_cfg,
            )
            segments.append(seg)
            durations.append(_audio_duration(paths, turn))

        out_path = paths.final_video
        assemble_segments(segments, durations, out_path, crossfade_s, log=print)

    print(f"[F7] OK — zapisano {paths.final_video}", flush=True)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="F7 — Assembly")
    parser.add_argument("podcast_id")
    parser.add_argument("--only-turn", type=int, default=None,
                        help="zmontuj tylko jedną turę (test) — pomija montaż między turami")
    parser.add_argument("--max-turns", type=int, default=None,
                        help="zmontuj tylko pierwsze N tur (np. gdy F6 zrobiło część)")
    parser.add_argument("--face-restore", dest="face_restore", action="store_true",
                        default=None, help="wymuś naprawę twarzy (GFPGAN), niezależnie od configu")
    parser.add_argument("--no-face-restore", dest="face_restore", action="store_false",
                        help="wymuś wyłączenie naprawy twarzy")
    parser.add_argument("--static-keyframe", dest="static_keyframe", action="store_true",
                        default=None, help="LEGACY: tryb statyczny (nieruchomy keyframe). Użyj --video-backend static.")
    parser.add_argument("--no-static-keyframe", dest="static_keyframe", action="store_false",
                        help="LEGACY: wymuś tryb z klipami WAN (nie statyczny). Użyj --video-backend wan.")
    parser.add_argument("--static-keyframe-source", dest="static_keyframe_source",
                        choices=["studio", "per_speaker"], default=None,
                        help="który keyframe w trybie statycznym (domyślnie z configu / 'studio')")
    parser.add_argument("--video-backend", dest="video_backend",
                        choices=["wan", "static"], default=None,
                        help="backend wideo: wan (klipy WAN i2v), static (nieruchomy "
                             "keyframe). Ma pierwszeństwo "
                             "przed --static-keyframe i przed configiem.")
    parser.add_argument("--mode", dest="pipeline_mode",
                        choices=["dialog", "narration"], default="dialog",
                        help="dialog (domyślnie, scenario.json A/B) albo narration "
                             "(tryb Rolki, scenes.json).")
    parser.add_argument("--only-scene", type=int, default=None,
                        help="zmontuj tylko jedną scenę (test, tryb narration)")
    parser.add_argument("--max-scenes", type=int, default=None,
                        help="zmontuj tylko sceny do tego scene_index (tryb narration)")
    parser.add_argument("--seedvr2", dest="seedvr2", action="store_true", default=None,
                        help="upscale SeedVR2 przez ComfyUI zamiast Real-ESRGAN (niezależnie od configu)")
    parser.add_argument("--no-seedvr2", dest="seedvr2", action="store_false",
                        help="wymuś Real-ESRGAN")
    args = parser.parse_args()

    try:
        run_f7(args.podcast_id, only_turn=args.only_turn,
               max_turns=args.max_turns, face_restore=args.face_restore,
               static_keyframe=args.static_keyframe,
               static_keyframe_source=args.static_keyframe_source,
               video_backend=args.video_backend,
               pipeline_mode=args.pipeline_mode,
               only_scene=args.only_scene,
               max_scenes=args.max_scenes,
               seedvr2=args.seedvr2)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()