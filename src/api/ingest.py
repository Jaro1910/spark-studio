from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from src.common.config import load_config
from src.common.cultures import DEFAULT_CULTURE, list_cultures
from src.common.errors import PipelineStopError
from src.common.project_paths import PodcastPaths
from src.phases.f0_ingest import SUPPORTED_EXTENSIONS, run_f0


@dataclass
class IngestResult:
    podcast_id: str
    root: str


def get_allowed_languages() -> list[str]:
    cfg = load_config()
    return cfg["validation"]["allowed_languages"]


def get_allowed_cultures() -> list[dict[str, str]]:
    return list_cultures()


def get_supported_extensions() -> list[str]:
    return sorted(SUPPORTED_EXTENSIONS)


def ingest_upload(
    filename: str,
    content: bytes,
    title: str,
    source_language: str,
    target_language: str,
    culture: str = DEFAULT_CULTURE,
) -> IngestResult:
    suffix = Path(filename).suffix
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        paths: PodcastPaths = run_f0(
            input_file=tmp_path,
            title=title,
            source_language=source_language,
            language=target_language,
            culture=culture,
        )
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    return IngestResult(podcast_id=paths.podcast_id, root=str(paths.root))