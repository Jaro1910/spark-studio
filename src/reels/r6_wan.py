from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.episodes import (
    clip_embed_rel,
    clip_video_rel,
    episode_dir,
    read_candidates,
    scene_keyframe_rel,
)
from src.common.venvs import venv_python

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_KEY = "reels_video"

OVERRIDABLE = ("width", "height", "fps", "steps", "guidance", "flow_shift",
               "boundary_ratio", "attention_backend", "cache_threshold",
               "seed", "negative_prompt", "lean_blocks")


def _run_r6_embed_missing(episode_id: str, candidate_id: str | None) -> None:
    main_python = venv_python(REPO_ROOT / "venv")
    interpreter = str(main_python) if main_python.exists() else "python"
    cmd = [interpreter, "-m", "src.reels.r6_embed", episode_id]
    if candidate_id:
        cmd += ["--candidate", candidate_id]
    print(f"[R6] brakujące embeddingi -> {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd, cwd=str(REPO_ROOT))
    if result.returncode != 0:
        hard_stop("R6", "r6_embed", result.returncode,
                  "krok embed zakończył się błędem — sprawdź log powyżej")


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("R6", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (są: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("R6", "production_status", "approved",
                  "żaden kandydat nie jest zatwierdzony — zatwierdź w karcie R1 "
                  "(albo podaj --candidate)")
    return approved


def build_video_config(cfg: dict, overrides: dict) -> dict:
    vg = dict(cfg["video_gen"])
    reels_cfg = cfg.get(CONFIG_KEY) or {}
    if not reels_cfg:
        hard_stop("R6", "config", CONFIG_KEY,
                  "brak sekcji reels_video w pipeline_config.yaml — bez niej R6 "
                  "wziąłby POZIOMY format z video_gen "
                  f'({vg["width"]}x{vg["height"]}, ustawienie dialogu/narracji). '
                  "Dopisz na końcu configu:\n"
                  "    reels_video:\n"
                  "      width: 480\n"
                  "      height: 832\n"
                  "")
    for key in OVERRIDABLE:
        if key in reels_cfg and reels_cfg[key] is not None:
            vg[key] = reels_cfg[key]
    for key, value in overrides.items():
        if value is not None:
            vg[key] = value
    if int(vg["height"]) <= int(vg["width"]):
        got = sorted(k for k in reels_cfg if k in OVERRIDABLE)
        hard_stop("R6", "reels_video.width/height", f'{vg["width"]}x{vg["height"]}',
                  "rolki są PIONOWE (9:16) — wysokość musi być większa niż "
                  f"szerokość. Sekcja reels_video istnieje i nadpisuje: {got or 'nic'}"
                  + ("" if "width" in reels_cfg and "height" in reels_cfg else
                     " — brakuje w niej width/height, więc weszły wartości z video_gen")
                  + ". Ustaw width: 480, height: 832.")
    return vg


def run_r6(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
    device: str | None = None,
    shard_index: int | None = None,
    shard_count: int | None = None,
    max_clips: int | None = None,
    steps: int | None = None,
    guidance: float | None = None,
    attention_backend: str | None = None,
    cache_threshold: float | None = None,
    resume: bool = True,
) -> None:
    from PIL import Image

    from src.phases.f6_wan_video import (
        MAX_FRAMES_PER_SEGMENT,
        api_video_on,
        build_pipeline,
        encode_negative,
        fragment_frames,
        generate_fragment,
        last_frame,
    )

    cfg = load_config()
    vg = build_video_config(cfg, {
        "steps": steps,
        "guidance": guidance,
        "attention_backend": attention_backend,
        "cache_threshold": cache_threshold,
    })
    if device is not None:
        vg["expert_slot_device"] = device
        vg["vae_device"] = device

    tag = f"[R6 {device}]" if device else "[R6]"
    print(f"{tag} {vg['width']}x{vg['height']} @ {vg['fps']}fps | "
          f"attention={vg.get('attention_backend')} steps={vg.get('steps')} "
          f"guidance={vg.get('guidance')} cache={vg.get('cache_threshold', 0.0)}",
          flush=True)

    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("R6", "candidates.json", episode_id, str(exc))
    if only_scene and not candidate_id:
        hard_stop("R6", "only_scene", only_scene, "--only-scene wymaga --candidate")

    targets = _select_candidates(data, candidate_id)
    ep_dir = episode_dir(episode_id)

    cfg_scale = float(vg["guidance"])
    neg = encode_negative(vg) if cfg_scale > 1.0 else None
    if cfg_scale <= 1.0:
        print(f"{tag} UWAGA: CFG={cfg_scale} <= 1.0 => negatyw nieaktywny.")

    pipe = None
    made = 0
    skipped = 0

    for candidate in targets:
        scenes = candidate.get("scenes", [])
        for scene_ordinal, scene in enumerate(scenes, start=1):
            if only_scene and scene.get("id") != only_scene:
                continue
            if shard_count is not None and (scene_ordinal - 1) % shard_count != shard_index:
                continue

            clips = scene.get("clips") or []
            if not clips:
                print(f"{tag} {candidate['id']}/{scene['id']}: brak clipów "
                      "— uruchom R5; pomijam")
                continue

            keyframe = ep_dir / scene_keyframe_rel(candidate["id"], scene["id"])
            if not keyframe.is_file():
                hard_stop("R6", "keyframe", str(keyframe),
                          f"brak keyframe sceny {scene['id']} — uruchom R3P")

            print(f"{tag} {candidate['id']}/{scene['id']}: {len(clips)} clip/y "
                  f"({scene.get('duration_s')}s narracji)")

            prev_clip: Path | None = None
            for clip in sorted(clips, key=lambda c: c["index"]):
                out_path = ep_dir / clip_video_rel(candidate["id"], clip["id"])

                if resume and out_path.is_file():
                    print(f"{tag}   {clip['id']}: już istnieje, pomijam")
                    prev_clip = out_path
                    skipped += 1
                    continue

                embeds_path = ep_dir / clip_embed_rel(candidate["id"], clip["id"])
                if not api_video_on() and not embeds_path.is_file():
                    _run_r6_embed_missing(episode_id, candidate["id"])
                    if not embeds_path.is_file():
                        hard_stop("R6", "embed", str(embeds_path),
                                  "krok embed skończył się bez błędu, ale pliku "
                                  "wciąż nie ma — czy ten clip ma motion_prompt?")

                if clip["index"] == 1 or prev_clip is None:
                    init_image = Image.open(keyframe).convert("RGB")
                    src = "keyframe"
                else:
                    init_image = last_frame(prev_clip)
                    src = f"ostatnia klatka {prev_clip.name}"

                is_last = clip["index"] == max(c["index"] for c in clips)
                base_frames = fragment_frames(float(clip["duration_s"]), int(vg["fps"]))
                n_frames = base_frames
                if is_last:
                    fps = int(vg["fps"])
                    margin_frames = int(round(float(vg.get("tail_margin_s", 1.0)) * fps))
                    headroom = MAX_FRAMES_PER_SEGMENT - base_frames
                    if headroom <= 0:
                        n_frames = MAX_FRAMES_PER_SEGMENT
                    elif headroom <= margin_frames:
                        n_frames = MAX_FRAMES_PER_SEGMENT
                    else:
                        n_frames = fragment_frames(
                            (base_frames + margin_frames) / fps, fps)
                if pipe is None:
                    pipe = build_pipeline(vg)

                seed = int(vg.get("seed", 42)) + scene_ordinal * 100 + clip["index"]
                print(f"{tag}   {clip['id']}: {clip['duration_s']}s "
                      f"({n_frames} klatek) <- {src}")
                out_path.parent.mkdir(parents=True, exist_ok=True)
                prev_clip = generate_fragment(
                    pipe, init_image, embeds_path, n_frames, neg, vg, seed, out_path,
                    prompt=clip.get("motion_prompt"), static=True,
                )
                made += 1
                if max_clips is not None and made >= max_clips:
                    print(f"{tag} osiągnięto limit --max-clips={max_clips}, kończę.")
                    return

    skip_msg = f", pominięto {skipped} już istniejących" if resume else ""
    print(f"{tag} gotowe — wygenerowano {made} klipów{skip_msg}.")


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="R6 — WAN 2.2 i2v (tryb Rolki FB)")
    parser.add_argument("episode_id", help="ID odcinka Rolki")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="tylko ta scena (wymaga --candidate)")
    parser.add_argument("--device", default=None, help="np. cuda:0 (shard jednokartowy)")
    parser.add_argument("--shard-index", type=int, default=None)
    parser.add_argument("--shard-count", type=int, default=None)
    parser.add_argument("--max-clips", type=int, default=None,
                        help="limit klipów w tym biegu (bounded test)")
    parser.add_argument("--steps", type=int, default=None)
    parser.add_argument("--guidance", type=float, default=None,
                        help="CFG — do testów A/B przesycenia koloru")
    parser.add_argument("--attention-backend", default=None)
    parser.add_argument("--cache-threshold", type=float, default=None)
    parser.add_argument("--no-resume", action="store_true",
                        help="licz też clipy, które już mają mp4 (nadpisuje)")
    args = parser.parse_args()
    if (args.shard_index is None) != (args.shard_count is None):
        parser.error("--shard-index i --shard-count podaje się razem")
    try:
        run_r6(
            args.episode_id,
            candidate_id=args.candidate,
            only_scene=args.only_scene,
            device=args.device,
            shard_index=args.shard_index,
            shard_count=args.shard_count,
            max_clips=args.max_clips,
            steps=args.steps,
            guidance=args.guidance,
            attention_backend=args.attention_backend,
            cache_threshold=args.cache_threshold,
            resume=not args.no_resume,
        )
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
