from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.cultures import DEFAULT_CULTURE, is_valid_culture, list_cultures
from src.common.project_paths import PodcastPaths, new_podcast_paths

SUPPORTED_EXTENSIONS = {".docx", ".txt", ".md"}


def extract_text(input_path: Path) -> str:
    ext = input_path.suffix.lower()

    if ext not in SUPPORTED_EXTENSIONS:
        hard_stop(
            phase="F0",
            field="input_file.extension",
            value=ext,
            reason=f"nieobsługiwane rozszerzenie, dozwolone: {sorted(SUPPORTED_EXTENSIONS)}",
        )

    if ext == ".docx":
        return _extract_docx(input_path)
    return _extract_plain_text(input_path)


def _extract_plain_text(input_path: Path) -> str:
    try:
        return input_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return input_path.read_text(encoding="cp1250", errors="replace")


def _extract_docx(input_path: Path) -> str:
    try:
        import docx
    except ImportError:
        hard_stop(
            phase="F0",
            field="dependency",
            value="python-docx",
            reason="pakiet 'python-docx' nie jest zainstalowany (pip install python-docx)",
        )

    document = docx.Document(str(input_path))
    paragraphs = [p.text for p in document.paragraphs]
    text = "\n".join(paragraphs)
    return text


def validate_source_text(source_text: str) -> None:
    if not source_text or not source_text.strip():
        hard_stop(
            phase="F0",
            field="source_text",
            value=source_text,
            reason="pole jest puste po ekstrakcji — sprawdź czy plik wejściowy zawiera tekst",
        )


def validate_language_field(field_name: str, value: str, allowed: list[str]) -> None:
    if value not in allowed:
        hard_stop(
            phase="F0",
            field=field_name,
            value=value,
            reason=f"wartość poza dozwoloną listą: {allowed}",
        )


def validate_culture(culture: str) -> None:
    if not is_valid_culture(culture):
        hard_stop(
            phase="F0",
            field="culture",
            value=culture,
            reason=(
                "nieznana kultura — dozwolone: "
                f"{[c['id'] for c in list_cultures()]}"
            ),
        )


def validate_title(title: str) -> None:
    if not title or not title.strip():
        hard_stop(
            phase="F0",
            field="title",
            value=title,
            reason="tytuł odcinka jest wymagany (używany do podcast_id i slug)",
        )


def build_source_json(
    title: str,
    source_language: str,
    language: str,
    source_text: str,
    culture: str,
) -> dict:
    return {
        "title": title,
        "source_language": source_language,
        "language": language,
        "culture": culture,
        "source_text": source_text,
    }


def build_meta_json(
    podcast_id: str,
    input_path: Path,
    started_at: datetime,
    finished_at: datetime,
    culture: str = DEFAULT_CULTURE,
) -> dict:
    return {
        "podcast_id": podcast_id,
        "phases": [
            {
                "phase": "F0",
                "model": None,
                "parameters": {
                    "input_file": str(input_path),
                    "input_extension": input_path.suffix.lower(),
                    "culture": culture,
                },
                "started_at": started_at.isoformat(),
                "finished_at": finished_at.isoformat(),
                "output_hash": None,
            }
        ],
    }


def append_phase_meta(meta_path: Path, phase_entry: dict) -> None:
    with meta_path.open("r", encoding="utf-8") as f:
        meta = json.load(f)
    meta["phases"].append(phase_entry)
    with meta_path.open("w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def run_f0(
    input_file: str,
    title: str,
    source_language: str,
    language: str,
    culture: str = DEFAULT_CULTURE,
) -> PodcastPaths:
    started_at = datetime.now(timezone.utc)
    cfg = load_config()
    allowed_languages = cfg["validation"]["allowed_languages"]

    input_path = Path(input_file)
    if not input_path.exists():
        hard_stop(
            phase="F0",
            field="input_file",
            value=input_file,
            reason="plik nie istnieje na podanej ścieżce",
        )

    validate_title(title)
    validate_culture(culture)

    source_text = extract_text(input_path)
    validate_source_text(source_text)
    validate_language_field("source_language", source_language, allowed_languages)
    validate_language_field("language", language, allowed_languages)

    paths = new_podcast_paths(title, now=started_at)
    paths.create_tree()

    source_data = build_source_json(title, source_language, language, source_text, culture)
    with paths.source_json.open("w", encoding="utf-8") as f:
        json.dump(source_data, f, ensure_ascii=False, indent=2)

    original_copy = paths.source_original(input_path.suffix)
    original_copy.write_bytes(input_path.read_bytes())

    finished_at = datetime.now(timezone.utc)

    meta_data = build_meta_json(paths.podcast_id, input_path, started_at, finished_at, culture)
    with paths.meta_json.open("w", encoding="utf-8") as f:
        json.dump(meta_data, f, ensure_ascii=False, indent=2)

    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description="F0 — Ingest & walidacja")
    parser.add_argument("input_file", help="Ścieżka do pliku .docx/.txt/.md")
    parser.add_argument("--title", required=True, help="Tytuł odcinka")
    parser.add_argument("--source-language", required=True, help="Język tekstu źródłowego")
    parser.add_argument("--language", required=True, help="Docelowy język dialogu/TTS")
    parser.add_argument(
        "--culture", default=DEFAULT_CULTURE,
        help="Kultura odcinka (profile kulturowe, src/common/cultures.py): "
             + ", ".join(c["id"] for c in list_cultures()),
    )
    args = parser.parse_args()

    try:
        paths = run_f0(
            input_file=args.input_file,
            title=args.title,
            source_language=args.source_language,
            language=args.language,
            culture=args.culture,
        )
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)

    print(f"PODCAST_ID={paths.podcast_id}")
    print(f"Drzewo folderów: {paths.root}")


if __name__ == "__main__":
    main()
