from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.episodes import candidates_path, episode_dir, read_candidates
from src.common.venvs import venv_python

REPO_ROOT = Path(__file__).resolve().parents[2]
_WAN_PYTHON = venv_python(REPO_ROOT / "venv-wan")
_MAIN_PYTHON = venv_python(REPO_ROOT / "venv")

PHASE_ORDER = ("R1", "R3P", "R4", "R5", "R6E", "R6", "R7")

DEFAULT_ENGINE = "wan"
R6_MODULE_BY_ENGINE = {
    "wan": "src.reels.r6_wan",
}
R6_PYTHON_BY_ENGINE = {
    "wan": str(_WAN_PYTHON),
}

PHASE_MODULES = {
    "R1": "src.reels.r1_analysis",
    "R3P": "src.reels.r3_pool",
    "R4": "src.reels.r4_tts",
    "R5": "src.reels.r5_motion",
    "R6E": "src.reels.r6_embed",
    "R6": "src.reels.r6_wan",
    "R7": "src.reels.r7_assembly",
}

ACCEPTS_CANDIDATE = ("R3P", "R4", "R5", "R6E", "R6", "R7")

PHASE_PYTHON = {"R6": str(_WAN_PYTHON)}

WAN_ENV = {"PYTORCH_CUDA_ALLOC_CONF": "max_split_size_mb:128",
           "PYTHONIOENCODING": "utf-8"}


def resolve_engine(engine: str | None) -> str:
    if engine is None:
        try:
            engine = (load_config().get("reels_video") or {}).get("engine")
        except Exception:
            engine = None
    engine = str(engine or DEFAULT_ENGINE).strip().lower()
    if engine not in R6_MODULE_BY_ENGINE:
        hard_stop("RUN", "engine", engine,
                  f"dozwolone: {', '.join(sorted(R6_MODULE_BY_ENGINE))}")
    return engine


def _interpreter(phase: str, engine: str = DEFAULT_ENGINE) -> str:
    if phase == "R6":
        path = R6_PYTHON_BY_ENGINE[engine]
        if not Path(path).exists():
            hard_stop("RUN", f"venv dla R6 ({engine})", path,
                      "brakuje interpretera dla tego silnika — czy "
                      f"venv-{engine} istnieje?")
        return path
    explicit = PHASE_PYTHON.get(phase)
    if explicit:
        if not Path(explicit).exists():
            hard_stop("RUN", f"venv dla {phase}", explicit,
                      "brakuje interpretera dla tej fazy — czy venv-wan istnieje?")
        return explicit
    if _MAIN_PYTHON.exists():
        return str(_MAIN_PYTHON)
    return sys.executable


def _run_phase(phase: str, episode_id: str, extra: list[str],
               engine: str = DEFAULT_ENGINE) -> None:
    import os

    module = R6_MODULE_BY_ENGINE[engine] if phase == "R6" else PHASE_MODULES[phase]
    cmd = [_interpreter(phase, engine), "-m", module, episode_id, *extra]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if phase == "R6":
        env.update(WAN_ENV)

    print(f"\n{'=' * 62}\n=== {phase}  ({' '.join(cmd[1:])})\n{'=' * 62}", flush=True)
    started = time.time()
    result = subprocess.run(cmd, cwd=str(REPO_ROOT), env=env)
    took = time.time() - started
    if result.returncode != 0:
        hard_stop("RUN", phase, result.returncode,
                  f"faza zakończyła się błędem po {took:.0f}s — łańcuch "
                  "zatrzymany, kolejne fazy NIE zostały odpalone")
    print(f"=== {phase} OK ({took:.0f}s)", flush=True)


def ensure_candidate(episode_id: str, candidate_id: str | None) -> str | None:
    data = read_candidates(episode_id)
    cands = data.get("candidates", [])
    if not cands:
        hard_stop("RUN", "candidates", episode_id,
                  "R1 nie zwróciło żadnego kandydata")

    if candidate_id:
        if not any(c.get("id") == candidate_id for c in cands):
            hard_stop("RUN", "candidate_id", candidate_id,
                      f"brak takiego kandydata (są: {[c.get('id') for c in cands]})")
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
    print(f"[RUN] UWAGA: nikt nie był zatwierdzony — automatycznie biorę "
          f"PIERWSZEGO kandydata {first['id']} ({first.get('title')}) "
          f"z hookiem 0. Chcesz innego: --candidate cX albo zatwierdź "
          f"ręcznie w karcie R1.", flush=True)
    return first["id"]


