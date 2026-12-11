from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from src.common.cultures import get_culture, read_podcast_culture
from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.project_paths import existing_podcast_paths
from src.common import llm_client

DEBUG_DUMP_DIR = Path("debug_dumps") / "f4n_motion_vlm"


def _dump_raw_response(identifier: str, raw_response: str) -> None:
    try:
        DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        (DEBUG_DUMP_DIR / f"scene{identifier}_{timestamp}.json").write_text(
            raw_response, encoding="utf-8"
        )
    except OSError:
        pass


F4N_VLM_SYSTEM_PROMPT = (
    "Jesteś reżyserem RUCHU dla generatywnego wideo image-to-video (WAN 2.2). "
    "Oglądasz nieruchomy obraz (keyframe) i piszesz prompt opisujący, jak ten "
    "obraz ma się OŻYWIĆ w ~5-sekundowym klipie.\n\n"
    "NAJWAŻNIEJSZA WŁAŚCIWOŚĆ MODELU WIDEO (poparta praktyką "
    "społeczności WAN): model wypełnia KAŻDĄ lukę własną improwizacją. Element "
    "kadru, o którym prompt milczy, dostaje losowy ruch z priorytetu modelu "
    "(zwierzę w kadrze = 'żyje' = oddycha i się rusza, nawet jeśli narracja "
    "mówi, że jest martwe; ręce = 'coś robią'). Dlatego prompt ma być PEŁNĄ "
    "SPECYFIKACJĄ: około 80-120 słów, w której KAŻDY istotny element kadru "
    "ma jawnie nadany stan — ruch ALBO bezruch.\n\n"
    "STRUKTURA PROMPTU (w tej kolejności):\n"
    "1. STANY ELEMENTÓW: wylicz istotne elementy widoczne na obrazie i nadaj "
    "każdemu stan twierdząco (np. 'the dead animal lies completely "
    "motionless on the ground', 'the tools rest untouched on the log').\n"
    "2. JEDNA AKCJA (tylko w scenie akcji): jedyna czynność, z jawnym "
    "kierunkiem i tempem (co się przesuwa, w którą stronę, jak szybko).\n"
    "3. KAMERA, zawsze jawnie: 'locked-off camera' / 'slow push-in' / "
    "'gentle pan left'.\n"
    "4. AMBIENT: naturalny ruch otoczenia już obecnego na obrazie (dym, "
    "wiatr w trawie, migotanie ognia).\n"
    "5. INTENSYWNOŚĆ: przysłówki tempa i amplitudy ('slowly', 'gently', "
    "'steady', 'micro-movements').\n\n"
    "TYLKO SFORMUŁOWANIA TWIERDZĄCE: bezruch opisuj pozytywnie ('remains "
    "completely motionless', 'stays fixed in place') — NIGDY przez negację "
    "('does not move', 'no motion'), bo enkoder wideo słabo rozumie "
    "zaprzeczenia i negacja PODBIJA niechciany koncept. NIGDY nie wprowadzaj "
    "osób, zwierząt ani przedmiotów, których NIE MA na obrazie. Pisz ZAWSZE "
    "PO ANGIELSKU."
)


def _format_motion_effects_for_prompt(motion_effects: list[dict]) -> str:
    return "\n".join(f'  - "{e["id"]}": {e["label"]}' for e in motion_effects)


