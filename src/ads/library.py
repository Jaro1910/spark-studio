from __future__ import annotations

from pathlib import Path

import yaml

from src.common.errors import hard_stop

CONFIG_DIR = Path(__file__).resolve().parent.parent.parent / "config"


def _load(name: str) -> dict:
    path = CONFIG_DIR / name
    if not path.is_file():
        hard_stop("ADS", "config", str(path), "brak pliku — jest w paczce trybu Reklamy")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def capabilities_text() -> str:
    lines = []
    for t in _load("ads_capabilities.yaml").get("tools") or []:
        lines.append(f"- {t['name']}: {t['what']}\n  strengths: {t.get('strengths', '')}\n  limits: {t.get('limits', '')}")
    return "\n".join(lines)


def hook_examples_text() -> str:
    lines = []
    for e in _load("ads_hook_examples.yaml").get("examples") or []:
        lines.append(f"- [{e.get('language', '?')}] \"{e['spoken']}\"\n  seen: {e.get('visual', '')}\n"
                     f"  why it works: {e.get('why', '')}")
    return "\n".join(lines)