def run_all(
    episode_id: str,
    candidate_id: str | None = None,
    assembly: str = "full",
    from_phase: str = "R1",
    to_phase: str = "R7",
    min_candidates: int | None = None,
    max_candidates: int | None = None,
    engine: str | None = None,
    audio_sync: bool = False,
) -> None:
    if not episode_dir(episode_id).exists():
        hard_stop("RUN", "episode_id", episode_id, "nie znaleziono odcinka Rolki")
    if from_phase not in PHASE_ORDER or to_phase not in PHASE_ORDER:
        hard_stop("RUN", "zakres faz", f"{from_phase}..{to_phase}",
                  f"dozwolone: {', '.join(PHASE_ORDER)}")
    start_i = PHASE_ORDER.index(from_phase)
    end_i = PHASE_ORDER.index(to_phase)
    if start_i > end_i:
        hard_stop("RUN", "zakres faz", f"{from_phase}..{to_phase}",
                  "faza początkowa jest po końcowej")
    if assembly not in ("full", "scenes", "both"):
        hard_stop("RUN", "assembly", assembly, "dozwolone: full, scenes, both")

    engine = resolve_engine(engine)
    todo = list(PHASE_ORDER[start_i:end_i + 1])
    print(f"[RUN] odcinek {episode_id} | fazy: {' -> '.join(todo)} | "
          f"montaż: {assembly} | silnik R6: {engine}", flush=True)
    started = time.time()

    resolved_candidate = candidate_id
    for phase in todo:
        extra: list[str] = []

        if phase == "R1":
            if min_candidates is not None:
                extra += ["--min-candidates", str(min_candidates)]
            if max_candidates is not None:
                extra += ["--max-candidates", str(max_candidates)]
            _run_phase(phase, episode_id, extra, engine)
            resolved_candidate = ensure_candidate(episode_id, candidate_id)
            continue

        if resolved_candidate is None and phase == todo[0]:
            resolved_candidate = ensure_candidate(episode_id, candidate_id)

        if resolved_candidate and phase in ACCEPTS_CANDIDATE:
            extra += ["--candidate", resolved_candidate]

        if phase == "R7":
            if assembly in ("scenes", "both"):
                _run_phase(phase, episode_id, extra + ["--scenes-only"], engine)
            if assembly in ("full", "both"):
                _run_phase(phase, episode_id, extra, engine)
            continue

        _run_phase(phase, episode_id, extra, engine)

    took = time.time() - started
    ep_dir = episode_dir(episode_id)
    print(f"\n[RUN] GOTOWE — cały pipeline w {took / 60:.1f} min.", flush=True)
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
        description="Rolki FB — cały pipeline R1..R7 jednym poleceniem")
    parser.add_argument("episode_id", help="ID odcinka Rolki")
    parser.add_argument("--candidate", default=None,
                        help="licz tego kandydata (domyślnie: zatwierdzeni, "
                             "a gdy nikt nie jest — pierwszy, automatycznie)")
    parser.add_argument("--assembly", default="full", choices=("full", "scenes", "both"),
                        help="full = gotowa rolka; scenes = same segmenty scen; "
                             "both = jedno i drugie")
    parser.add_argument("--from-phase", default="R1", choices=PHASE_ORDER)
    parser.add_argument("--to-phase", default="R7", choices=PHASE_ORDER)
    parser.add_argument("--min-candidates", type=int, default=None)
    parser.add_argument("--max-candidates", type=int, default=None)
    parser.add_argument("--engine", default=None, choices=("wan",),
                        help="silnik R6 — tylko wan (parametr zostaje dla zgodności)")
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
            engine=args.engine,
            audio_sync=False,
        )
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
