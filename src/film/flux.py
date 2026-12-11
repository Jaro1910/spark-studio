from __future__ import annotations

from pathlib import Path

from src.common import backends, fal
from src.common.config import load_config
from src.common.gpu_worker import GpuWorker


def config() -> dict:
    return load_config()["film_flux"]


def _api_image(prompt: str, refs: list, width: int, height: int, seed: int, out: str, **_) -> None:
    from src.common import api_image
    api_image.image(prompt, out, width, height, seed, refs, steps=int(config()["steps"]), phase="FLUX.2")


def worker() -> GpuWorker | fal.ApiWorker:
    if backends.is_api("image"):
        return fal.ApiWorker("FLUX.2", _api_image)
    from src.reels.r5_motion import zwolnij_ollame
    cfg = config()
    zwolnij_ollame(load_config()["film_llm"]["base_url"], tag="[flux]")
    return GpuWorker("FLUX.2", cfg["python"], Path(__file__).with_name("flux_worker.py"), [str(cfg["model"])],
                     cfg["device"], {"HF_HOME": str(cfg["hf_home"])})


def generate(w: GpuWorker, prompt: str, out: Path, width: int, height: int, seed: int, refs: list[Path] | None = None) -> None:
    cfg = config()
    w.call(prompt=prompt, refs=[str(r) for r in refs or []], width=width, height=height, steps=cfg["steps"],
           guidance=cfg["guidance"], seed=seed, out=str(out))
