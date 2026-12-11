from __future__ import annotations

import argparse
import io
import json
import shutil
import sys

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.film import media, store

PHASE = "M7"


def video_config() -> dict:
    cfg = load_config()
    vg = dict(cfg["video_gen"])
    fv = cfg["film_video"]
    vg["width"], vg["height"] = int(fv["width"]), int(fv["height"])
    if vg["width"] % 16 or vg["height"] % 16:
        hard_stop(PHASE, "film_video.width/height", f"{vg['width']}x{vg['height']}", "WAN wymaga boków podzielnych przez 16")
    return vg


def run(episode_id: str) -> int:
    from PIL import Image, ImageOps

    from src.phases.f6_wan_video import build_pipeline, encode_negative, fragment_frames, generate_fragment, last_frame

    d = store.episode_dir(episode_id)
    jobs = json.loads((d / "video" / "_work" / "wan_jobs.json").read_text(encoding="utf-8"))
    jobs = [j for j in jobs if not (d / store.video_rel(j["shot"])).is_file()]
    if not jobs:
        print(f"[{PHASE}-WAN] brak zadań I2V", flush=True)
        return 0
    vg = video_config()
    fps = int(vg["fps"])
    print(f"[{PHASE}-WAN] {vg['width']}x{vg['height']} @ {fps}fps | steps={vg.get('steps')} guidance={vg.get('guidance')} "
          f"| ujęć: {len(jobs)}", flush=True)
    neg = encode_negative(vg) if float(vg["guidance"]) > 1.0 else None
    pipe = build_pipeline(vg)
    for n, job in enumerate(jobs, 1):
        work = d / "video" / "_work" / job["shot"]
        init = ImageOps.fit(Image.open(d / store.frame_rel(job["shot"])).convert("RGB"), (vg["width"], vg["height"]),
                            Image.LANCZOS)
        parts = []
        for clip in job["clips"]:
            frames = fragment_frames(float(clip["duration_s"]) + 3.0 / fps, fps)
            print(f"[{PHASE}-WAN] {n}/{len(jobs)} {job['shot']} odcinek {clip['index']}/{len(job['clips'])}: "
                  f"{clip['duration_s']} s ({frames} klatek), seed {job['seed'] + clip['index']}", flush=True)
            part = generate_fragment(pipe, init, work / "motion.pt", frames, neg, vg, int(job["seed"]) + clip["index"],
                                     work / f"c{clip['index']}.mp4")
            parts.append(part)
            if clip["index"] < len(job["clips"]):
                init = last_frame(part)
        media.concat_video(PHASE, parts, d / store.video_rel(job["shot"]), fps, float(job["duration_s"]))
        shutil.rmtree(work, ignore_errors=True)
        print(f"[{PHASE}-WAN]   -> {store.video_rel(job['shot'])}", flush=True)
    print(f"[{PHASE}-WAN] OK", flush=True)
    return 0


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Film — M7: WAN 2.2 I2V (venv-wan)")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
