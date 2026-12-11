from __future__ import annotations

import os
from pathlib import Path


def venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return Path(venv_dir) / "Scripts" / "python.exe"
    return Path(venv_dir) / "bin" / "python"