def _build_f4n_prompt(
    visual_description: str,
    text_fragment: str,
    full_scene_text: str,
    motion_effects: list[dict],
    culture: dict[str, str] | None = None,
) -> str:
    effects_block = _format_motion_effects_for_prompt(motion_effects)
    focus_pl = (culture or get_culture(None))["focus_pl"]
    return (
        "Oglądasz obraz (keyframe) do materiału historycznego. Temat "
        f"odcinka: {focus_pl}.\n\n"
        "TRZY WARSTWY KONTEKSTU (bez pełnego zdania VLM "
        "nie wiedział, jaka czynność jest w toku):\n"
        "1. PEŁNE ZDANIE SCENY (czego dotyczy całość — TYLKO do zrozumienia "
        "sytuacji, NIE do animowania):\n"
        f'   "{full_scene_text}"\n'
        "2. FRAGMENT ILUSTROWANY PRZEZ TEN OBRAZ (ŹRÓDŁO PRAWDY o tym, co "
        "przedstawia keyframe — RUCH ma oddawać TEN fragment):\n"
        f'   "{text_fragment}"\n'
        "3. Opis wizualny keyframe'a (co fizycznie widać): "
        f'"{visual_description}".\n\n'
        "WAŻNE ROZDZIELENIE RÓL: pełne zdanie (1) mówi Ci, jaka czynność "
        "jest w toku w całej scenie — użyj go, żeby poprawnie zrozumieć "
        "fragment (2). Ale animujesz WYŁĄCZNIE to, co dotyczy fragmentu (2) "
        "i jest widoczne na obrazie — NIE przenoś na ten keyframe czynności "
        "z INNYCH części zdania, których tu nie widać.\n\n"
        "WAŻNE — użyj fragmentu narracji, żeby POPRAWNIE zrozumieć, co widać "
        "na obrazie, i NIE daj się zmylić niedoskonałościom keyframe'a. "
        "Przykład: jeśli narracja mówi o MROWISKU, a kopiec na obrazie "
        "wygląda jak piaszczysta piramida, to nadal jest MROWISKO — nie "
        "opisuj piramidy, piasku ani niczego, czego narracja nie wspomina. "
        "Trzymaj się tego, CZYM scena jest według narracji.\n\n"
        "Ten obraz będzie ożywiony w wideo trwającym ~5 sekund. Twoje zadanie:\n\n"
        "1. Wybierz JEDEN główny efekt/kategorię ruchu z listy poniżej "
        "(to jest słownictwo/inspiracja, NIE sztywny wymóg — możesz łączyć "
        "kilka, ale podaj jeden 'id' najlepiej reprezentujący Twoją decyzję):\n"
        f"{effects_block}\n\n"
        "2. Napisz JEDEN motion_prompt (ZAWSZE po angielsku, około 80-120 "
        "słów — model wideo wypełnia niedopowiedzenia losową improwizacją, "
        "więc krótki prompt to zaproszenie do halucynacji). Najpierw zdecyduj "
        "o trybie:\n\n"
        "TRYB AKCJI — jeśli fragment narracji (2) opisuje CZYNNOŚĆ i jej "
        "wykonawca/przedmioty są NA KEYFRAMIE: użyj pełnej struktury 5 części "
        "z instrukcji systemowej. Czynność opisz z JAWNYM KIERUNKIEM i tempem "
        "(co się przesuwa, w którą stronę, co się obraca, co opada/unosi) — "
        "bez kierunku model losuje (np. zabiera chrust zamiast dokładać). "
        "Wybierz NAJPROSTSZY gest oddający czynność — jedna ręka, jeden ruch, "
        "jedna oś.\n\n"
        "TRYB NASTROJU — jeśli narracja nie opisuje czynności albo jej "
        "wykonawcy nie widać na obrazie: ta sama struktura, ale bez części "
        "AKCJA — stany elementów, kamera jawnie, ambient, intensywność.\n\n"
        "TWARDE ZASADY:\n"
        "   - KAŻDY istotny element kadru dostaje jawny stan. Element "
        "pominięty = element, któremu model wideo dopisze własny ruch. "
        "Szczególnie: istoty, które mają być nieruchome/martwe/uśpione, "
        "MUSZĄ dostać twierdzący opis bezruchu ('lies completely "
        "motionless').\n"
        "   - TYLKO sformułowania twierdzące — zero 'does not', 'no', "
        "'without' w motion promptcie.\n"
        "   - NIE wprowadzaj NOWYCH osób, zwierząt ani przedmiotów, których "
        "nie ma na keyframie. Zero 'a person appears/walks/enters'.\n"
        "   - Maksymalnie JEDNA czynność. Nie opowiadaj historii, nie "
        "planuj sekwencji zdarzeń.\n"
        "   - Kamera ZAWSZE nazwana jawnie ('locked-off camera', 'slow "
        "push-in', 'gentle pan left').\n"
        "   - Motion prompt MUSI być po angielsku — ani jednego polskiego "
        "słowa.\n\n"
        "PRZYKŁAD DOBRZE (akcja): \"the kneeling figure stays firmly in "
        "place, torso steady; the vertical spindle spins in place in the "
        "notch of the hearth board as the hands draw the bow steadily left "
        "and right in a slow horizontal sawing motion; the hearth board, "
        "the stones and the moss around it remain completely motionless; "
        "locked-off camera; a thin wisp of smoke begins to rise gently from "
        "the notch, drifting upward; the forest background stays still, "
        "with only a faint breeze stirring the nearest leaves; slow, "
        "steady, controlled movement throughout\".\n"
        "PRZYKŁAD DOBRZE (nastrój, martwe zwierzę w kadrze): \"the dead "
        "animal lies completely motionless on the forest floor, fur and "
        "limbs fixed in place; the freshly dug soil beside it remains "
        "undisturbed; the wooden shovel rests untouched against the tree; "
        "slow push-in toward the burial site; thin mist drifts low over "
        "the ground and the birch leaves above sway gently in a light "
        "breeze; muted, calm, very subtle movement overall\".\n"
        "PRZYKŁAD ŹLE (dodaje osobę spoza keyframe'a — ZAKAZANE): \"a man "
        "in a tunic walks up and starts working\".\n\n"
        "Jeśli scena nie ma oczywistego elementu do animowania, opisz stany "
        "wszystkich elementów jako nieruchome, kamerę jawnie (static "
        "locked-off camera albo subtelny zoom/pan) i co najwyżej delikatny "
        "ambient — NIE wymyślaj efektów ani postaci, których nie widać na "
        "obrazie.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"motion_effect": "id_z_listy", "motion_prompt": "opis ruchu"}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie."
    )


