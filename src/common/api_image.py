from __future__ import annotations

import random
import tempfile
import time
from pathlib import Path

from src.common import backends, fal
from src.common.errors import hard_stop

PHASE = "OBRAZ"


class QwenError(RuntimeError):
    pass


def image(prompt: str, out: Path | str, width: int, height: int, seed: int, refs: list | None = None,
          steps: int | None = None, phase: str = PHASE) -> None:
    cfg = backends.read()["image"]
    fmt = "jpeg" if Path(out).suffix.lower() in (".jpg", ".jpeg") else "png"
    payload = {"prompt": prompt, "image_size": {"width": int(width), "height": int(height)}, "seed": int(seed),
               "num_images": 1, "output_format": fmt}
    if steps:
        payload["num_inference_steps"] = int(steps)
    if refs:
        payload["image_urls"] = [fal.data_uri(r, phase) for r in refs]
    result = fal.run(cfg["edit_model"] if refs else cfg["model"], payload, phase)
    images = result.get("images") or []
    if not images:
        hard_stop(phase, "fal.ai", str(result)[:300], "wynik nie zawiera obrazu")
    fal.download(fal.file_url(images[0], phase, "obraz"), out, phase)


def _qwen_like(prompt: str, refs: list, width, height, seed) -> dict:
    from PIL import Image

    seed = random.randint(0, 2**31 - 1) if seed is None else int(seed)
    if (not width or not height) and refs:
        with Image.open(refs[0]) as im:
            width, height = im.size
    width, height = int(width or 1024) // 16 * 16, int(height or 1024) // 16 * 16
    out = Path(tempfile.mkdtemp(prefix="spark-studio-obraz-")) / f"obraz_{seed}.png"
    started = time.time()
    image(prompt, out, width, height, seed, refs)
    with Image.open(out) as im:
        w, h = im.size
    return {"path": str(out), "seed": seed, "width": w, "height": h, "seconds": round(time.time() - started, 1)}


def generate(prompt: str, width: int | None = None, height: int | None = None, seed: int | None = None, **_) -> dict:
    return _qwen_like(prompt, [], width, height, seed)


def edit(image_path, prompt: str, width: int | None = None, height: int | None = None, seed: int | None = None,
         **_) -> dict:
    refs = [str(p) for p in (image_path if isinstance(image_path, (list, tuple)) else [image_path])]
    return _qwen_like(prompt, refs, width, height, seed)
