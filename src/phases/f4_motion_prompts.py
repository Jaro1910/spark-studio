from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.project_paths import existing_podcast_paths
from src.common import llm_client

DEBUG_DUMP_DIR = Path("debug_dumps") / "f4_motion_prompts"


def _dump_raw_response(turn_index: int, speaker: str, raw_response: str) -> None:
    try:
        DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        filename = f"turn{turn_index}{speaker}_{timestamp}.json"
        (DEBUG_DUMP_DIR / filename).write_text(raw_response, encoding="utf-8")
    except OSError:
        pass


F4_SEGMENTATION_SYSTEM_PROMPT = (
    "Jesteś ekspertem do precyzyjnego segmentowania tekstu dla celów "
    "wideo. Twoja jedyna rola to PODZIELIĆ dany tekst na fragmenty, "
    "zachowując KAŻDE słowo, KAŻDY znak dokładnie takim jakim jest. "
    "Zero zmian, zero 'ulepszania', zero przeformułowań. Pracujesz "
    "z czystą segmentacją tekstu — nic więcej."
)


def compute_target_n(duration_s: float, target_segment_s: float) -> int:
    return max(1, math.ceil(duration_s / target_segment_s))


def _fallback_motion_prompt(fragment_text: str) -> str:
    text_stripped = fragment_text.strip()
    
    if not text_stripped or len(text_stripped) < 3:
        return "character pauses briefly and listens, locked-off static shot"
    
    if "?" in text_stripped:
        return "character pauses thoughtfully with a questioning expression, slow subtle camera push-in"
    
    if "!" in text_stripped:
        return "character nods with emphasis and conviction, slow subtle camera push-in"
    
    return "character pauses and waits for the next speaker, locked-off static shot"


