from __future__ import annotations

import argparse
import copy
import random
import re
import sys

from src.common import voxcpm_tts
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.common.gpu_worker import WorkerError
from src.film import store
from src.film.m5_frames import select_shots

PHASE = "M4"


def log(msg: str) -> None:
    print(msg, flush=True)


def split_text(text: str) -> tuple[str, str]:
    words = text.split()
    mid = len(words) / 2
    cuts = [i for i in range(1, len(words)) if re.search(r"[.!?…,;:—–]$", words[i - 1])]
    cut = min(cuts, key=lambda i: abs(i - mid)) if cuts else max(1, round(mid))
    if not 0.25 * len(words) <= cut <= 0.75 * len(words):
        cut = max(1, round(mid))
    return " ".join(words[:cut]), " ".join(words[cut:])


def voice_ids(data: dict, shots: list[dict]) -> list[str]:
    ids = []
    for sh in shots:
        if sh.get("line") and sh.get("speaker") and sh["speaker"] not in ids:
            ids.append(sh["speaker"])
        if sh.get("narration") and store.NARRATOR_ID not in ids:
            ids.append(store.NARRATOR_ID)
    return ids


def make_voice(w, episode_id: str, cid: str, description: str, lang: str) -> None:
    d = store.episode_dir(episode_id)
    sample = load_config()["film_tts"]["sample_text"]
    text = sample.get(lang) or sample["en"]
    out = d / store.voice_rel(cid)
    dur = voxcpm_tts.synth(w, text, out, description=description, seed=random.randint(0, 99999))
    out.with_suffix(".txt").write_text(text, encoding="utf-8")
    log(f"[{PHASE}] głos {cid}: „{description}” -> {store.voice_rel(cid)} ({dur:.1f} s)")


def invalidate_video(d, shot_id: str) -> None:
    (d / store.video_rel(shot_id)).unlink(missing_ok=True)
    (d / store.upscaled_rel(shot_id)).unlink(missing_ok=True)


