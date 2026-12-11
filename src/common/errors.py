from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class StopReport:

    phase: str
    field: str
    value: Any
    reason: str

    def __str__(self) -> str:
        return (
            f"[HARD-STOP @ {self.phase}]\n"
            f"  pole:   {self.field}\n"
            f"  wartość: {self.value!r}\n"
            f"  powód:  {self.reason}"
        )


class PipelineStopError(Exception):

    def __init__(self, report: StopReport):
        self.report = report
        super().__init__(str(report))


def hard_stop(phase: str, field: str, value: Any, reason: str) -> None:
    raise PipelineStopError(StopReport(phase=phase, field=field, value=value, reason=reason))
