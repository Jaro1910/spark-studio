from __future__ import annotations

import contextvars
import json
import wave
from pathlib import Path

from src.common import backends
from src.common.api_video import parts

CONFIRMED: contextvars.ContextVar[bool] = contextvars.ContextVar("paid_video_confirmed", default=False)

ORCHESTRATORS = {
    "RALL": ("R6", "--from-phase", "--to-phase", ("R1", "R3P", "R4", "R5", "R6E", "R6", "R7")),
    "WALL": ("W6", "--from-phase", "--to-phase", ("W1", "W3", "W4", "W5", "W6", "W7")),
    "MALL": ("M7", "--from", "--to", ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9")),
}


class NeedsConfirm(Exception):
    def __init__(self, message: str, requests: int | None):
        super().__init__(message)
        self.message, self.requests = message, requests


def _arg(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv and argv.index(flag) + 1 < len(argv) else None


def _limit(argv: list[str], flag: str = "--max-clips") -> int | None:
    v = _arg(argv, flag)
    return int(v) if v else None


def _candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        return [c for c in cands if c.get("id") == candidate_id]
    return [c for c in cands if c.get("production_status") == "approved"]


def _wav_s(path: Path) -> float:
    with wave.open(str(path), "rb") as f:
        return f.getnframes() / float(f.getframerate())


def _dialog(podcast_id: str, argv: list[str]) -> tuple[int, int]:
    from src.common.project_paths import existing_podcast_paths
    paths = existing_podcast_paths(podcast_id)
    resume, n = "--resume" in argv, 0
    if _arg(argv, "--mode") == "narration":
        only, top = _arg(argv, "--only-scene"), _limit(argv, "--max-scenes")
        for scene in json.loads(paths.scenes_json.read_text(encoding="utf-8")).get("scenes", []):
            idx = scene["scene_index"]
            if (only is not None and idx != int(only)) or (top is not None and idx > top):
                continue
            n += sum(1 for s in scene.get("subscenes", [])
                     if not (resume and paths.scene_clip_mp4(idx, s["subscene_index"]).exists()))
    else:
        only, top = _arg(argv, "--only-turn"), _limit(argv, "--max-turns")
        turns = json.loads(paths.scenario_json.read_text(encoding="utf-8")).get("turns", [])
        for idx, turn in enumerate(turns, start=1):
            if (only is not None and idx != int(only)) or (top is not None and idx > top):
                continue
            n += sum(1 for k in range(len(turn.get("motion_prompts", [])))
                     if not (resume and paths.clip_mp4(idx, turn["speaker"], k).exists()))
    top = _limit(argv)
    return (min(n, top) if top is not None else n), 0


def _reels(episode_id: str, argv: list[str]) -> tuple[int, int]:
    from src.reels.episodes import clip_video_rel, episode_dir, read_candidates
    d, only, resume, n = episode_dir(episode_id), _arg(argv, "--only-scene"), "--no-resume" not in argv, 0
    for cand in _candidates(read_candidates(episode_id), _arg(argv, "--candidate")):
        for scene in cand.get("scenes", []):
            if only and scene.get("id") != only:
                continue
            n += sum(1 for c in scene.get("clips") or []
                     if not (resume and (d / clip_video_rel(cand["id"], c["id"])).is_file()))
    top = _limit(argv)
    return (min(n, top) if top is not None else n), 0


def _wan_audio(episode_id: str, argv: list[str]) -> tuple[int, int]:
    from src.rolki_wan_audio.episodes import clip_video_rel, episode_dir, read_candidates, scene_audio_rel
    d, only, resume = episode_dir(episode_id), _arg(argv, "--only-scene"), "--no-resume" not in argv
    scenes = []
    for cand in _candidates(read_candidates(episode_id), _arg(argv, "--candidate")):
        for scene in cand.get("scenes", []):
            if only and scene.get("id") != only:
                continue
            clips = scene.get("clips") or []
            out = d / clip_video_rel(cand["id"], clips[0]["id"]) if clips else None
            if resume and out and out.is_file() and out.stat().st_size > 0:
                continue
            audio = d / scene_audio_rel(cand["id"], scene["id"])
            if not audio.is_file():
                return _wan_audio_sum(scenes, argv)
            scenes.append(parts("s2v", _wav_s(audio)))
    return _wan_audio_sum(scenes, argv)


def _wan_audio_sum(scenes: list[int], argv: list[str]) -> tuple[int, int]:
    top = _limit(argv)
    return 0, sum(scenes[:top] if top is not None else scenes)


def _reklamy(episode_id: str, argv: list[str]) -> tuple[int, int]:
    from src.reklamy import k9_video, store
    req = store.read_video(episode_id).get("request") or {}
    plans = {p["id"]: p for p in k9_video.scene_plan(episode_id)}
    wanted = [s for s in (req.get("scenes") or list(plans)) if s in plans]
    if req.get("mode") == "generate" and req.get("only_stale", True):
        current = {s["id"]: s for s in k9_video.view(episode_id)["scenes"]}
        wanted = [s for s in wanted if current[s]["issues"]]
    count = {"i2v": 0, "s2v": 0}
    for s in wanted:
        count[plans[s]["kind"]] += parts(plans[s]["kind"], plans[s]["length_s"])
    return count["i2v"], count["s2v"]


def _film(episode_id: str, argv: list[str]) -> tuple[int, int]:
    from src.film import store
    from src.film.m5_frames import select_shots
    split = lambda v: [x for x in (v or "").split(",") if x]
    scenes, only = split(_arg(argv, "--scene")), split(_arg(argv, "--only"))
    d, count = store.episode_dir(episode_id), {"i2v": 0, "s2v": 0}
    for sh in select_shots(store.read_scenes(episode_id), scenes, only):
        if "--force" in argv or only or not (d / store.video_rel(sh["id"])).is_file():
            kind = store.video_kind(sh)
            count[kind] += parts(kind, sh["duration_s"])
    return count["i2v"], count["s2v"]


COUNTERS = {"F6": _dialog, "F6n": _dialog, "R6": _reels, "W6": _wan_audio, "K9": _reklamy, "M7": _film}


def _with_video(phase: str, argv: list[str]) -> bool:
    video, first_flag, last_flag, order = ORCHESTRATORS[phase]
    first, last = _arg(argv, first_flag) or order[0], _arg(argv, last_flag) or order[-1]
    if first not in order or last not in order:
        return True
    return order.index(first) <= order.index(video) <= order.index(last)


def _tasks(n: int) -> str:
    if n == 1:
        return "1 płatne zadanie"
    few = n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14)
    return f"{n} płatne zadania" if few else f"{n} płatnych zadań"


def unknown_message() -> str:
    return ("Wideo pójdzie przez płatne API (fal.ai). Liczby zadań nie da się podać przed startem — "
            "zależy od ujęć, które powstaną po drodze; zobaczysz ją w logu fazy wideo. Kontynuować?")


def gate(phase: str, episode_id: str, argv: list[str] | None) -> None:
    if CONFIRMED.get() or not (phase in COUNTERS or phase in ORCHESTRATORS) or not backends.is_api("video"):
        return
    argv = list(argv or [])
    if phase in ORCHESTRATORS:
        if _with_video(phase, argv):
            raise NeedsConfirm(unknown_message(), None)
        return
    try:
        i2v, s2v = COUNTERS[phase](episode_id, argv)
    except Exception as exc:
        raise NeedsConfirm("Wideo pójdzie przez płatne API (fal.ai). Nie udało się policzyć zadań "
                           f"({type(exc).__name__}: {exc}) — liczba będzie w logu fazy. Kontynuować?", None) from exc
    if not i2v + s2v:
        return
    model = backends.read()["video"]
    detail = " i ".join(x for x in (f"{i2v} z klatki ({model['i2v_model']})" if i2v else "",
                                    f"{s2v} z mową ({model['s2v_model']})" if s2v else "") if x)
    raise NeedsConfirm(f"Wideo pójdzie przez płatne API (fal.ai): {_tasks(i2v + s2v)} — {detail}. "
                       "Ujęcie dłuższe niż limit modelu liczy się jako kilka zadań. Kontynuować?", i2v + s2v)
