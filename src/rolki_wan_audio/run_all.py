from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.rolki_wan_audio.episodes import candidates_path, episode_dir, read_candidates
from src.common.venvs import venv_python

REPO_ROOT = Path(__file__).resolve().parents[2]
_MAIN_PYTHON = venv_python(REPO_ROOT / "venv")

PHASE_ORDER = ("W1", "W3", "W4", "W5", "W6", "W7")

PHASE_MODULES = {
    "W1": "src.rolki_wan_audio.w1_analysis",
    "W3": "src.rolki_wan_audio.w3_pool",
    "W4": "src.rolki_wan_audio.w4_tts",
    "W5": "src.rolki_wan_audio.w5_prompt",
    "W6": "src.rolki_wan_audio.w6_s2v",
    "W7": "src.rolki_wan_audio.w7_assembly",
}

ACCEPTS_CANDIDATE = ("W3", "W4", "W5", "W6", "W7")

PHASE_PYTHON: dict[str, str] = {}


def _interpreter(phase: str) -> str:
    explicit = PHASE_PYTHON.get(phase)
    if explicit:
        if not Path(explicit).exists():
            hard_stop("RUN", f"venv dla {phase}", explicit,
                      "brakuje interpretera dla tej fazy")
        return explicit
    if _MAIN_PYTHON.exists():
        return str(_MAIN_PYTHON)
    return sys.executable


def _run_phase(phase: str, episode_id: str, extra: list[str]) -> None:
    import os

    module = PHASE_MODULES[phase]
    cmd = [_interpreter(phase), "-m", module, episode_id, *extra]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    print(f"\n{'=' * 62}\n=== {phase}  ({' '.join(cmd[1:])})\n{'=' * 62}", flush=True)
    started = time.time()
    result = subprocess.run(cmd, cwd=str(REPO_ROOT), env=env)
    took = time.time() - started
    if result.returncode != 0:
        hard_stop("RUN", phase, result.returncode,
                  f"faza zakonczyla sie bledem po {took:.0f}s — lancuch "
                  "zatrzymany, kolejne fazy NIE zostaly odpalone")
    print(f"=== {phase} OK ({took:.0f}s)", flush=True)


def ensure_candidate(episode_id: str, candidate_id: str | None) -> str | None:
    data = read_candidates(episode_id)
    cands = data.get("candidates", [])
    if not cands:
        hard_stop("RUN", "candidates", episode_id, "W1 nie zwrocilo zadnego kandydata")

    if candidate_id:
        if not any(c.get("id") == candidate_id for c in cands):
            hard_stop("RUN", "candidate_id", candidate_id,
                      f"brak takiego kandydata (sa: {[c.get('id') for c in cands]})")
        return candidate_id

    approved = [c for c in cands if c.get("production_status") == "approved"]
    if approved:
        print(f"[RUN] zatwierdzeni kandydaci: "
              f"{', '.join(c['id'] for c in approved)}", flush=True)
        return None

    first = cands[0]
    first["production_status"] = "approved"
    if not isinstance(first.get("selected_hook_index"), int):
        first["selected_hook_index"] = 0
    candidates_path(episode_id).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[RUN] UWAGA: nikt nie byl zatwierdzony — automatycznie biore "
          f"PIERWSZEGO kandydata {first['id']} ({first.get('title')}) "
          f"z hookiem 0. Chcesz innego: --candidate cX albo zatwierdz "
          f"recznie w karcie W1.", flush=True)
    return first["id"]


