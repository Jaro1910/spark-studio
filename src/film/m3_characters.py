from __future__ import annotations

import argparse
import random
import sys

from src.common.errors import PipelineStopError, hard_stop
from src.common.gpu_worker import WorkerError
from src.film import flux, store

PHASE = "M3"


def log(msg: str) -> None:
    print(msg, flush=True)


def portrait_prompt(c: dict, world: dict) -> str:
    look = str(world.get("look") or "").strip()
    return " ".join(x for x in (c["portrait_prompt"].strip(), look, str(flux.config()["portrait_suffix"]).strip()) if x)


def run(episode_id: str, only: list[str], force: bool) -> int:
    data = store.read_characters(episode_id)
    world = store.read_analysis(episode_id).get("world") or {}
    d = store.episode_dir(episode_id)
    by_id = {c["id"]: c for c in data["characters"]}
    unknown = [c for c in only if c not in by_id]
    if unknown:
        hard_stop(PHASE, "--only", unknown, "nie ma takich postaci")
    if only:
        todo = [by_id[c] for c in only]
    else:
        todo = [c for c in data["characters"] if store.needs_portrait(c) and not c.get("portrait_own")
                and (force or not (d / store.portrait_rel(c["id"])).is_file())]
    if not todo:
        log(f"[{PHASE}] wszystkie postacie główne i powracające mają portrety")
        return 0
    cfg = flux.config()
    log(f"[{PHASE}] portrety do wygenerowania: {len(todo)} ({cfg['portrait_width']}x{cfg['portrait_height']})")
    try:
        with flux.worker() as w:
            for n, c in enumerate(todo, 1):
                seed = random.randint(0, 2**31 - 1)
                flux.generate(w, portrait_prompt(c, world), d / store.portrait_rel(c["id"]),
                              int(cfg["portrait_width"]), int(cfg["portrait_height"]), seed)
                c.update(portrait_seed=seed, portrait_own=False, portrait_at=store.now())
                store.write_characters(episode_id, data)
                log(f"[{PHASE}] {n}/{len(todo)} {c['name']} -> {store.portrait_rel(c['id'])} (seed {seed})")
    except WorkerError as exc:
        hard_stop(PHASE, "FLUX", None, str(exc))
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M3: portrety postaci")
    ap.add_argument("episode_id")
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id, [s for s in args.only.split(",") if s], args.force))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
