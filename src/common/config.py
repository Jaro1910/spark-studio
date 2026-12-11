from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "pipeline_config.yaml"

ENV_OVERRIDE_VAR = "PODCAST_PIPELINE_CONFIG"

ACTIVE_ID_VAR = "PODCAST_PIPELINE_ACTIVE_ID"

OVERRIDE_FILENAME = "config_override.yaml"

_cached_config: dict[str, Any] | None = None
_cached_for_id: str | None = None


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(force_reload: bool = False) -> dict[str, Any]:
    global _cached_config, _cached_for_id
    active_id = os.environ.get(ACTIVE_ID_VAR) or None

    if _cached_config is not None and not force_reload and _cached_for_id == active_id:
        return _cached_config

    config_path = Path(os.environ.get(ENV_OVERRIDE_VAR, DEFAULT_CONFIG_PATH))

    if not config_path.exists():
        raise FileNotFoundError(
            f"Nie znaleziono pliku konfiguracyjnego: {config_path}\n"
            f"Ustaw zmienną środowiskową {ENV_OVERRIDE_VAR} jeśli config "
            f"leży w innym miejscu."
        )

    with config_path.open("r", encoding="utf-8") as f:
        merged = yaml.safe_load(f)

    if active_id:
        override_path = Path(merged["paths"]["output_root"]) / active_id / OVERRIDE_FILENAME
        if override_path.exists():
            with override_path.open("r", encoding="utf-8") as f:
                override = yaml.safe_load(f) or {}
            if not isinstance(override, dict):
                raise yaml.YAMLError(
                    f"Plik nadpisań {override_path} musi być mapą (dict) na "
                    f"najwyższym poziomie, a jest {type(override).__name__}."
                )
            merged = _deep_merge(merged, override)

    _cached_config = merged
    _cached_for_id = active_id
    return merged


def get_output_root() -> Path:
    cfg = load_config()
    return Path(cfg["paths"]["output_root"])