def run_all(
    episode_id: str,
    candidate_id: str | None = None,
    assembly: str = "full",
    from_phase: str = "W1",
    to_phase: str = "W7",
    min_candidates: int | None = None,
    max_candidates: int | None = None,
    keyframe_source: str = "pool",
) -> None:
    if not episode_dir(episode_id).exists():
        hard_stop("RUN", "episode_id", episode_id, "nie znaleziono odcinka Wan Audio")
    if from_phase not in PHASE_ORDER or to_phase not in PHASE_ORDER:
        hard_stop("RUN", "zakres faz", f"{from_phase}..{to_phase}",
                  f"dozwolone: {', '.join(PHASE_ORDER)}")
    start_i = PHASE_ORDER.index(from_phase)
    end_i = PHASE_ORDER.index(to_phase)
    if start_i > end_i:
        hard_stop("RUN", "zakres faz", f"{from_phase}..{to_phase}",
                  "faza poczatkowa jest po koncowej")
    if assembly not in ("full", "scenes", "both"):
        hard_stop("RUN", "assembly", assembly, "dozwolone: full, scenes, both")
    if keyframe_source not in ("pool", "gemini"):
        hard_stop("RUN", "keyframe_source", keyframe_source, "dozwolone: pool, gemini")

    todo = list(PHASE_ORDER[start_i:end_i + 1])
    print(f"[RUN] odcinek {episode_id} | fazy: {' -> '.join(todo)} | "
          f"montaz: {assembly} | silnik: S2V (jedyny) | "
          f"keyframes: {keyframe_source}", flush=True)
    started = time.time()

    resolved_candidate = candidate_id
    for phase in todo:
        extra: list[str] = []

        if phase == "W1":
            if min_candidates is not None:
                extra += ["--min-candidates", str(min_candidates)]
            if max_candidates is not None:
                extra += ["--max-candidates", str(max_candidates)]
            _run_phase(phase, episode_id, extra)
            resolved_candidate = ensure_candidate(episode_id, candidate_id)
            continue

        if resolved_candidate is None and phase == todo[0]:
            resolved_candidate = ensure_candidate(episode_id, candidate_id)

        if resolved_candidate and phase in ACCEPTS_CANDIDATE:
            extra += ["--candidate", resolved_candidate]

        if phase == "W3":
            if keyframe_source == "gemini":
                _run_phase("W2", episode_id, extra)
                _run_phase("W3G", episode_id, extra)
            else:
                _run_phase(phase, episode_id, extra)
            continue

        if phase == "W7":
            if assembly in ("scenes", "both"):
                _run_phase(phase, episode_id, extra + ["--scenes-only"])
            if assembly in ("full", "both"):
                _run_phase(phase, episode_id, extra)
            continue

        _run_phase(phase, episode_id, extra)

    took = time.time() - started
    ep_dir = episode_dir(episode_id)
    print(f"\n[RUN] GOTOWE — caly pipeline w {took / 60:.1f} min.", flush=True)
    if assembly in ("full", "both"):
        finals = sorted((ep_dir / "final").glob("*.mp4")) if (ep_dir / "final").exists() else []
        for f in finals:
            print(f"[RUN]   rolka: {f}", flush=True)
    if assembly in ("scenes", "both"):
        segs = list((ep_dir / "segments").rglob("*.mp4")) if (ep_dir / "segments").exists() else []
        print(f"[RUN]   segmenty scen: {len(segs)} -> {ep_dir / 'segments'}", flush=True)


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Rolki Wan Audio — caly pipeline W1..W7 jednym poleceniem")
    parser.add_argument("episode_id", help="ID odcinka Wan Audio")
    parser.add_argument("--candidate", default=None,
                        help="licz tego kandydata (domyslnie: zatwierdzeni, "
                             "a gdy nikt nie jest — pierwszy, automatycznie)")
    parser.add_argument("--assembly", default="full", choices=("full", "scenes", "both"),
                        help="full = gotowa rolka; scenes = same segmenty scen; "
                             "both = jedno i drugie")
    parser.add_argument("--from-phase", default="W1", choices=PHASE_ORDER)
    parser.add_argument("--to-phase", default="W7", choices=PHASE_ORDER)
    parser.add_argument("--min-candidates", type=int, default=None)
    parser.add_argument("--max-candidates", type=int, default=None)
    parser.add_argument("--keyframe-source", default="pool", choices=("pool", "gemini"),
                        help="pool = losowanie z puli kultury (domyslne, bez kosztu "
                             "API); gemini = W2 (opis) + W3G (generacja Gemini per scena)")
    args = parser.parse_args()
    try:
        run_all(
            args.episode_id,
            candidate_id=args.candidate,
            assembly=args.assembly,
            from_phase=args.from_phase,
            to_phase=args.to_phase,
            min_candidates=args.min_candidates,
            max_candidates=args.max_candidates,
            keyframe_source=args.keyframe_source,
        )
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