def run(episode_id: str, scenes: list[str], only: list[str], voices: list[str], force: bool, voices_only: bool = False) -> int:
    cfg, acfg = load_config()["film_tts"], load_config()["film_analysis"]
    lead, tail, max_audio = float(cfg["lead_s"]), float(cfg["tail_s"]), float(cfg["max_audio_s"])
    lo, hi = float(acfg["min_shot_s"]), float(acfg["max_shot_s"])
    ep = store.read_episode(episode_id)
    lang = ep["settings"]["language"]
    cast = store.characters_by_id(episode_id)
    data = store.read_scenes(episode_id)
    d = store.episode_dir(episode_id)
    shots = select_shots(data, scenes, only)
    if not shots:
        hard_stop(PHASE, "ujęcia", scenes or only, "brak ujęć — najpierw M2 (Ujęcia) albo popraw wybór")
    bad = [v for v in voices if v not in cast and v != store.NARRATOR_ID]
    if bad:
        hard_stop(PHASE, "--voices", bad, "nie ma takich postaci")

    def description(cid: str) -> str:
        text = ep["settings"]["narrator_voice"] if cid == store.NARRATOR_ID else cast[cid].get("voice_description", "")
        if not str(text or "").strip():
            hard_stop(PHASE, "opis głosu", cid, "postać nie ma opisu głosu — uzupełnij w karcie Postacie")
        return str(text).strip()

    for cid in voices:
        for _, sh in store.iter_shots(data):
            if sh.get("speaker") == cid:
                (d / store.line_rel(sh["id"])).unlink(missing_ok=True)
            if cid == store.NARRATOR_ID:
                (d / store.narration_rel(sh["id"])).unlink(missing_ok=True)
    speakers = voice_ids(data, shots)
    need_voice = [c for c in dict.fromkeys(voices + speakers) if c in voices or not (d / store.voice_rel(c)).is_file()]

    def pending(sh: dict) -> list[str]:
        out = []
        if sh.get("line") and sh.get("speaker") and (force or only or not (d / store.line_rel(sh["id"])).is_file()):
            out.append("line")
        if sh.get("narration") and (force or only or not (d / store.narration_rel(sh["id"])).is_file()):
            out.append("narration")
        return out

    todo = [] if voices_only else [sh for sh in shots if pending(sh)]
    if voices_only:
        need_voice = list(voices)
    silent = [sh["id"] for sh in shots if sh.get("line") and not sh.get("speaker")]
    if silent:
        log(f"[{PHASE}] kwestie bez przypisanej postaci (pominięte, popraw w karcie Ujęcia): {', '.join(silent)}")
    if not need_voice and not todo:
        log(f"[{PHASE}] wszystkie głosy i kwestie są gotowe")
        return 0
    log(f"[{PHASE}] próbek głosu do zrobienia: {len(need_voice)}, ujęć z tekstem do nagrania: {len(todo)}")

    def record(w, sh: dict, what: str) -> float:
        cid = sh["speaker"] if what == "line" else store.NARRATOR_ID
        ref = d / store.voice_rel(cid)
        rel = store.line_rel(sh["id"]) if what == "line" else store.narration_rel(sh["id"])
        return voxcpm_tts.synth(w, sh[what], d / rel, emotion=sh.get("emotion", "") if what == "line" else "",
                                reference=ref, reference_text=ref.with_suffix(".txt").read_text(encoding="utf-8"),
                                seed=random.randint(0, 99999))

    try:
        from src.reels.r5_motion import zwolnij_ollame
        zwolnij_ollame(load_config()["film_llm"]["base_url"], tag=f"[{PHASE}]")
        with voxcpm_tts.engine() as w:
            for cid in need_voice:
                make_voice(w, episode_id, cid, description(cid), lang)
            queue = list(todo)
            n = 0
            while queue:
                sh = queue.pop(0)
                n += 1
                scene = next(sc for sc in data["scenes"] if sh in sc["shots"])
                for what in pending(sh) or [k for k in ("line", "narration") if sh.get(k)]:
                    dur = record(w, sh, what)
                    if dur > max_audio and len(sh[what].split()) >= 4:
                        first, second = split_text(sh[what])
                        twin = copy.deepcopy(sh)
                        twin["id"] = sh["id"] + "b"
                        while any(x["id"] == twin["id"] for x in scene["shots"]):
                            twin["id"] += "b"
                        sh[what], twin[what] = first, second
                        twin["frame_prompt"] = sh["frame_prompt"].rstrip() + " A different camera angle of the same moment, closer framing."
                        twin["fx"] = store.normalize_fx(twin["id"], twin.get("fx"), float(twin["duration_s"]))
                        twin["motion"] = {}
                        for k in ("frame_seed", "frame_refs", "frame_at"):
                            twin.pop(k, None)
                        scene["shots"].insert(scene["shots"].index(sh) + 1, twin)
                        (d / (store.line_rel(sh["id"]) if what == "line" else store.narration_rel(sh["id"]))).unlink(missing_ok=True)
                        queue[:0] = [sh, twin]
                        log(f"[{PHASE}] {sh['id']}: nagranie {dur:.1f} s > {max_audio:g} s — ujęcie podzielone na {sh['id']} i {twin['id']}")
                        break
                    need = round(max(lo, min(hi, lead + dur + tail)), 2)
                    new = need if what == "line" else max(float(sh["duration_s"]), need)
                    if abs(new - float(sh["duration_s"])) > 0.05:
                        old = float(sh["duration_s"])
                        for f in sh.get("fx") or []:
                            if float(f["start_s"]) + float(f["duration_s"]) >= old - 0.1:
                                f["duration_s"] = new - float(f["start_s"])
                        sh["duration_s"] = new
                        sh["fx"] = store.normalize_fx(sh["id"], sh.get("fx"), new)
                        invalidate_video(d, sh["id"])
                    elif what == "line":
                        invalidate_video(d, sh["id"])
                    sh.setdefault("audio", {})[what] = dur
                    log(f"[{PHASE}] {n} {sh['id']} {what}: {dur:.1f} s (ujęcie {sh['duration_s']:g} s)")
                (d / store.segment_rel(scene["id"])).unlink(missing_ok=True)
                store.write_scenes(episode_id, data)
    except WorkerError as exc:
        hard_stop(PHASE, "VoxCPM2", None, str(exc))
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M4: głosy i kwestie")
    ap.add_argument("episode_id")
    ap.add_argument("--scene", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--voices", default="")
    ap.add_argument("--voices-only", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    split = lambda s: [x for x in s.split(",") if x]
    try:
        sys.exit(run(args.episode_id, split(args.scene), split(args.only), split(args.voices), args.force, args.voices_only))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
