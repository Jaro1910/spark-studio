from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass


@dataclass
class PhaseSpec:

    name: str
    module: str
    extra_args: list[str]
    python_executable: str | None = None


PHASE_ORDER: list[str] = ["F0", "F1", "F2", "F3", "F4", "F5", "F6", "F7"]


def run_phase(spec: PhaseSpec) -> int:
    interpreter = spec.python_executable or sys.executable
    cmd = [interpreter, "-m", spec.module, *spec.extra_args]
    print(f"\n=== Start {spec.name} ({spec.module}) ===", flush=True)

    result = subprocess.run(cmd)

    if result.returncode != 0:
        print(
            f"\n!!! {spec.name} zakończona kodem {result.returncode} — "
            f"HARD-STOP, dalsze fazy NIE są odpalane.",
            file=sys.stderr,
            flush=True,
        )
    else:
        print(f"=== {spec.name} OK ===", flush=True)

    return result.returncode


def run_pipeline(specs: list[PhaseSpec]) -> int:
    for spec in specs:
        code = run_phase(spec)
        if code != 0:
            return code
    return 0
