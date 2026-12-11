from __future__ import annotations

from typing import Any

import yaml

from src.common.project_paths import existing_podcast_paths


def read_override(podcast_id: str) -> dict[str, Any]:
    paths = existing_podcast_paths(podcast_id)
    if not paths.root.exists():
        raise FileNotFoundError(f"Nie znaleziono odcinka: {podcast_id} ({paths.root})")
    override_path = paths.config_override_yaml
    if not override_path.exists():
        return {}
    with override_path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data or {}


def write_override(podcast_id: str, override: dict[str, Any]) -> None:
    if not isinstance(override, dict):
        raise ValueError(
            f"config_override musi być mapą (dict) na najwyższym poziomie, "
            f"a jest {type(override).__name__}."
        )
    paths = existing_podcast_paths(podcast_id)
    if not paths.root.exists():
        raise FileNotFoundError(f"Nie znaleziono odcinka: {podcast_id} ({paths.root})")
    paths.root.mkdir(parents=True, exist_ok=True)
    with paths.config_override_yaml.open("w", encoding="utf-8") as f:
        yaml.safe_dump(override, f, allow_unicode=True, sort_keys=False)


def delete_override(podcast_id: str) -> bool:
    paths = existing_podcast_paths(podcast_id)
    if not paths.root.exists():
        raise FileNotFoundError(f"Nie znaleziono odcinka: {podcast_id} ({paths.root})")
    override_path = paths.config_override_yaml
    if not override_path.exists():
        return False
    override_path.unlink()
    return True