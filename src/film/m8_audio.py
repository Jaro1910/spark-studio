from __future__ import annotations

import argparse
import random
import shutil
import sys
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.common import backends, fal
from src.common.gpu_worker import GpuWorker, WorkerError
from src.film import store

PHASE = "M8"


def log(msg: str) -> None:
    print(msg, flush=True)


def run_fx(episode_id: str, scenes: list[dict], force: bool) -> None:
    cfg = load_config()["film_sfx"]
    d = store.episode_dir(episode_id)
    todo = [f for sc in scenes for sh in sc.get("shots") or [] for f in sh.get("fx") or []
            if force or not (d / store.fx_rel(f["id"])).is_file()]
    if not todo:
        log(f"[{PHASE}] efekty: wszystkie gotowe")
        return
    log(f"[{PHASE}] efektów do wygenerowania: {len(todo)} (Stable Audio 3, {Path(cfg['model_dir']).name})")
    worker = GpuWorker("StableAudio3", cfg["python"], Path(__file__).with_name("sfx_worker.py"), [str(cfg["model_dir"])],
                       cfg["device"])
    if backends.is_api("audio"):
        def api_fx(prompt: str, sekundy: float, seed: int, out: str, **_) -> None:
            result = fal.run(backends.read()["audio"]["sfx_model"],
                             {"prompt": prompt, "seconds_total": max(1, round(sekundy)), "seed": int(seed)}, PHASE)
            fal.download_audio(fal.file_url(result.get("audio"), PHASE, "dźwięk"), out, PHASE)
        worker = fal.ApiWorker("StableAudio", api_fx)
    try:
        with worker as w:
            for n, f in enumerate(todo, 1):
                seconds = round(max(1.0, min(float(cfg["max_s"]), float(f["duration_s"]))), 1)
                seed = random.randint(0, 2**31 - 1)
                w.call(prompt=f["prompt"], sekundy=seconds, kroki=int(cfg["steps"]), seed=seed, out=str(d / store.fx_rel(f["id"])))
                log(f"[{PHASE}] fx {n}/{len(todo)} {f['id']} ({seconds:g} s): {f['prompt'][:70]}")
    except WorkerError as exc:
        hard_stop(PHASE, "Stable Audio 3", None, str(exc))


def run_music(episode_id: str, scenes: list[dict], force: bool) -> None:
    from src.reklamy import acestep

    cfg = load_config()["film_audio"]
    d = store.episode_dir(episode_id)
    todo = [sc for sc in scenes if sc.get("shots") and str(sc.get("music_prompt") or "").strip()
            and (force or not (d / store.music_rel(sc["id"])).is_file())]
    if not todo:
        log(f"[{PHASE}] muzyka: wszystkie sceny gotowe")
        return
    log(f"[{PHASE}] scen do umuzycznienia: {len(todo)} (ACE-Step)")
    proc = None
    try:
        proc = acestep.ensure_running(log)
        for n, sc in enumerate(todo, 1):
            length = sum(float(s["duration_s"]) for s in sc["shots"]) + float(cfg["music_fade_s"])
            length = max(float(cfg["music_min_s"]), min(float(cfg["music_max_s"]), length))
            seed = random.randint(0, 2**31 - 1)
            log(f"[{PHASE}] muzyka {n}/{len(todo)} {sc['id']} „{sc['title']}” ({length:.0f} s): {sc['music_prompt'][:80]}")
            src = Path(acestep.generate_instrumental(sc["music_prompt"], length, seed, log))
            if not src.is_file():
                hard_stop(PHASE, "ACE-Step", str(src), "serwer zwrócił ścieżkę, pod którą nie ma pliku")
            dest = d / store.music_rel(sc["id"])
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.suffix.lower() == ".wav":
                shutil.copyfile(src, dest)
            else:
                from src.film import media
                media.ffmpeg(PHASE, ["-i", str(src), "-c:a", "pcm_s16le", str(dest)])
    except acestep.AceStepError as exc:
        hard_stop(PHASE, "ACE-Step", None, str(exc))
    finally:
        acestep.stop(proc, log)


def run(episode_id: str, scenes: list[str], what: str, force: bool) -> int:
    data = store.read_scenes(episode_id)
    selected = [sc for sc in data["scenes"] if not scenes or sc["id"] in scenes]
    if not any(sc.get("shots") for sc in selected):
        hard_stop(PHASE, "sceny", scenes, "wybrane sceny nie mają ujęć — najpierw M2 (Ujęcia)")
    from src.reels.r5_motion import zwolnij_ollame
    zwolnij_ollame(load_config()["film_llm"]["base_url"], tag=f"[{PHASE}]")
    if what in ("all", "fx"):
        run_fx(episode_id, selected, force)
    if what in ("all", "music"):
        run_music(episode_id, selected, force)
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M8: efekty i muzyka")
    ap.add_argument("episode_id")
    ap.add_argument("--scene", default="")
    ap.add_argument("--what", default="all", choices=["all", "fx", "music"])
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id, [s for s in args.scene.split(",") if s], args.what, args.force))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
