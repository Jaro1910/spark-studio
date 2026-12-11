from __future__ import annotations

import argparse
import io
import sys

from src.common.config import load_config
from src.common.errors import PipelineStopError
from src.reklamy import store

PHASE = "K9"


def video_config() -> dict:
    from src.reels.r6_wan import build_video_config

    cfg = load_config()
    vg = build_video_config(cfg, {})
    rv = cfg.get("reklamy_video") or {}
    wa = cfg.get("wan_audio_video") or {}
    vg["width"] = int(rv.get("i2v_width") or wa.get("width", 704))
    vg["height"] = int(rv.get("i2v_height") or wa.get("height", 1024))
    if vg["width"] % 16 or vg["height"] % 16:
        from src.common.errors import hard_stop
        hard_stop(PHASE, "reklamy_video.i2v_width/height", f"{vg['width']}x{vg['height']}", "WAN wymaga boków podzielnych przez 16")
    return vg


def run(episode_id: str) -> int:
    from PIL import Image

    from src.phases.f6_wan_video import (
        MAX_FRAMES_PER_SEGMENT,
        build_pipeline,
        encode_negative,
        fragment_frames,
        generate_fragment,
        last_frame,
    )

    jobs = store.read_video(episode_id)["wan_jobs"]
    if not jobs:
        print(f"[{PHASE}-WAN] brak zadań I2V", flush=True)
        return 0
    vg = video_config()
    fps = int(vg["fps"])
    print(f"[{PHASE}-WAN] {vg['width']}x{vg['height']} @ {fps}fps | steps={vg.get('steps')} "
          f"guidance={vg.get('guidance')} attention={vg.get('attention_backend')} "
          f"cache={vg.get('cache_threshold', 0.0)} | scen: {len(jobs)}", flush=True)
    neg = encode_negative(vg) if float(vg["guidance"]) > 1.0 else None
    pipe = build_pipeline(vg)
    d = store.episode_dir(episode_id)
    margin = int(round(float(vg.get("tail_margin_s", 1.0)) * fps))
    for job in jobs:
        prev = None
        last_index = max(c["index"] for c in job["clips"])
        for clip in sorted(job["clips"], key=lambda c: c["index"]):
            out = d / clip["file"]
            out.parent.mkdir(parents=True, exist_ok=True)
            if clip["index"] == 1 or prev is None:
                init, src = Image.open(d / job["keyframe"]).convert("RGB"), "klatka z karty 8"
            else:
                init, src = last_frame(prev), f"ostatnia klatka {prev.name}"
            base = fragment_frames(float(clip["duration_s"]), fps)
            n = base
            if clip["index"] == last_index:
                headroom = MAX_FRAMES_PER_SEGMENT - base
                n = MAX_FRAMES_PER_SEGMENT if headroom <= margin else fragment_frames((base + margin) / fps, fps)
            seed = int(job["seed"]) + clip["index"]
            print(f"[{PHASE}-WAN] {job['scene']} {clip['id']}: {clip['duration_s']} s ({n} klatek), seed {seed} <- {src}",
                  flush=True)
            prev = generate_fragment(pipe, init, d / job["embed"], n, neg, vg, seed, out)
    print(f"[{PHASE}-WAN] OK", flush=True)
    return 0


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Reklamy — karta 9: WAN 2.2 I2V (venv-wan)")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