_POLISH_DIACRITICS = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")
_POLISH_STOPWORDS = {
    "sie", "jest", "oraz", "przez", "ktore", "aby", "zeby", "nie",
    "jak", "dla", "przy", "nad", "pod", "ruch", "kamera", "powoli",
    "delikatnie", "wiatr", "dym", "ognia", "obraca", "porusza",
}


def _looks_polish(text: str) -> bool:
    if any(ch in _POLISH_DIACRITICS for ch in text):
        return True
    words = {w.strip('.,;:!?"\'()').lower() for w in text.split()}
    return len(words & _POLISH_STOPWORDS) >= 2


def _fallback_motion_decision(fallback_effect: str) -> tuple[str, str]:
    return fallback_effect, "slow camera push-in, scene holds steady"


def generate_motion_decision_for_subscene(
    image_path: str,
    visual_description: str,
    text_fragment: str,
    motion_effects: list[dict],
    valid_effect_ids: set[str],
    fallback_effect: str,
    identifier: str = "",
    culture: dict[str, str] | None = None,
    full_scene_text: str = "",
) -> tuple[str, str]:
    prompt = _build_f4n_prompt(
        visual_description, text_fragment, full_scene_text or text_fragment,
        motion_effects, culture,
    )

    raw_response = llm_client.generate_vision(
        prompt=prompt,
        image_paths=[image_path],
        system=F4N_VLM_SYSTEM_PROMPT,
        json_mode=True,
        config_key="llm_vlm",
    )
    _dump_raw_response(identifier, raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        print(
            f"  [F4-motion] UWAGA: {identifier} — odpowiedź VLM nie jest "
            f"poprawnym JSON-em ({exc}), fallback na '{fallback_effect}'"
        )
        return _fallback_motion_decision(fallback_effect)

    motion_effect = parsed.get("motion_effect")
    if motion_effect not in valid_effect_ids:
        print(
            f"  [F4-motion] UWAGA: {identifier} — motion_effect "
            f"{motion_effect!r} poza listą {sorted(valid_effect_ids)}, "
            f"fallback na '{fallback_effect}'"
        )
        motion_effect = fallback_effect

    motion_prompt = parsed.get("motion_prompt")
    if not motion_prompt or not str(motion_prompt).strip():
        print(
            f"  [F4-motion] UWAGA: {identifier} — motion_prompt puste/nieobecne, "
            "fallback na generic prompt"
        )
        _, fallback_prompt = _fallback_motion_decision(fallback_effect)
        return motion_effect, fallback_prompt

    motion_prompt = str(motion_prompt).strip()

    if _looks_polish(motion_prompt):
        print(
            f"  [F4-motion] UWAGA: {identifier} — motion_prompt po polsku, "
            "ponawiam z żądaniem angielskiego...", flush=True,
        )
        retry_prompt = (
            f"{prompt}\n\nTWÓJ POPRZEDNI motion_prompt BYŁ PO POLSKU: "
            f'"{motion_prompt}". To BŁĄD — enkoder wideo rozumie tylko '
            "angielski. Zwróć ten sam JSON z motion_prompt przetłumaczonym "
            "na angielski (treść ruchu bez zmian)."
        )
        raw_retry = llm_client.generate_vision(
            prompt=retry_prompt,
            image_paths=[image_path],
            system=F4N_VLM_SYSTEM_PROMPT,
            json_mode=True,
            config_key="llm_vlm",
        )
        _dump_raw_response(f"{identifier}_lang_retry", raw_retry)
        try:
            retry_parsed = json.loads(raw_retry)
            retry_mp = str(retry_parsed.get("motion_prompt", "")).strip()
        except json.JSONDecodeError:
            retry_mp = ""
        if retry_mp and not _looks_polish(retry_mp):
            motion_prompt = retry_mp
        else:
            print(
                f"  [F4-motion] UWAGA: {identifier} — dogrywka nadal nie po "
                "angielsku, fallback na generic prompt", flush=True,
            )
            _, fallback_prompt = _fallback_motion_decision(fallback_effect)
            return motion_effect, fallback_prompt

    return motion_effect, motion_prompt


def run_f4n(podcast_id: str) -> None:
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
    narration_cfg = cfg["narration"]

    motion_effects = narration_cfg["motion_effects"]
    valid_effect_ids = {e["id"] for e in motion_effects}
    fallback_effect = narration_cfg["fallback_motion_effect"]

    culture_id = read_podcast_culture(paths)
    culture = get_culture(culture_id)
    print(f"[F4-motion] Kultura odcinka: {culture_id}", flush=True)

    if not paths.scenes_json.exists():
        hard_stop(
            phase="F4-motion",
            field="scenario/scenes.json",
            value=str(paths.scenes_json),
            reason="plik nie istnieje — czy F1n/F4-split/F2n/F2n_kf zakończyło się poprawnie?",
        )

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)

    scenes = data["scenes"]
    if not scenes:
        hard_stop(phase="F4-motion", field="scenes_json.scenes", value="[]", reason="brak scen")

    total_subscenes = 0
    for scene in scenes:
        idx = scene["scene_index"]
        subscenes = scene.get("subscenes")
        if not subscenes:
            hard_stop(
                phase="F4-motion",
                field=f"scenes[{idx}].subscenes",
                value=subscenes,
                reason="brak pod-fragmentów — czy F4-split zakończyło się dla tej sceny?",
            )

        for subscene in subscenes:
            sub_idx = subscene["subscene_index"]
            kf = paths.scene_subscene_png(idx, sub_idx)
            image_path = str(kf)
            visual_description = subscene.get("visual_description")
            text_fragment = subscene.get("text_fragment") or ""
            identifier = f"{idx}_{sub_idx}"

            if not kf.is_file():
                hard_stop(
                    phase="F4-motion",
                    field=f"raw/{kf.name}",
                    value=image_path,
                    reason="brak keyframe'a — czy F2n-keyframes zakończyło się dla tego pod-fragmentu?",
                )
            if not visual_description:
                hard_stop(
                    phase="F4-motion",
                    field=f"scenes[{idx}].subscenes[{sub_idx}].visual_description",
                    value=visual_description,
                    reason="brak visual_description — czy F2n zakończyło się dla tego pod-fragmentu?",
                )

            print(f"[F4-motion] scena {idx}/{len(scenes)}, pod-fragment {sub_idx + 1}/{len(subscenes)}...", flush=True)
            motion_effect, motion_prompt = generate_motion_decision_for_subscene(
                image_path, visual_description, text_fragment,
                motion_effects, valid_effect_ids, fallback_effect,
                identifier=identifier, culture=culture,
                full_scene_text=scene.get("text") or "",
            )
            subscene["motion_effect"] = motion_effect
            subscene["motion_prompt"] = motion_prompt
            total_subscenes += 1
            print(f"  motion_effect={motion_effect!r}", flush=True)

    with paths.scenes_json.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"\nF4-motion — gotowe ({total_subscenes} pod-fragmentów).", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="F4-motion — Motion (VLM, tryb Rolki)")
    parser.add_argument("podcast_id")
    args = parser.parse_args()

    try:
        run_f4n(args.podcast_id)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()