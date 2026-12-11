from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.project_paths import existing_podcast_paths
from src.common import llm_client

from src.phases.f4_motion_prompts import compute_target_n

DEBUG_DUMP_DIR = Path("debug_dumps") / "f4n_split"


def _dump_raw_response(scene_index: int, raw_response: str) -> None:
    try:
        DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        (DEBUG_DUMP_DIR / f"scene{scene_index}_{timestamp}.json").write_text(
            raw_response, encoding="utf-8"
        )
    except OSError:
        pass


F4_SPLIT_SYSTEM_PROMPT = (
    "Jesteś asystentem dzielącym zdania narracji historycznej na krótsze "
    "fragmenty do animacji wideo. Każdy fragment, który wydzielisz, "
    "odpowiada ~5 sekundom mówienia i będzie zilustrowany WŁASNYM obrazem."
)


def _build_split_prompt(scene_text: str, target_n: int) -> str:
    return (
        f"Podziel poniższe zdanie na DOKŁADNIE {target_n} fragment(y/ów), "
        "w kolejności, w jakiej występują w zdaniu. Dziel po naturalnych "
        "granicach frazy (przecinek, spójnik, pauza), NIE w środku słowa "
        "czy frazy, która nie ma sensu samodzielnie. Połączenie wszystkich "
        "fragmentów z powrotem w kolejności MUSI dać oryginalne zdanie "
        "(dozwolone tylko usunięcie/dodanie białych znaków na granicach, "
        "NIE zmiana ani jednego słowa).\n\n"
        f"Jeśli zdanie jest bardzo krótkie i {target_n} sensownych "
        "podziałów nie da się zrobić, podziel tak dobrze jak się da — "
        "krótsze/nierówne fragmenty są OK, ważne żeby żadne słowo nie "
        "zginęło i kolejność była zachowana.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"fragments": ["fragment 1", "fragment 2", ...]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- ZDANIE DO PODZIAŁU ---\n"
        f"{scene_text}"
    )


def _fragments_cover_original_text(fragments: list[str], original: str) -> bool:
    joined = " ".join(fragments)
    return joined.split() == original.split()


def split_proportionally_by_words(scene_text: str, target_n: int) -> list[str]:
    words = scene_text.split()
    if not words:
        return [scene_text]
    effective_n = min(target_n, len(words))
    base, remainder = divmod(len(words), effective_n)
    fragments = []
    pos = 0
    for i in range(effective_n):
        size = base + (1 if i < remainder else 0)
        fragments.append(" ".join(words[pos:pos + size]))
        pos += size
    return fragments


def generate_split_for_scene(
    scene_text: str,
    target_n: int,
    scene_index: int = -1,
) -> list[str]:
    if target_n <= 1:
        return [scene_text]

    prompt = _build_split_prompt(scene_text, target_n)
    raw_response = llm_client.generate(
        prompt=prompt,
        system=F4_SPLIT_SYSTEM_PROMPT,
        json_mode=True,
        stage="f4n_split",
    )
    _dump_raw_response(scene_index, raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        print(
            f"  [F4-split] UWAGA: scena {scene_index} — odpowiedź LLM nie "
            f"jest poprawnym JSON-em ({exc}), fallback na podział proporcjonalny"
        )
        return split_proportionally_by_words(scene_text, target_n)

    fragments = parsed.get("fragments")
    if not isinstance(fragments, list) or not fragments:
        print(
            f"  [F4-split] UWAGA: scena {scene_index} — pole 'fragments' "
            "nieobecne/nie jest listą, fallback na podział proporcjonalny"
        )
        return split_proportionally_by_words(scene_text, target_n)

    fragments = [str(f).strip() for f in fragments if str(f).strip()]

    if len(fragments) != target_n:
        print(
            f"  [F4-split] UWAGA: scena {scene_index} — LLM zwróciło "
            f"{len(fragments)} fragmentów, potrzeba {target_n}, fallback "
            "na podział proporcjonalny"
        )
        return split_proportionally_by_words(scene_text, target_n)

    if not _fragments_cover_original_text(fragments, scene_text):
        print(
            f"  [F4-split] UWAGA: scena {scene_index} — fragmenty LLM nie "
            "pokrywają oryginalnego tekstu 1:1 (zgubione/zmienione słowo), "
            "fallback na podział proporcjonalny"
        )
        return split_proportionally_by_words(scene_text, target_n)

    return fragments


def run_f4n_split(podcast_id: str) -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    else:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, AttributeError):
            pass

    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    motion_cfg = cfg["motion_prompts"]
    target_segment_s = motion_cfg["target_segment_s"]

    if not paths.scenes_json.exists():
        hard_stop(
            phase="F4-split",
            field="scenario/scenes.json",
            value=str(paths.scenes_json),
            reason="plik nie istnieje — czy F1n zakończyło się poprawnie?",
        )

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)

    scenes = data.get("scenes", [])
    if not scenes:
        hard_stop(phase="F4-split", field="scenes_json.scenes", value="[]", reason="brak scen")

    for scene in scenes:
        idx = scene["scene_index"]
        duration_s = scene.get("duration_s")
        if duration_s is None:
            hard_stop(
                phase="F4-split",
                field=f"scenes[{idx}].duration_s",
                value=duration_s,
                reason="brak duration_s — czy F3n (TTS) zakończyło się dla tej sceny? "
                       "F4-split MUSI być wywołane PO F3n.",
            )

        target_n = compute_target_n(float(duration_s), target_segment_s)
        print(f"[F4-split] scena {idx}/{len(scenes)} (duration_s={duration_s:.2f}, "
              f"target_n={target_n})...", flush=True)

        fragments = generate_split_for_scene(scene["text"], target_n, scene_index=idx)

        scene["subscenes"] = [
            {
                "subscene_index": i,
                "text_fragment": fragment,
                "visual_description": None,
                "image_path": None,
                "motion_effect": None,
                "motion_prompt": None,
            }
            for i, fragment in enumerate(fragments)
        ]
        print(f"  {len(fragments)} pod-fragmentów", flush=True)

    with paths.scenes_json.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print("\nF4-split — gotowe.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="F4-split — Podział sceny na pod-fragmenty ~5s (tryb Rolki)")
    parser.add_argument("podcast_id")
    args = parser.parse_args()

    try:
        run_f4n_split(args.podcast_id)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
