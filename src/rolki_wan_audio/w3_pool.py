from __future__ import annotations

import argparse
import random
import shutil
import sys
from datetime import datetime
from pathlib import Path

from src.common.config import load_config
from src.common.errors import hard_stop
from src.rolki_wan_audio.episodes import (
    CANDIDATES_FILENAME,
    CULTURES,
    candidates_path,
    episode_dir,
    read_candidates,
    read_episode,
    scene_keyframe_rel,
)

POOL_ROOT_DEFAULT = "keyframes"
POOL_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def _pool_dir(cfg: dict, culture: str) -> Path:
    root = str((cfg.get("wan_audio_pool") or {}).get("pool_root", POOL_ROOT_DEFAULT))
    return Path(root) / culture


def _list_pool(pool_dir: Path) -> list[Path]:
    if not pool_dir.is_dir():
        return []
    files = [p for p in sorted(pool_dir.iterdir())
             if p.is_file() and p.suffix.lower() in POOL_EXTS]
    return files


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        picked = [c for c in cands if c.get("id") == candidate_id]
        if not picked:
            hard_stop("W3P", "candidate_id", candidate_id,
                      "nie ma takiego kandydata w candidates.json")
        return picked
    return [c for c in cands if c.get("production_status") == "approved"] or cands


def _assign_single_frame(scenes: list[dict], pool: list[Path], seed_key: str) -> dict[str, Path]:
    rng = random.Random(seed_key)
    one = rng.choice(pool)
    return {scene["id"]: one for scene in scenes}


def _assign_cards(scenes: list[dict], pool: list[Path], seed_key: str) -> dict[str, Path]:
    rng = random.Random(seed_key)
    picks = pool[:]
    rng.shuffle(picks)
    kadr = lambda i: picks[i % len(picks)]
    kadr_intro, kadr_cta, kadr_narracja = kadr(0), kadr(1), kadr(2)

    out: dict[str, Path] = {}
    for scene in scenes:
        intent = str(scene.get("scene_intent") or "")
        if intent == "intro":
            out[scene["id"]] = kadr_intro
        elif intent == "cta":
            out[scene["id"]] = kadr_cta
        else:
            out[scene["id"]] = kadr_narracja
    return out


def _assign_no_repeat(scenes: list[dict], pool: list[Path], seed_key: str) -> dict[str, Path]:
    rng = random.Random(seed_key)
    bag: list[Path] = []
    out: dict[str, Path] = {}
    for scene in scenes:
        if not bag:
            bag = pool[:]
            rng.shuffle(bag)
        out[scene["id"]] = bag.pop()
    return out


MODES = ("single", "cards", "per-scene")


def run_r3p(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
    mode: str = "single",
) -> None:
    if mode not in MODES:
        hard_stop("W3P", "mode", mode, f"dozwolone: {', '.join(MODES)}")
    cfg = load_config()
    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("W3P", "candidates.json", episode_id, str(exc))

    if only_scene and not candidate_id:
        hard_stop("W3P", "only_scene", only_scene, "--only-scene wymaga --candidate")

    culture = (data.get("culture") or read_episode(episode_id).get("culture") or "").strip()
    if culture not in CULTURES:
        hard_stop("W3P", "culture", culture,
                  f"nieznana kultura odcinka — dozwolone: {sorted(CULTURES)}")

    pool_dir = _pool_dir(cfg, culture)
    pool = _list_pool(pool_dir)
    if not pool:
        hard_stop("W3P", "pool", str(pool_dir),
                  f"pusta lub brakujaca pula klatek dla kultury {culture!r}. "
                  f"Wrzuc klatki do {pool_dir}/ (pliki .png/.jpg).")

    ep_dir = episode_dir(episode_id)
    targets = _select_candidates(data, candidate_id)

    mode_label = {
        "single": "JEDEN KADR na cala rolke",
        "cards": "osobny kadr na hook i CTA, wspolny na narracje",
        "per-scene": "klatka per scena (losowanie bez powtorzen)",
    }[mode]
    print(f"[R3P] kultura {culture}, pula {len(pool)} klatek z {pool_dir} | tryb: {mode_label}")
    assigned = 0
    for candidate in targets:
        scenes = candidate.get("scenes", [])
        if only_scene:
            scenes = [s for s in scenes if s.get("id") == only_scene]
            if not scenes:
                hard_stop("W3P", "only_scene", only_scene,
                          f"kandydat {candidate['id']} nie ma takiej sceny")

        if mode == "per-scene" and len(pool) < len(candidate.get("scenes", [])):
            print(f"[R3P] UWAGA: pula ({len(pool)}) mniejsza niz liczba scen "
                  f"({len(candidate.get('scenes', []))}) — klatki zaczna sie "
                  f"powtarzac po wyczerpaniu puli.")
        if mode == "cards" and len(pool) < 3:
            print(f"[R3P] UWAGA: pula ma {len(pool)} klatek, a tryb kart chce "
                  f"trzech roznych (hook / narracja / CTA) — klatki sie "
                  f"powtorza.")

        assign = {"single": _assign_single_frame,
                  "cards": _assign_cards,
                  "per-scene": _assign_no_repeat}[mode]
        mapping = assign(candidate.get("scenes", []),
                         pool, seed_key=f"{episode_id}:{candidate['id']}")

        for scene in scenes:
            src = mapping[scene["id"]]
            dst = ep_dir / scene_keyframe_rel(candidate["id"], scene["id"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            scene["keyframe_source"] = src.name
            print(f"[R3P] {candidate['id']}/{scene['id']} <- {src.name}")
            assigned += 1

        candidate["r3p_assigned_at"] = datetime.now().isoformat(timespec="seconds")
        candidates_path(episode_id).write_text(
            _dump(data), encoding="utf-8")

    print(f"[R3P] Gotowe. Przypisano klatek: {assigned}")


def _dump(data: dict) -> str:
    import json
    return json.dumps(data, ensure_ascii=False, indent=2)


def main() -> None:
    ap = argparse.ArgumentParser(description="R3P — klatki z puli kultury")
    ap.add_argument("episode_id")
    ap.add_argument("--candidate", default=None)
    ap.add_argument("--only-scene", default=None)
    ap.add_argument("--mode", default=None, choices=list(MODES),
                    help="single = jeden kadr na rolke (domyslny); "
                         "cards = osobny hook, osobny CTA, wspolny na narracje; "
                         "per-scene = inna klatka w kazdej scenie")
    ap.add_argument("--per-scene", action="store_true",
                    help="skrot na --mode per-scene (zgodnosc wsteczna)")
    args = ap.parse_args()
    mode = args.mode or ("per-scene" if args.per_scene else "single")
    try:
        run_r3p(args.episode_id, args.candidate, args.only_scene, mode=mode)
    except Exception as exc:
        print(f"[R3P] BLAD: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
