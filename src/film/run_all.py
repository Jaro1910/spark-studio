from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from src.common import strata
from src.common.errors import PipelineStopError, hard_stop

PHASE = "MALL"
REPO_ROOT = Path(__file__).resolve().parents[2]
PHASES = [("M1", "src.film.m1_analysis", "analiza"), ("M2", "src.film.m2_shots", "ujęcia"),
          ("M3", "src.film.m3_characters", "portrety postaci"), ("M4", "src.film.m4_voices", "głosy i kwestie"),
          ("M5", "src.film.m5_frames", "klatki"), ("M6", "src.film.m6_motion", "opis ruchu"),
          ("M7", "src.film.m7_video", "wideo"), ("M8", "src.film.m8_audio", "efekty i muzyka"),
          ("M9", "src.film.m9_assembly", "upscale i montaż")]
ORDER = [p[0] for p in PHASES]


def run(episode_id: str, first: str, last: str) -> int:
    for name in (first, last):
        if name not in ORDER:
            hard_stop(PHASE, "faza", name, f"dozwolone: {', '.join(ORDER)}")
    if ORDER.index(first) > ORDER.index(last):
        hard_stop(PHASE, "zakres faz", f"{first}..{last}", "faza początkowa jest po końcowej")
    todo = PHASES[ORDER.index(first):ORDER.index(last) + 1]
    llm = None
    try:
        for i, (name, module, title) in enumerate(todo):
            print(f"\n===== {name} · {title} =====", flush=True)
            start = time.time()
            if name == "M1" and i + 1 < len(todo) and llm is None:
                llm = strata.start(PHASE)
            code = subprocess.run([sys.executable, "-m", module, episode_id], cwd=str(REPO_ROOT)).returncode
            if name == "M2" or code != 0:
                strata.stop(llm, PHASE)
                llm = None
            if code != 0:
                hard_stop(PHASE, name, code, f"faza {name} ({title}) zakończyła się błędem — log powyżej")
            print(f"===== {name} gotowe ({(time.time() - start) / 60:.1f} min) =====", flush=True)
    finally:
        strata.stop(llm, PHASE)
    print(f"[{PHASE}] OK", flush=True)
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — wszystkie fazy po kolei")
    ap.add_argument("episode_id")
    ap.add_argument("--from", dest="first", default="M1")
    ap.add_argument("--to", dest="last", default="M9")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id, args.first, args.last))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
