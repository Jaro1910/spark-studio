from __future__ import annotations

import argparse
import random
import sys

from src.common.errors import PipelineStopError, hard_stop
from src.common.gpu_worker import WorkerError
from src.film import flux, store

PHASE = "M5"


def log(msg: str) -> None:
    print(msg, flush=True)


def frame_plan(episode_id: str, shot: dict, cast: dict[str, dict], world: dict, style: str) -> tuple[str, list]:
    d = store.episode_dir(episode_id)
    cfg = flux.config()
    ids = [c for c in shot.get("characters") or [] if c in cast]
    if shot.get("speaker") in ids:
        ids.remove(shot["speaker"])
        ids.insert(0, shot["speaker"])
    refs, ref_names, described = [], [], []
    for cid in ids:
        c = cast[cid]
        p = d / store.portrait_rel(cid)
        if p.is_file() and len(refs) < int(cfg["max_refs"]):
            refs.append(p)
            ref_names.append(c["name"])
        else:
            described.append(f"{c['name']} is {c['portrait_prompt'].strip().rstrip('.')}.")
    parts = []
    if refs:
        parts.append("Reference images: " + ", ".join(f"image {i} shows {n}" for i, n in enumerate(ref_names, 1))
                     + ". Keep each person's face, age, hair and clothing exactly as in their reference image; "
                       "place them in the new scene described below.")
    parts += described
    parts.append(shot["frame_prompt"].strip())
    parts += [x for x in (str(world.get("look") or "").strip(), style) if x]
    return " ".join(parts), refs


def select_shots(data: dict, scenes: list[str], only: list[str]) -> list[dict]:
    out = []
    for sc, sh in store.iter_shots(data):
        if only and sh["id"] not in only:
            continue
        if scenes and sc["id"] not in scenes:
            continue
        out.append(sh)
    return out


def run(episode_id: str, scenes: list[str], only: list[str], force: bool) -> int:
    ep = store.read_episode(episode_id)
    data = store.read_scenes(episode_id)
    cast = store.characters_by_id(episode_id)
    world = store.read_analysis(episode_id).get("world") or {}
    d = store.episode_dir(episode_id)
    cfg = flux.config()
    style = str(ep["settings"].get("visual_style") or "").strip() or str(cfg["frame_suffix"]).strip()
    shots = select_shots(data, scenes, only)
    if not shots:
        hard_stop(PHASE, "ujęcia", scenes or only, "brak ujęć — najpierw M2 (Ujęcia) albo popraw wybór")
    todo = [s for s in shots if force or only or not (d / store.frame_rel(s["id"])).is_file()]
    without = sorted({cast[c]["name"] for s in todo for c in s.get("characters") or []
                      if c in cast and store.needs_portrait(cast[c]) and not (d / store.portrait_rel(c)).is_file()})
    if without:
        hard_stop(PHASE, "portrety postaci", without,
                  "postacie główne / powracające bez portretu — najpierw M3 (karta Postacie)")
    if not todo:
        log(f"[{PHASE}] wszystkie wybrane ujęcia mają klatki")
        return 0
    log(f"[{PHASE}] klatki do wygenerowania: {len(todo)} ({cfg['width']}x{cfg['height']})")
    try:
        with flux.worker() as w:
            for n, sh in enumerate(todo, 1):
                prompt, refs = frame_plan(episode_id, sh, cast, world, style)
                seed = random.randint(0, 2**31 - 1)
                flux.generate(w, prompt, d / store.frame_rel(sh["id"]), int(cfg["width"]), int(cfg["height"]), seed, refs)
                sh.update(frame_seed=seed, frame_refs=[p.stem for p in refs], frame_at=store.now())
                (d / store.video_rel(sh["id"])).unlink(missing_ok=True)
                (d / store.upscaled_rel(sh["id"])).unlink(missing_ok=True)
                sh["motion"] = {}
                store.write_scenes(episode_id, data)
                log(f"[{PHASE}] {n}/{len(todo)} {sh['id']} (referencje: {', '.join(p.stem for p in refs) or 'brak'}, seed {seed})")
    except WorkerError as exc:
        hard_stop(PHASE, "FLUX", None, str(exc))
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M5: klatki ujęć")
    ap.add_argument("episode_id")
    ap.add_argument("--scene", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id, [s for s in args.scene.split(",") if s], [s for s in args.only.split(",") if s], args.force))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
