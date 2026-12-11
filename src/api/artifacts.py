from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from src.common.project_paths import PodcastPaths, existing_podcast_paths


@dataclass
class ArtifactEntry:
    name: str
    path: str
    relative_path: str
    exists: bool
    size_bytes: int | None
    modified_at: float | None


def _entry(root: Path, abs_path: Path) -> ArtifactEntry:
    exists = abs_path.exists()
    stat = abs_path.stat() if exists else None
    return ArtifactEntry(
        name=abs_path.name,
        path=str(abs_path),
        relative_path=str(abs_path.relative_to(root)),
        exists=exists,
        size_bytes=stat.st_size if stat else None,
        modified_at=stat.st_mtime if stat else None,
    )


def _list_dir(root: Path, dir_path: Path) -> list[ArtifactEntry]:
    if not dir_path.exists():
        return []
    return sorted(
        (_entry(root, p) for p in dir_path.iterdir() if p.is_file()),
        key=lambda e: e.name,
    )


@dataclass
class PodcastArtifacts:
    podcast_id: str
    raw: list[ArtifactEntry]
    scenario: list[ArtifactEntry]
    keyframes: list[ArtifactEntry]
    audio: list[ArtifactEntry]
    embeds: list[ArtifactEntry]
    clips: list[ArtifactEntry]
    final: list[ArtifactEntry]
    has_config_override: bool


def list_artifacts(podcast_id: str) -> PodcastArtifacts:
    paths: PodcastPaths = existing_podcast_paths(podcast_id)
    if not paths.root.exists():
        raise FileNotFoundError(f"Nie znaleziono odcinka: {podcast_id} ({paths.root})")

    root = paths.root
    return PodcastArtifacts(
        podcast_id=podcast_id,
        raw=_list_dir(root, paths.raw_dir),
        scenario=_list_dir(root, paths.scenario_dir),
        keyframes=_list_dir(root, paths.keyframes_dir),
        audio=_list_dir(root, paths.audio_dir),
        embeds=_list_dir(root, paths.embeds_dir),
        clips=_list_dir(root, paths.clips_dir),
        final=_list_dir(root, paths.final_dir),
        has_config_override=paths.config_override_yaml.exists(),
    )


def list_podcast_ids() -> list[str]:
    from src.common.config import get_output_root

    output_root = get_output_root()
    if not output_root.exists():
        return []
    return sorted(
        (p.name for p in output_root.iterdir() if p.is_dir()),
        reverse=True,
    )