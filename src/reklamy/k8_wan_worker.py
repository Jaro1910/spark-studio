from __future__ import annotations

import json
import sys
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError


def video_config() -> dict:
    from src.reels.r6_wan import OVERRIDABLE
    cfg = load_config()
    vg = dict(cfg["video_gen"])
    for key, value in (cfg.get("ads_video") or {}).items():
        if key in OVERRIDABLE and value is not None:
            vg[key] = value
    return vg


def main() -> None:
    from PIL import Image

    from src.phases.f6_wan_video import build_pipeline, encode_negative, generate_fragment

    tasks = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    vg = video_config()
    size = tasks.get("size")
    if size:
        vg["width"], vg["height"] = int(size[0]), int(size[1])
    print(f"[K8 WAN] {vg['width']}x{vg['height']} @ {vg['fps']}fps | steps={vg['steps']} "
          f"guidance={vg['guidance']} | zadań: {len(tasks['items'])}", flush=True)
    neg = encode_negative(vg) if float(vg["guidance"]) > 1.0 else None
    pipe = build_pipeline(vg)
    for i, t in enumerate(tasks["items"], start=1):
        out = Path(t["out"])
        out.parent.mkdir(parents=True, exist_ok=True)
        print(f"[K8 WAN] ({i}/{len(tasks['items'])}) {t['id']}: {t['n_frames']} klatek, seed {t['seed']}",
              flush=True)
        generate_fragment(pipe, Image.open(t["init_image"]).convert("RGB"), Path(t["embeds"]),
                          int(t["n_frames"]), neg, vg, int(t["seed"]), out)
        print(f"[K8 WAN] OK {out.name}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)