def _create_generic_fallback_fragments(chunk_text: str, target_n: int) -> list[dict]:
    generic_prompts = [
        "character speaks calmly with subtle head movement, slow camera push-in",
        "character nods slightly while talking, gentle slow camera pan",
        "character looks toward the listener while speaking, locked-off static shot",
        "character speaks with a subtle facial expression, very slow dolly-in",
        "character tilts head slightly while talking, slow camera push-in",
        "character listens then resumes speaking, static camera",
        "character holds a calm posture while speaking, gentle slow zoom-in",
        "character maintains eye contact while talking, slow subtle camera move",
    ]
    
    words = chunk_text.split()
    words_per_fragment = max(1, len(words) // target_n)
    
    fragments = []
    for i in range(target_n):
        start_idx = i * words_per_fragment
        if i == target_n - 1:
            fragment_words = words[start_idx:]
        else:
            fragment_words = words[start_idx:start_idx + words_per_fragment]
        
        fragment_text = " ".join(fragment_words).strip()
        if fragment_text:
            prompt = generic_prompts[i % len(generic_prompts)]
            fragments.append({
                "fragment_text": fragment_text,
                "prompt": prompt
            })
    
    return fragments if fragments else [{
        "fragment_text": chunk_text,
        "prompt": "character speaks calmly with subtle head movement, slow camera push-in"
    }]


def _generate_default_motion_prompts(fragments: list[dict]) -> None:
    for fragment in fragments:
        motion_prompt = fragment.get("prompt", "").strip()
        if not motion_prompt:
            fragment["prompt"] = _fallback_motion_prompt(
                fragment.get("fragment_text", "")
            )


def _build_f4_prompt(chunk_text: str, duration_s: float, target_n: int, prompt_template: str) -> str:
    return (
        "WAŻNE: Twoja JEDYNA rola to PODZIELIĆ tekst na fragmenty.\n"
        "ZERO zmian tekstu. ZERO 'ulepszania' gramatyki. ZERO przeformułowań.\n"
        "KAŻDE słowo, KAŻDY znak musi być DOKŁADNIE takim jakim jest w oryginale.\n\n"
        "Poniżej jest pełny tekst jednej wypowiedzi (tury) z dialogu, "
        f"która w nagraniu audio trwa {duration_s} sekund. Podziel tekst "
        f"na ok. {target_n} fragmentów, każdy odpowiadający maksymalnie "
        "~5 sekundom naturalnego mówienia. Cięcia TYLKO na naturalnych granicach "
        "treści (koniec zdania albo frazy) — NIE w połowie słowa czy myśli. "
        f"Liczba fragmentów może się nieznacznie różnić od {target_n}, "
        "jeśli granice zdań nie dzielą się idealnie na równe części.\n\n"
        "PRZYKŁADY CO ROBIĆ I CO NIE ROBIĆ:\n"
        "  ✓ DOBRZE: \"Byliśmy tam wczoraj.\" → [\"Byliśmy tam\", \"wczoraj.\"]\n"
        "  ✗ ŹLE: \"Byliśmy tam wczoraj.\" → [\"Byliśmy obecni\", \"poprzedniego dnia.\"]\n"
        "  ✓ DOBRZE: \"Nie wiem czemu.\" → [\"Nie wiem\", \"czemu.\"]\n"
        "  ✗ ŹLE: \"Nie wiem czemu.\" → [\"Nie mam pojęcia\", \"dlaczego.\"]\n\n"
        "Dla KAŻDEGO fragmentu:\n"
        "1. Podaj DOKŁADNIE ten tekst, bez zmian (fragment_text).\n"
        "2. Wygeneruj prompt opisujący ruch mówiącej osoby, w formacie WYMUSZONYM:\n"
        f'   {prompt_template.format(fragment="[DOKŁADNY tekst fragmentu, BEZ zmian]")}\n\n'
        "⚠️ WAŻNE o motion_prompt:\n"
        "  • Każdy motion_prompt MUSI zawierać subtelny, KONTROLOWANY RUCH "
        "KAMERY (np. 'slow subtle camera push-in', 'very slow dolly-in', "
        "'gentle slow pan', 'locked-off static shot'). To celowo zajmuje "
        "'budżet ruchu' klipu czymś przewidywalnym i zostawia mniej miejsca "
        "na halucynacje. Ruch kamery ma być POWOLNY i delikatny — NIGDY "
        "szybki, gwałtowny ani roztrzęsiony.\n"
        "  • Dla osoby mówiącej opisuj głównie MIMIKĘ i RUCH GŁOWY "
        "(spojrzenie, lekkie skinienia, ruch ust, wyraz twarzy). Dłonie "
        "trzymaj SPOKOJNE i naturalne — żadnej wyrazistej, machającej "
        "gestykulacji dłońmi (model renderuje dłonie źle).\n"
        "  • Jeśli fragment jest PUSTY, BARDZO KRÓTKI lub zawiera TYLKO ZNAKI (., , ! itp.):\n"
        "    ZAWSZE wygeneruj motion_prompt opisujący NON-VERBALNE ZACHOWANIE osoby:\n"
        "    np. 'character pauses pensively', 'character nods', 'character waits',\n"
        "    'character listens intently', 'character thinks for a moment' itp.\n"
        "    — także tutaj dodaj subtelny ruch kamery.\n"
        "  • NIGDY nie zwracaj pustego motion_prompt — zawsze coś sensownego.\n\n"
        "Wszystkie prompty pisz z myślą o PŁYNNEJ KONTYNUACJI między "
        "fragmentami — mimika, ruch głowy ORAZ ruch kamery powinny rozwijać "
        "się sekwencyjnie (np. powolny push-in trwający przez kolejne "
        "fragmenty), nie restartować się przy każdym fragmencie. Masz pełny "
        "kontekst wszystkich fragmentów na raz, więc zaplanuj ten ciąg ruchu "
        "(i kamery) całościowo.\n\n"
        "⚠️ BEZWZGLĘDNA ZASADA: Suma wszystkich fragment_text (złączone razem) "
        "MUSI być IDENTYCZNA z oryginalnym tekstem — każda litera, każdy spacja, "
        "każdy znak interpunkcji w tym samym miejscu. Bez żadnych zmian.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"fragments": [{"fragment_text": "...", "motion_prompt": "..."}, ...]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- TEKST TURY (ZACHOWAJ DOKŁADNIE) ---\n"
        f"{chunk_text}"
    )


def _build_reconcile_prompt(fragment_texts: list[str], original_text: str) -> str:
    numbered_fragments = "\n".join(f"{i}. {t}" for i, t in enumerate(fragment_texts))
    return (
        "WAŻNE: To zadanie o DOKŁADNYM przywróceniu tekstu, NIE o ogólnej recenzji.\n\n"
        "Poniżej jest oryginalny tekst PRAWDZIWY oraz lista fragmentów, "
        "na które inny model podzielił ten tekst. Fragmenty ZAWIERAJĄ BŁĘDY: "
        "zmienione słowa, zmienione znaki.\n\n"
        "Twoje zadanie: POPRAW każdy fragment tak, żeby był DOKŁADNIE równy "
        "odpowiadającej części oryginalnego tekstu — słowo za słowem, "
        "każdy spacja, każdy przecinek, każdy znak DOKŁADNIE taki sam.\n\n"
        "OGRANICZENIA:\n"
        "  • NIE zmieniaj liczby fragmentów\n"
        "  • NIE zmieniaj granic podziału (gdzie kończy się jeden, gdzie zaczyna drugi)\n"
        "  • TYLKO popraw fragment_text, żeby zgadzał się z oryginałem\n"
        "  • Nie \"ulepszaj\" gramatykę, nie dodawaj punctuation — DOKŁADNIE tak jak oryginał\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"fragments": ["poprawiony fragment 0", "poprawiony fragment 1", ...]}\n\n'
        "Lista MUSI mieć tę samą długość co lista wejściowa. Bez żadnego "
        "dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- ORYGINALNY TEKST (PRAWDZIWY, ZACHOWAJ DOKŁADNIE) ---\n"
        f"{original_text}\n\n"
        "--- FRAGMENTY DO POPRAWY (w kolejności, zawierają błędy) ---\n"
        f"{numbered_fragments}"
    )


def reconcile_fragments_with_source(fragment_texts: list[str], original_text: str) -> list[str]:
    prompt = _build_reconcile_prompt(fragment_texts, original_text)
    raw_response = llm_client.generate(
        prompt=prompt,
        json_mode=True,
        config_key="llm_reviewer",
    )

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        hard_stop(
            phase="F4",
            field="reconcile.llm_response",
            value=raw_response[:500],
            reason=f"odpowiedź recenzenta nie jest poprawnym JSON-em: {exc}",
        )

    corrected = parsed.get("fragments")
    if not isinstance(corrected, list) or len(corrected) != len(fragment_texts):
        hard_stop(
            phase="F4",
            field="reconcile.llm_response.fragments",
            value=corrected,
            reason=(
                f"recenzent zwrócił listę o niezgodnej długości "
                f"({len(corrected) if isinstance(corrected, list) else 'brak'} "
                f"vs oczekiwane {len(fragment_texts)})"
            ),
        )

    return [str(t) for t in corrected]


def generate_motion_prompts_for_chunk(
    chunk_text: str,
    duration_s: float,
    target_segment_s: float,
    prompt_template: str,
    turn_index: int = -1,
    speaker: str = "?",
) -> list[dict]:
    target_n = compute_target_n(duration_s, target_segment_s)
    prompt = _build_f4_prompt(chunk_text, duration_s, target_n, prompt_template)

    raw_response = llm_client.generate(
        prompt=prompt,
        system=F4_SEGMENTATION_SYSTEM_PROMPT,
        json_mode=True,
        stage="f4_motion",
    )
    _dump_raw_response(turn_index, speaker, raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        hard_stop(
            phase="F4",
            field="llm_response",
            value=raw_response[:500],
            reason=f"odpowiedź LLM nie jest poprawnym JSON-em: {exc}",
        )

    fragments_raw = parsed.get("fragments")
    if not isinstance(fragments_raw, list):
        hard_stop(
            phase="F4",
            field="llm_response.fragments",
            value=fragments_raw,
            reason="pole 'fragments' jest nieobecne albo nie jest listą",
        )

    if len(fragments_raw) == 0:
        hard_stop(
            phase="F4",
            field="llm_response.fragments",
            value=fragments_raw,
            reason="lista fragmentów jest pusta — LLM nie zwróciło żadnego podziału",
        )

    raw_texts: list[str] = []
    fragments: list[dict] = []
    for i, fragment in enumerate(fragments_raw):
        if isinstance(fragment, str):
            print(
                f"    [F4] fragment[{i}] zwrócony jako goły string — traktuję jako fragment_text (odzyskuję treść)"
            )
            fragment = {"fragment_text": fragment, "motion_prompt": ""}
        elif not isinstance(fragment, dict):
            print(
                f"    [F4] UWAGA: fragment[{i}] nie jest obiektem JSON (typ: {type(fragment).__name__}) — pomijam"
            )
            continue

        fragment_text = fragment.get("fragment_text")
        if not fragment_text or not fragment_text.strip():
            print(
                f"    [F4] UWAGA: fragment[{i}] ma pusty fragment_text — pomijam ten fragment"
            )
            continue

        motion_prompt = fragment.get("motion_prompt")
        if not motion_prompt or not motion_prompt.strip():
            print(
                f"    [F4] UWAGA: fragment[{i}] ma pusty motion_prompt "
                f"— będzie wypeł­niony fallback dla '{fragment_text[:40]}...'"
            )
            motion_prompt = ""
        
        raw_texts.append(fragment_text)
        fragments.append({"fragment_text": fragment_text, "prompt": motion_prompt})

    if len(fragments) == 0:
        print(
            f"  [F4] UWAGA: Wszystkie fragmenty były puste — LLM zawodł. "
            f"Generuję generic fallback fragments..."
        )
        target_n = compute_target_n(duration_s, target_segment_s)
        fragments = _create_generic_fallback_fragments(chunk_text, target_n)
        raw_texts = [f["fragment_text"] for f in fragments]

    if not _fragments_cover_original_text(raw_texts, chunk_text):
        print(f"  [F4] Fragmenty nie pokrywają oryginału — wywołuję recenzenta (gemma3)...")
        corrected_texts = reconcile_fragments_with_source(raw_texts, chunk_text)

        if not _fragments_cover_original_text(corrected_texts, chunk_text):
            _warn_coverage_mismatch(corrected_texts, chunk_text, turn_index, speaker)

        for fragment, corrected_text in zip(fragments, corrected_texts):
            fragment["fragment_text"] = corrected_text

    _generate_default_motion_prompts(fragments)

    return fragments


_NON_WORD_CHARS_PATTERN = re.compile(r"[^\w]", re.UNICODE)


def _normalize_for_coverage_check(text: str) -> str:
    return _NON_WORD_CHARS_PATTERN.sub("", text)


def _fragments_cover_original_text(fragment_texts: list[str], original_text: str) -> bool:
    joined = "".join(_normalize_for_coverage_check(t) for t in fragment_texts)
    original_normalized = _normalize_for_coverage_check(original_text)
    return joined == original_normalized


def _warn_coverage_mismatch(fragment_texts: list[str], original_text: str, turn_index: int, speaker: str) -> None:
    joined = "".join(_normalize_for_coverage_check(t) for t in fragment_texts)
    original_normalized = _normalize_for_coverage_check(original_text)

    min_len = min(len(joined), len(original_normalized))
    diff_at = next((i for i in range(min_len) if joined[i] != original_normalized[i]), min_len)

    context_window = 40
    start = max(0, diff_at - context_window)
    original_context = original_normalized[start:diff_at + context_window]
    joined_context = joined[start:diff_at + context_window]
    
    length_diff = len(original_normalized) - len(joined)

    print(
        f"  [F4] ⚠ WARNING: Fragmenty nie pokrywają oryginału (tura {turn_index}{speaker})\n"
        f"        Rozbieżność na znaku {diff_at}, różnica długości: {length_diff} znaków\n"
        f"        Original ({len(original_normalized)} zn): ...{original_context}...\n"
        f"        Joined   ({len(joined)} zn):    ...{joined_context}...\n"
        f"        Kontynuuję z best-effort fragmentami (zwłaszcza jeśli to spacje/interpunkcja)"
    )


def run_f4(podcast_id: str, static_keyframe: bool | None = None) -> None:
    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()

    static_enabled = (
        bool(cfg.get("assembly", {}).get("static_keyframe", False))
        if static_keyframe is None else static_keyframe
    )
    if static_enabled:
        print(
            "[F4] TRYB STATYCZNY (assembly.static_keyframe) — motion prompty "
            "nie są używane w tym trybie, F4 pomijane.",
            flush=True,
        )
        return

    if not hasattr(sys.stdout, 'reconfigure'):
        import io
        sys.stdout = io.TextIOWrapper(
            sys.stdout.buffer, 
            encoding='utf-8', 
            errors='replace'
        )
    else:
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except (ValueError, AttributeError):
            pass

    motion_cfg = cfg["motion_prompts"]
    target_segment_s = motion_cfg["target_segment_s"]
    prompt_template = motion_cfg["prompt_template"]

    if not paths.scenario_json.exists():
        hard_stop(
            phase="F4",
            field="scenario/scenario.json",
            value=str(paths.scenario_json),
            reason="plik nie istnieje — czy F1d zakończyło się poprawnie?",
        )

    with paths.scenario_json.open("r", encoding="utf-8") as f:
        scenario = json.load(f)

    turns = scenario["turns"]

    for turn_index, turn in enumerate(turns, start=1):
        speaker = turn["speaker"]
        meta_path = paths.audio_meta_json(turn_index, speaker)

        if not meta_path.exists():
            hard_stop(
                phase="F4",
                field=f"audio/{turn_index}{speaker}_meta.json",
                value=str(meta_path),
                reason="plik nie istnieje — czy F3 wygenerowało audio dla tej tury?",
            )

        with meta_path.open("r", encoding="utf-8") as f:
            audio_meta = json.load(f)
        duration_s = audio_meta["duration_s"]

        print(f"[{speaker}] tura {turn_index}/{len(turns)} (duration_s={duration_s:.2f})...")
        fragments = generate_motion_prompts_for_chunk(
            turn["text"], duration_s, target_segment_s, prompt_template,
            turn_index=turn_index, speaker=speaker,
        )
        turn["motion_prompts"] = fragments
        turn["duration_s"] = duration_s
        print(f"  {len(fragments)} fragmentów")

    with paths.scenario_json.open("w", encoding="utf-8") as f:
        json.dump({"turns": turns}, f, ensure_ascii=False, indent=2)

    print("F4 — gotowe.")


def main() -> None:
    parser = argparse.ArgumentParser(description="F4 — Motion prompty")
    parser.add_argument("podcast_id")
    parser.add_argument("--static-keyframe", dest="static_keyframe", action="store_true",
                        default=None, help="wymuś pominięcie F4 (tryb statyczny), niezależnie od configu")
    parser.add_argument("--no-static-keyframe", dest="static_keyframe", action="store_false",
                        help="wymuś wykonanie F4, niezależnie od configu")
    args = parser.parse_args()

    try:
        run_f4(args.podcast_id, static_keyframe=args.static_keyframe)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()