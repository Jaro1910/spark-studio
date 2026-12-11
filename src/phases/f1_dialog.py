from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common.cultures import historical_truth_system_prompt, read_podcast_culture
from src.common.project_paths import existing_podcast_paths
from src.common import llm_client
from src.common.config import load_config

DEBUG_DUMP_DIR = Path("debug_dumps") / "f1_dialog"


def _dump_raw_response(phase: str, section_index: int, raw_response: str) -> None:
    try:
        DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        filename = f"{phase}_section{section_index}_{timestamp}.json"
        (DEBUG_DUMP_DIR / filename).write_text(raw_response, encoding="utf-8")
    except OSError:
        pass

HISTORICAL_TRUTH_SYSTEM_PROMPT = historical_truth_system_prompt(None)

SOURCE_META_BAN = (
    "ZAKAZ meta-komentarzy o materiale źródłowym — wypowiedź ma brzmieć "
    "jak rozmowa ekspertów mówiących z własnej wiedzy, NIE jak referowanie "
    "dokumentu. NIE używaj żadnego z tych (ani podobnych) zwrotów: "
    '"w tym tekście", "w tekście", "w tym materiale", "w materiałach", '
    '"w materiale", "na podstawie dostarczonych źródeł", '
    '"na podstawie źródeł", "według źródeł", "w dostarczonym materiale", '
    '"w eseju", "w notatkach", "w dokumencie", "z tekstu źródłowego", '
    '"jak czytamy", "jak podaje tekst". NIE wspominaj o eseju, notatkach, '
    "tekście źródłowym, materiale ani o procesie tworzenia tego odcinka "
    "w JAKIEJKOLWIEK formie."
)


_GENDER_GRAMMAR = {
    "female": "żeńskim (np. \"byłam\", \"zauważyłam\", \"jestem pewna\", \"sama\")",
    "male": "męskim (np. \"byłem\", \"zauważyłem\", \"jestem pewien\", \"sam\")",
}


def _gender_rule(gender: str, speaker_label: str) -> str:
    grammar = _GENDER_GRAMMAR.get(gender)
    if grammar is None:
        return ""
    return (
        f"RODZAJ GRAMATYCZNY {speaker_label}: ta postać mówi o sobie w "
        f"rodzaju {grammar}. WSZYSTKIE formy czasownikowe i przymiotnikowe "
        "w pierwszej osobie liczby pojedynczej MUSZĄ być w tym rodzaju, "
        "konsekwentnie przez całą wypowiedź.\n"
    )


VALID_TONES = (
    "spokojny", "ciepły", "dramatyczny", "szeptany", "autorytatywny", "energiczny",
)


def _format_tone_options_for_prompt() -> str:
    descriptions = {
        "spokojny": "neutralny, wyważony — domyślny ton większości wypowiedzi opisowych",
        "ciepły": "życzliwy, empatyczny — powitania, budowanie relacji z odbiorcą",
        "dramatyczny": "napięcie, powaga, cięższe/poruszające fakty historyczne",
        "szeptany": "intymny, ściszony — sekrety, rzeczy niepokojące wypowiadane półgłosem",
        "autorytatywny": "stanowczy, ekspercki — twarde fakty, korekta błędnego przekonania",
        "energiczny": "żywy, entuzjastyczny — odkrycia, zaskoczenie, pozytywne emocje",
    }
    return "\n".join(f'  - "{t}": {descriptions[t]}' for t in VALID_TONES)


NUMBERS_AS_WORDS_RULE = (
    "- WSZYSTKIE liczby zapisuj SŁOWNIE, nie cyframi — w gramatycznie "
    "poprawnej formie i odmianie wymuszonej przez kontekst zdania. To "
    "dotyczy dat, lat, wieków, liczebników głównych i porządkowych, "
    "wszystkiego. Rozróżniaj formę głównego liczebnika od porządkowego: "
    'np. rok "928" w dacie to "dziewięćset dwudziesty ósmy rok" '
    '(porządkowy, bo to KTÓRY rok), a "było ich 28" to "było ich '
    'dwadzieścia osiem" (główny, bo to ILE). Wiek "X wiek" zapisz jako '
    '"dziesiąty wiek", nie "10 wiek" ani "X wiek". Tekst idzie '
    "bezpośrednio do syntezatora mowy, który czyta cyfry błędnie "
    "(dosłownie, bez odmiany) — to Ty, piszący tekst, jesteś jedynym "
    "miejscem w całym procesie, które wie, jaka odmiana jest tu poprawna.\n"
    "- LICZEBNIK PORZĄDKOWY MUSI ZGADZAĆ SIĘ RODZAJEM GRAMATYCZNYM z "
    "rzeczownikiem, który opisuje — to jest NAJCZĘSTSZY błąd przy zapisie "
    "liczebników słownie, więc sprawdzaj go świadomie przy KAŻDYM "
    'liczebniku porządkowym. PRZYKŁAD BŁĘDU: "to pierwszy lekcja" jest '
    'BŁĘDNE, bo "lekcja" jest rodzaju żeńskiego — poprawnie: "to pierwsza '
    'lekcja". Rodzaj męski: "pierwszy dzień", "drugi wojownik"; rodzaj '
    'żeński: "pierwsza lekcja", "druga bitwa"; rodzaj neutralny: "pierwsze '
    'spotkanie", "drugie wydarzenie". Zanim zapiszesz liczebnik porządkowy, '
    "sprawdź rodzaj rzeczownika, którego dotyczy, i dobierz formę "
    "liczebnika do TEGO rodzaju, nie domyślną formę męską.\n"
    "- TA SAMA ZASADA ZGODNOŚCI RODZAJU dotyczy też LICZEBNIKÓW GŁÓWNYCH "
    '"jeden"/"dwa" — to jest DRUGI najczęstszy błąd tego typu. PRZYKŁADY '
    'BŁĘDÓW: "dwa gwiazdy" jest BŁĘDNE, bo "gwiazda" jest rodzaju '
    'żeńskiego — poprawnie: "dwie gwiazdy". "Jeden drzewo" jest BŁĘDNE, '
    'bo "drzewo" jest rodzaju neutralnego — poprawnie: "jedno drzewo". '
    'Liczebnik "jeden": "jeden dzień" (męski), "jedna lekcja" (żeński), '
    '"jedno drzewo" (neutralny). Liczebnik "dwa": "dwa dni" (męski), '
    '"dwie gwiazdy"/"dwie bitwy" (żeński), "dwa drzewa"/"dwa spotkania" '
    "(neutralny — tu forma jak męski, UWAGA to wyjątek). Sprawdzaj rodzaj "
    "rzeczownika PRZED zapisaniem liczebnika głównego, identycznie jak "
    "przy liczebniku porządkowym powyżej."
)


def _build_f1a_prompt(source_text: str) -> str:
    return (
        "Poniżej jest pełny tekst eseju/notatek źródłowych. Podziel go na "
        "sekcje tematyczne — każda sekcja powinna obejmować jeden spójny "
        "podtemat, na naturalnych granicach treści (NIE dziel w połowie "
        "myśli czy akapitu). Sekcja nie musi mieć ustalonej z góry długości "
        "— niech jej rozmiar wynika z tego, gdzie faktycznie kończy się "
        "jeden podtemat i zaczyna następny. Zachowaj PEŁNY oryginalny tekst "
        "(nie skracaj, nie streszczaj, nie parafrazuj) — każde słowo z "
        "oryginału musi się znaleźć w którejś sekcji, w niezmienionej "
        "formie i w oryginalnej kolejności.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"sections": [{"raw_text": "..."}, {"raw_text": "..."}, ...]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- TEKST ŹRÓDŁOWY ---\n"
        f"{source_text}"
    )


def run_f1a_segment_essay(source_text: str) -> list[dict]:
    prompt = _build_f1a_prompt(source_text)
    raw_response = llm_client.generate(
        prompt=prompt,
        system=HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f1a_segmentation",
    )

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        looks_truncated = not raw_response.rstrip().endswith("}")
        if looks_truncated:
            reason = (
                f"odpowiedź LLM jest UCIĘTA (nie kończy się '}}'): {exc}. "
                "Najpewniej esej przekroczył okno kontekstu — zwiększ "
                "llm.stage_num_ctx.f1a_segmentation w configu."
            )
        else:
            reason = f"odpowiedź LLM nie jest poprawnym JSON-em: {exc}"
        hard_stop(
            phase="F1a",
            field="llm_response",
            value=raw_response[:500],
            reason=reason,
        )

    sections_raw = parsed.get("sections")
    if not isinstance(sections_raw, list):
        hard_stop(
            phase="F1a",
            field="llm_response.sections",
            value=sections_raw,
            reason="pole 'sections' jest nieobecne albo nie jest listą",
        )

    if len(sections_raw) == 0:
        hard_stop(
            phase="F1a",
            field="llm_response.sections",
            value=sections_raw,
            reason="lista sekcji jest pusta — LLM nie zwróciło żadnego podziału",
        )

    sections: list[dict] = []
    for i, section in enumerate(sections_raw):
        raw_text = section.get("raw_text") if isinstance(section, dict) else None
        if not raw_text or not raw_text.strip():
            hard_stop(
                phase="F1a",
                field=f"llm_response.sections[{i}].raw_text",
                value=raw_text,
                reason="sekcja ma pusty lub brakujący raw_text",
            )
        sections.append({"section_index": i, "raw_text": raw_text})

    return sections


def _build_f1b_prompt(section_text: str) -> str:
    return (
        "Poniżej jest fragment eseju (jedna sekcja tematyczna). Zaplanuj "
        "przebieg rozmowy dialogowej Q&A na podstawie tej treści — NIE "
        "pisz pełnych kwestii dialogowych, tylko krótki plan: jakie punkty/"
        "pytania są pokrywane, w jakiej kolejności, i kto je porusza.\n\n"
        "Są dwie role funkcjonalne:\n"
        '  - "questioner" — dopytuje, prowokuje do wyjaśnień, reprezentuje słuchacza\n'
        '  - "responder" — niesie wiedzę, odpowiada, wyjaśnia\n\n'
        "Dla każdego punktu planu podaj rolę funkcjonalną i krótki opis "
        "tematu (NIE pełną kwestię dialogową, tylko o czym ten punkt jest). "
        "Plan powinien pokryć całą treść sekcji, w naturalnej kolejności "
        "(np. responder nie odpowiada na pytanie, które jeszcze nie padło).\n\n"
        f"{SOURCE_META_BAN}\n"
        'Formułuj "topic" jako temat ROZMOWY o faktach historycznych, NIE '
        'jako odniesienie do dokumentu — nie pisz topic w stylu "responder '
        'streszcza fragment eseju o..." ani "questioner pyta o to, co jest '
        'w notatkach na temat...". Topic ma brzmieć jak temat żywej '
        "rozmowy, nie jak opis procesu czytania materiału źródłowego.\n\n"
        "TWARDY WYMÓG STRUKTURALNY (nie do złamania): PIERWSZY punkt planu "
        'MUSI mieć rolę "questioner" (rozmowa zaczyna się pytaniem). OSTATNI '
        'punkt planu MUSI mieć rolę "responder" (rozmowa kończy się '
        "odpowiedzią/wyjaśnieniem, nie kolejnym pytaniem). Ułóż kolejność "
        "punktów tak, żeby to było prawdą — jeśli naturalny przebieg "
        "tematyczny sekcji sugerowałby zakończenie pytaniem, przeformułuj "
        "ostatni punkt na podsumowującą odpowiedź/wyjaśnienie responder-a "
        "zamiast tego.\n\n"
        "DRUGI TWARDY WYMÓG (równie nienaruszalny): role MUSZĄ alternować "
        "questioner/responder/questioner/responder przez CAŁY plan, bez "
        "DWÓCH punktów tej samej roli pod rząd w ŻADNYM miejscu listy — "
        "nie tylko na początku/końcu, ale też w środku. W SZCZEGÓLNOŚCI: "
        "jeśli na końcu chcesz dodać punkt podsumowujący wypowiedziany "
        'przez responder-a, a punkt PRZED nim też ma rolę "responder" — '
        "NIE dodawaj go jako odrębnego punktu planu. Połącz treść "
        "podsumowania z poprzednim punktem responder-a (jeden punkt, "
        "topic obejmujący oba elementy), albo wstaw przed podsumowaniem "
        'dodatkowy krótki punkt "questioner" (np. pytanie/prośba o '
        "podsumowanie), żeby alternacja się nie złamała. To jest "
        "najczęstszy obserwowany błąd — pilnuj go szczególnie.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"plan": [{"role": "questioner", "topic": "..."}, '
        '{"role": "responder", "topic": "..."}, ...]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- TEKST SEKCJI ---\n"
        f"{section_text}"
    )


VALID_PLAN_ROLES = {"questioner", "responder"}


def run_f1b_plan_section(section_text: str, section_index: int = -1) -> list[dict]:
    prompt = _build_f1b_prompt(section_text)
    raw_response = llm_client.generate(
        prompt=prompt,
        system=HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f1b_planning",
    )
    _dump_raw_response("F1b", section_index, raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        looks_truncated = not raw_response.rstrip().endswith("}")
        if looks_truncated:
            reason = (
                f"odpowiedź LLM jest UCIĘTA (nie kończy się '}}'): {exc}. "
                "Najpewniej plan sekcji (dużo punktów/długie topic) "
                "przekroczył okno kontekstu — zwiększ "
                "llm.stage_num_ctx.f1b_planning w configu."
            )
        else:
            reason = f"odpowiedź LLM nie jest poprawnym JSON-em: {exc}"
        hard_stop(
            phase="F1b",
            field="llm_response",
            value=raw_response[:500],
            reason=reason,
        )

    plan_raw = parsed.get("plan")
    if not isinstance(plan_raw, list):
        hard_stop(
            phase="F1b",
            field="llm_response.plan",
            value=plan_raw,
            reason="pole 'plan' jest nieobecne albo nie jest listą",
        )

    if len(plan_raw) == 0:
        hard_stop(
            phase="F1b",
            field="llm_response.plan",
            value=plan_raw,
            reason="plan jest pusty — LLM nie zwróciło żadnych punktów rozmowy",
        )

    plan: list[dict] = []
    for i, point in enumerate(plan_raw):
        if not isinstance(point, dict):
            hard_stop(
                phase="F1b",
                field=f"llm_response.plan[{i}]",
                value=point,
                reason="punkt planu nie jest obiektem JSON",
            )

        role = point.get("role")
        if role not in VALID_PLAN_ROLES:
            hard_stop(
                phase="F1b",
                field=f"llm_response.plan[{i}].role",
                value=role,
                reason=f"rola musi być jedną z {sorted(VALID_PLAN_ROLES)}",
            )

        topic = point.get("topic")
        if not topic or not topic.strip():
            hard_stop(
                phase="F1b",
                field=f"llm_response.plan[{i}].topic",
                value=topic,
                reason="punkt planu ma pusty lub brakujący topic",
            )

        plan.append({"role": role, "topic": topic})

    return _merge_consecutive_same_role(plan)


def _merge_consecutive_same_role(plan: list[dict]) -> list[dict]:
    if not plan:
        return plan

    merged: list[dict] = [dict(plan[0])]
    for point in plan[1:]:
        if point["role"] == merged[-1]["role"]:
            merged[-1]["topic"] = merged[-1]["topic"] + " " + point["topic"]
        else:
            merged.append(dict(point))

    return merged


ROLE_TO_SPEAKER = {
    "questioner": "A",
    "responder": "B",
}


def _format_topic_for_prompt(topic: str) -> str:
    return topic


def _build_f1c_questioner_prompt(
    topic: str,
    language: str,
    continuation_context: dict | None,
    characters: dict,
    last_b_response: str | None,
) -> str:
    continuation_instruction = _build_continuation_instruction(
        continuation_context, this_turn_speaker="A"
    )

    return (
        "Napisz JEDNĄ turę mówcy A (questioner) w naturalnym dialogu Q&A "
        f"o historii, w języku {language}.\n\n"
        "ZASADA ROLI: Mówca A to questioner — dopytuje, prowokuje do "
        "wyjaśnień, reprezentuje słuchacza.\n"
        "CHARAKTER MÓWCY A (wpływ na ton wypowiedzi, NIE na fakty "
        "historyczne):\n"
        f"{characters['character_a']['personality']}\n\n"
        f"{_gender_rule(characters['character_a'].get('gender'), 'MÓWCY A')}\n"
        "ZASADY NIENARUSZALNE:\n"
        "- Twoja wypowiedź MUSI zaczynać się od reakcji na poprzednią "
        "wypowiedź mówcy B podaną poniżej — krótkie podsumowanie, komentarz "
        '("To ciekawe...", "Nie miałem pojęcia, że...", "Rozumiem...") lub '
        "bezpośrednie nawiązanie do KONKRETNEJ treści, którą B właśnie "
        "powiedział. NIE zaczynaj czystym pytaniem bez kontekstu — to "
        "ma brzmieć jak naturalna reakcja w rozmowie, nie jak kolejne "
        "pytanie z formularza/przesłuchania.\n"
        "- Po tej reakcji, zadaj pytanie/dopytanie na temat podany w "
        '"TWÓJ TEMAT" poniżej.\n'
        "- Cała wypowiedź to JEDNA tura — co najmniej jedno pełne, sensowne "
        'zdanie, NIGDY jednosłowna odpowiedź typu "Tak.", "Rozumiem.".\n'
        "- WYŁĄCZNIE czysty tekst do przeczytania na głos — bez "
        "didaskaliów, bez opisu intonacji, bez nawiasów, bez znaczników "
        "markdown, bez emoji. Idzie bezpośrednio do syntezatora mowy.\n"
        f"- {SOURCE_META_BAN}\n"
        "- NIE wymyślaj i NIE wypowiadaj tytułu/nazwy odcinka.\n\n"
        "WYBÓR TONU GŁOSU (WAŻNE — wpływa na syntezę mowy, nie na treść):\n"
        "Oceń charakter/emocję TEJ KONKRETNEJ wypowiedzi i wybierz JEDEN "
        "najlepiej pasujący ton z listy:\n"
        f"{_format_tone_options_for_prompt()}\n"
        "Wybieraj na podstawie TEJ wypowiedzi (pytania/reakcji którą piszesz "
        "teraz), nie całej rozmowy — różne tury tego samego mówcy mogą mieć "
        "różny ton.\n\n"
        "ZASADY JAKOŚCI JĘZYKOWEJ:\n"
        f"- Tekst musi być w BEZBŁĘDNYM, naturalnym języku {language} — "
        "poprawna gramatyka, poprawna odmiana słów, naturalne "
        "sformułowania.\n"
        "- ZAKAZANE jest użycie JAKICHKOLWIEK znaków z innych systemów "
        "pisma (chińskich, japońskich, koreańskich, cyrylicy, arabskich, "
        f"etc.) — CAŁY tekst musi być wyłącznie w alfabecie języka "
        f"{language} (dla polskiego: litery łacińskie + ąćęłńóśźż).\n"
        "- UNIKAJ kalek z angielskiego i nieprzetłumaczonych/"
        "niespolszczonych słów — tekst ma brzmieć jak napisany od razu w "
        "tym języku przez native speakera.\n"
        f"{NUMBERS_AS_WORDS_RULE}\n\n"
        f"{continuation_instruction}\n\n"
        "--- POPRZEDNIA WYPOWIEDŹ MÓWCY B (nawiąż do niej) ---\n"
        f"{last_b_response if last_b_response else 'Brak poprzedniej wypowiedzi mówcy B.'}\n\n"
        "--- TWÓJ TEMAT (co masz poruszyć w tej turze) ---\n"
        f"{_format_topic_for_prompt(topic)}\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"text": "...", "tone": "...", "continues_previous_turn": true|false, '
        '"turn_closed": true|false}\n\n'
        f'"tone" MUSI być jedną z wartości: {", ".join(VALID_TONES)}.\n'
        '"continues_previous_turn" = true TYLKO jeśli Twoja wypowiedź jest '
        "kontynuacją niedomkniętej tury z poprzedniej sekcji (patrz "
        "instrukcja kontynuacji powyżej) — w innym wypadku false.\n"
        '"turn_closed" = true jeśli Twoja wypowiedź jest kompletną, '
        "zamkniętą myślą — false jeśli naturalnie kontynuowałaby się dalej "
        "(rzadkie, w większości przypadków true).\n"
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie."
    )


def _build_f1c_responder_prompt(
    topic: str,
    section_raw_text: str,
    language: str,
    continuation_context: dict | None,
    characters: dict,
    last_a_question: str,
) -> str:
    continuation_instruction = _build_continuation_instruction(
        continuation_context, this_turn_speaker="B"
    )

    return (
        "Napisz JEDNĄ turę mówcy B (responder) w naturalnym dialogu Q&A "
        f"o historii, w języku {language}.\n\n"
        "ZASADA ROLI: Mówca B to responder — niesie wiedzę, odpowiada, "
        "wyjaśnia.\n"
        "CHARAKTER MÓWCY B (wpływ na ton wypowiedzi, NIE na fakty "
        "historyczne):\n"
        f"{characters['character_b']['personality']}\n\n"
        f"{_gender_rule(characters['character_b'].get('gender'), 'MÓWCY B')}\n"
        "ZASADY NIENARUSZALNE:\n"
        "- Odpowiadasz na pytanie mówcy A podane poniżej w \"PYTANIE "
        "MÓWCY A\" — Twoja odpowiedź musi być rzeczowo związana z tym, o "
        "co A faktycznie zapytał(a), nie z osobnym, niezależnym tematem.\n"
        "- Wykorzystaj temat podany w \"TWÓJ TEMAT\" jako treść "
        "merytoryczną odpowiedzi, i \"ORYGINALNY TEKST ŹRÓDŁOWY\" do "
        "weryfikacji faktów.\n"
        "- Możesz rozwijać odpowiedź, dodawać przykłady z tekstu "
        "źródłowego, łączyć fakty we własne wyjaśnienie jak ekspert "
        "mówiący z własnej wiedzy — nie musi to być skondensowana "
        "definicja w jednym zdaniu, ale nie musi też być wyczerpującym "
        "wykładem.\n"
        "- Cała wypowiedź to JEDNA tura — co najmniej jedno pełne, sensowne "
        'zdanie, NIGDY jednosłowna odpowiedź typu "Tak.", "Racja.".\n'
        "- WYŁĄCZNIE czysty tekst do przeczytania na głos — bez "
        "didaskaliów, bez opisu intonacji, bez nawiasów, bez znaczników "
        "markdown, bez emoji. Idzie bezpośrednio do syntezatora mowy.\n"
        "- ZAKAZ meta-komentarzy o materiale źródłowym — nie wspominaj "
        '"eseju", "notatek", "tekstu źródłowego", "materiału" ani '
        "podobnych odniesień do procesu tworzenia tego odcinka. Wyjaśniaj "
        "fakty jak ekspert mówiący z własnej wiedzy, nie jak ktoś "
        "streszczający dokument.\n"
        f"- {SOURCE_META_BAN}\n"
        "- NIE wymyślaj i NIE wypowiadaj tytułu/nazwy odcinka.\n\n"
        "ZASADY WIERNOŚCI ŹRÓDŁU:\n"
        "- Trzymaj się faktów z tekstu źródłowego — nie koloryzuj, nie "
        "wymyślaj, nie dodawaj fantastycznych elementów.\n\n"
        "WYBÓR TONU GŁOSU (WAŻNE — wpływa na syntezę mowy, nie na treść):\n"
        "Oceń charakter/emocję TEJ KONKRETNEJ wypowiedzi i wybierz JEDEN "
        "najlepiej pasujący ton z listy:\n"
        f"{_format_tone_options_for_prompt()}\n"
        "Wybieraj na podstawie TEJ wypowiedzi (odpowiedzi którą piszesz "
        "teraz), nie całej rozmowy — różne tury tego samego mówcy mogą mieć "
        "różny ton.\n\n"
        "ZASADY JAKOŚCI JĘZYKOWEJ:\n"
        f"- Tekst musi być w BEZBŁĘDNYM, naturalnym języku {language} — "
        "poprawna gramatyka, poprawna odmiana słów, naturalne "
        "sformułowania.\n"
        "- ZAKAZANE jest użycie JAKICHKOLWIEK znaków z innych systemów "
        "pisma (chińskich, japońskich, koreańskich, cyrylicy, arabskich, "
        f"etc.) — CAŁY tekst musi być wyłącznie w alfabecie języka "
        f"{language} (dla polskiego: litery łacińskie + ąćęłńóśźż).\n"
        "- UNIKAJ kalek z angielskiego i nieprzetłumaczonych/"
        "niespolszczonych słów — tekst ma brzmieć jak napisany od razu w "
        "tym języku przez native speakera.\n"
        f"{NUMBERS_AS_WORDS_RULE}\n\n"
        f"{continuation_instruction}\n\n"
        "--- PYTANIE MÓWCY A (odpowiadasz na to) ---\n"
        f"{last_a_question}\n\n"
        "--- TWÓJ TEMAT (treść merytoryczna odpowiedzi) ---\n"
        f"{_format_topic_for_prompt(topic)}\n\n"
        "--- ORYGINALNY TEKST ŹRÓDŁOWY TEJ SEKCJI (do weryfikacji faktów) ---\n"
        f"{section_raw_text}\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"text": "...", "tone": "...", "continues_previous_turn": true|false, '
        '"turn_closed": true|false}\n\n'
        f'"tone" MUSI być jedną z wartości: {", ".join(VALID_TONES)}.\n'
        '"continues_previous_turn" = true TYLKO jeśli Twoja wypowiedź jest '
        "kontynuacją niedomkniętej tury z poprzedniej sekcji (patrz "
        "instrukcja kontynuacji powyżej) — w innym wypadku false.\n"
        '"turn_closed" = true jeśli Twoja wypowiedź jest kompletną, '
        "zamkniętą myślą — false jeśli naturalnie kontynuowałaby się dalej "
        "(rzadkie, w większości przypadków true).\n"
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie."
    )


def _build_continuation_instruction(
    continuation_context: dict | None, this_turn_speaker: str
) -> str:
    if continuation_context is None:
        return (
            "\nTo PIERWSZA tura całego odcinka — nie ma poprzedniej tury do "
            "kontynuowania. Napisz normalną, nową wypowiedź."
        )

    last_sentence = continuation_context["last_sentence"]
    last_speaker = continuation_context["last_speaker"]
    turn_was_closed = continuation_context["turn_was_closed"]

    if turn_was_closed or last_speaker != this_turn_speaker:
        return (
            "\nPoprzednia tura (innego mówcy albo już domknięta) zakończyła "
            "się — to jest NOWA, samodzielna wypowiedź, NIE kontynuacja "
            "zdania (continues_previous_turn = false)."
        )

    return (
        f'\nKONTEKST KONTYNUACJI: poprzednia sekcja skończyła się zdaniem: "{last_sentence}", '
        f"wypowiadanym przez mówcę {last_speaker} (to Ty w tej turze), i ta "
        "wypowiedź NIE była domknięta. Twoja odpowiedź musi KONTYNUOWAĆ tę "
        f"wypowiedź mówcy {last_speaker} po tym zdaniu, naturalnie, bez "
        "powtarzania go (continues_previous_turn = true)."
    )


def _expected_continues_previous_turn(
    continuation_context: dict | None, this_turn_speaker: str
) -> bool:
    if continuation_context is None:
        return False
    if (
        continuation_context["turn_was_closed"]
        or continuation_context["last_speaker"] != this_turn_speaker
    ):
        return False
    return True


def _run_f1c_single_turn(
    *,
    role: str,
    topic: str,
    section_raw_text: str,
    language: str,
    continuation_context: dict | None,
    characters: dict,
    section_index: int,
    turn_index: int,
    last_b_response: str | None,
    last_a_question: str | None,
) -> dict:
    speaker = ROLE_TO_SPEAKER[role]

    if role == "questioner":
        prompt = _build_f1c_questioner_prompt(
            topic, language, continuation_context, characters, last_b_response
        )
    else:
        prompt = _build_f1c_responder_prompt(
            topic, section_raw_text, language, continuation_context, characters,
            last_a_question,
        )

    raw_response = llm_client.generate(
        prompt=prompt,
        system=HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f1c_dialog",
    )
    _dump_raw_response(f"F1c_section{section_index}_turn{turn_index}_{speaker}", section_index, raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        hard_stop(
            phase="F1c",
            field="llm_response",
            value=raw_response[:500],
            reason=(
                f"odpowiedź LLM nie jest poprawnym JSON-em (sekcja "
                f"{section_index}, tura {turn_index}, mówca {speaker}): {exc}"
            ),
        )

    text = parsed.get("text")
    if not text or not text.strip():
        hard_stop(
            phase="F1c",
            field="llm_response.text",
            value=text,
            reason=(
                f"tura ma pusty lub brakujący text (sekcja {section_index}, "
                f"tura {turn_index}, mówca {speaker})"
            ),
        )

    word_count = len(text.split())
    if word_count < 2:
        hard_stop(
            phase="F1c",
            field="llm_response.text",
            value=text,
            reason=(
                f"tura ma tylko {word_count} słowo — zakaz jednosłownych "
                f"odpowiedzi (sekcja {section_index}, "
                f"tura {turn_index}, mówca {speaker})"
            ),
        )

    continues_previous_turn = _expected_continues_previous_turn(continuation_context, speaker)

    turn_closed = parsed.get("turn_closed")
    if not isinstance(turn_closed, bool):
        hard_stop(
            phase="F1c",
            field="llm_response.turn_closed",
            value=turn_closed,
            reason="pole musi być wartością bool (true/false)",
        )

    tone = parsed.get("tone")
    if tone not in VALID_TONES:
        hard_stop(
            phase="F1c",
            field="llm_response.tone",
            value=tone,
            reason=(
                f"tone musi być jedną z wartości {VALID_TONES} (sekcja "
                f"{section_index}, tura {turn_index}, mówca {speaker})"
            ),
        )

    return {
        "speaker": speaker,
        "text": text,
        "tone": tone,
        "continues_previous_turn": continues_previous_turn,
        "turn_closed": turn_closed,
    }


def run_f1c_write_dialog(
    plan: list[dict],
    section_raw_text: str,
    language: str,
    continuation_context: dict | None,
    characters: dict,
    section_index: int = -1,
    last_b_response: str | None = None,
) -> dict:
    if not plan:
        hard_stop(
            phase="F1c",
            field="plan",
            value=plan,
            reason="plan sekcji jest pusty — nie ma punktów do napisania",
        )

    turns: list[dict] = []
    running_last_b_response = last_b_response
    running_last_a_question: str | None = None
    first_turn_continues_previous_turn = False
    last_turn_closed = True

    for turn_index, point in enumerate(plan):
        role = point["role"]
        topic = point["topic"]

        this_turn_continuation_context = continuation_context if turn_index == 0 else None

        result = _run_f1c_single_turn(
            role=role,
            topic=topic,
            section_raw_text=section_raw_text,
            language=language,
            continuation_context=this_turn_continuation_context,
            characters=characters,
            section_index=section_index,
            turn_index=turn_index,
            last_b_response=running_last_b_response if role == "questioner" else None,
            last_a_question=running_last_a_question if role == "responder" else None,
        )

        if turn_index == 0:
            first_turn_continues_previous_turn = result["continues_previous_turn"]

        turns.append({"speaker": result["speaker"], "text": result["text"], "tone": result["tone"]})
        last_turn_closed = result["turn_closed"]

        if result["speaker"] == "B":
            running_last_b_response = result["text"]
        else:
            running_last_a_question = result["text"]

    return {
        "turns": turns,
        "continues_previous_turn": first_turn_continues_previous_turn,
        "last_turn_closed": last_turn_closed,
    }


def _format_character_role_for_prompt(characters: dict) -> str:
    return (
        f"Mówca A (questioner) — charakter: {characters['character_a']['personality']}\n"
        f"Mówca B (responder) — charakter: {characters['character_b']['personality']}"
    )


def _build_intro_prompt(characters: dict, language: str) -> str:
    return (
        "Napisz DWIE tury otwierające wideo-podcastu o historii, w języku "
        f"{language}. To Wstęp całego odcinka — pierwsze słowa, jakie "
        "słyszy słuchacz.\n\n"
        "CHARAKTERY ROZMÓWCÓW (wpływ na ton, NIE na treść historyczną):\n"
        f"{_format_character_role_for_prompt(characters)}\n\n"
        "ZASADY:\n"
        "- Tura 1, mówca A (questioner): przedstawia się i przedstawia "
        "gościa B. NIE wymyślaj i NIE wypowiadaj konkretnego tytułu/nazwy "
        "odcinka — nie masz takiej informacji. Możesz zapowiedzieć, że "
        "rozmowa będzie o historii przedchrześcijańskiej Europy w sposób "
        "ogólny, ale bez podawania sztywnego, brzmiącego jak nazwa "
        "pliku/tytuł roboczy sformułowania.\n"
        "- Tura 2, mówca B (responder): przedstawia się / wita się.\n"
        "- Dokładnie DWIE tury, w tej kolejności (A, potem B). Żadnej "
        "trzeciej tury.\n"
        "- KAŻDA tura to co najmniej jedno pełne, sensowne zdanie — NIGDY "
        'jednosłowna odpowiedź typu "Tak.", "Witam.".\n'
        "- Pole \"text\" to WYŁĄCZNIE czysty tekst do przeczytania na głos "
        "— bez didaskaliów, bez nawiasów, bez markdown, bez emoji.\n"
        f"- {SOURCE_META_BAN}\n"
        "ZASADY JAKOŚCI JĘZYKOWEJ:\n"
        f"- Tekst musi być w BEZBŁĘDNYM, naturalnym języku {language}.\n"
        "- ZAKAZANE jest użycie znaków z innych systemów pisma (chińskich, "
        "japońskich, koreańskich, cyrylicy, arabskich, etc.).\n"
        f"{NUMBERS_AS_WORDS_RULE}\n\n"
        "WYBÓR TONU GŁOSU (WAŻNE — wpływa na syntezę mowy, nie na treść):\n"
        "Dla KAŻDEJ z dwóch tur oceń jej charakter/emocję i wybierz JEDEN "
        "najlepiej pasujący ton z listy (tury mogą mieć RÓŻNY ton):\n"
        f"{_format_tone_options_for_prompt()}\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"turns": [{"speaker": "A", "text": "...", "tone": "..."}, '
        '{"speaker": "B", "text": "...", "tone": "..."}]}\n\n'
        f'"tone" KAŻDEJ tury MUSI być jedną z wartości: {", ".join(VALID_TONES)}.\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie."
    )


def run_intro(characters: dict, language: str) -> dict:
    prompt = _build_intro_prompt(characters, language)
    raw_response = llm_client.generate(
        prompt=prompt,
        system=HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f1c_dialog",
    )
    _dump_raw_response("intro", -1, raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        hard_stop(
            phase="intro",
            field="llm_response",
            value=raw_response[:500],
            reason=f"odpowiedź LLM nie jest poprawnym JSON-em: {exc}",
        )

    turns_raw = parsed.get("turns")
    if not isinstance(turns_raw, list):
        hard_stop(
            phase="intro",
            field="llm_response.turns",
            value=turns_raw,
            reason="pole 'turns' jest nieobecne albo nie jest listą",
        )

    if len(turns_raw) != 2:
        hard_stop(
            phase="intro",
            field="llm_response.turns",
            value=turns_raw,
            reason=f"Wstęp musi mieć dokładnie 2 tury, otrzymano {len(turns_raw)}",
        )

    expected_speakers = ("A", "B")
    turns: list[dict] = []
    for i, turn in enumerate(turns_raw):
        if not isinstance(turn, dict):
            hard_stop(
                phase="intro",
                field=f"llm_response.turns[{i}]",
                value=turn,
                reason="tura nie jest obiektem JSON",
            )

        speaker = turn.get("speaker")
        if speaker != expected_speakers[i]:
            hard_stop(
                phase="intro",
                field=f"llm_response.turns[{i}].speaker",
                value=speaker,
                reason=f"tura {i} musi mieć speaker='{expected_speakers[i]}'",
            )

        text = turn.get("text")
        if not text or not text.strip():
            hard_stop(
                phase="intro",
                field=f"llm_response.turns[{i}].text",
                value=text,
                reason="tura ma pusty lub brakujący text",
            )

        word_count = len(text.split())
        if word_count < 2:
            hard_stop(
                phase="intro",
                field=f"llm_response.turns[{i}].text",
                value=text,
                reason=(
                    f"tura ma tylko {word_count} słowo — zakaz jednosłownych "
                    f"odpowiedzi"
                ),
            )

        tone = turn.get("tone")
        if tone not in VALID_TONES:
            hard_stop(
                phase="intro",
                field=f"llm_response.turns[{i}].tone",
                value=tone,
                reason=f"tone musi być jedną z wartości {VALID_TONES}",
            )

        turns.append({"speaker": speaker, "text": text, "tone": tone})

    return {
        "turns": turns,
        "continues_previous_turn": False,
        "last_turn_closed": True,
    }


def _build_closing_prompt(characters: dict, language: str) -> str:
    return (
        "Napisz JEDNĄ turę zamykającą wideo-podcastu o historii, w "
        f"języku {language}. To Zakończenie całego odcinka — ostatnie "
        "słowa, jakie słyszy słuchacz.\n\n"
        "CHARAKTERY ROZMÓWCÓW (wpływ na ton, NIE na treść historyczną):\n"
        f"{_format_character_role_for_prompt(characters)}\n\n"
        "ZASADY:\n"
        "- Mówi WYŁĄCZNIE mówca A (questioner) — podsumowanie odcinka i "
        "pożegnanie. Mówca B NIE ma tu żadnej tury.\n"
        "- Podsumuj odcinek na podstawie tego, o czym faktycznie była "
        "rozmowa (masz to z kontekstu wcześniejszych sekcji) — NIE "
        "wymyślaj i NIE wypowiadaj sztywnego tytułu/nazwy odcinka, nie "
        "masz takiej informacji.\n"
        "- Dokładnie JEDNA tura, mówca A.\n"
        "- Tura to co najmniej jedno pełne, sensowne zdanie — NIGDY "
        'jednosłowna odpowiedź typu "Dziękuję.", "To wszystko.".\n'
        "- Pole \"text\" to WYŁĄCZNIE czysty tekst do przeczytania na głos "
        "— bez didaskaliów, bez nawiasów, bez markdown, bez emoji.\n"
        f"- {SOURCE_META_BAN}\n"
        "ZASADY JAKOŚCI JĘZYKOWEJ:\n"
        f"- Tekst musi być w BEZBŁĘDNYM, naturalnym języku {language}.\n"
        "- ZAKAZANE jest użycie znaków z innych systemów pisma (chińskich, "
        "japońskich, koreańskich, cyrylicy, arabskich, etc.).\n"
        f"{NUMBERS_AS_WORDS_RULE}\n\n"
        "WYBÓR TONU GŁOSU (WAŻNE — wpływa na syntezę mowy, nie na treść):\n"
        "Oceń charakter/emocję tej wypowiedzi i wybierz JEDEN najlepiej "
        "pasujący ton z listy:\n"
        f"{_format_tone_options_for_prompt()}\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"turns": [{"speaker": "A", "text": "...", "tone": "..."}]}\n\n'
        f'"tone" MUSI być jedną z wartości: {", ".join(VALID_TONES)}.\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie."
    )


def run_closing(characters: dict, language: str) -> dict:
    prompt = _build_closing_prompt(characters, language)
    raw_response = llm_client.generate(
        prompt=prompt,
        system=HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f1c_dialog",
    )
    _dump_raw_response("closing", -1, raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        hard_stop(
            phase="closing",
            field="llm_response",
            value=raw_response[:500],
            reason=f"odpowiedź LLM nie jest poprawnym JSON-em: {exc}",
        )

    turns_raw = parsed.get("turns")
    if not isinstance(turns_raw, list):
        hard_stop(
            phase="closing",
            field="llm_response.turns",
            value=turns_raw,
            reason="pole 'turns' jest nieobecne albo nie jest listą",
        )

    if len(turns_raw) != 1:
        hard_stop(
            phase="closing",
            field="llm_response.turns",
            value=turns_raw,
            reason=f"Zakończenie musi mieć dokładnie 1 turę, otrzymano {len(turns_raw)}",
        )

    turn = turns_raw[0]
    if not isinstance(turn, dict):
        hard_stop(
            phase="closing",
            field="llm_response.turns[0]",
            value=turn,
            reason="tura nie jest obiektem JSON",
        )

    speaker = turn.get("speaker")
    if speaker != "A":
        hard_stop(
            phase="closing",
            field="llm_response.turns[0].speaker",
            value=speaker,
            reason="Zakończenie musi mieć speaker='A' (bez ingerencji B)",
        )

    text = turn.get("text")
    if not text or not text.strip():
        hard_stop(
            phase="closing",
            field="llm_response.turns[0].text",
            value=text,
            reason="tura ma pusty lub brakujący text",
        )

    word_count = len(text.split())
    if word_count < 2:
        hard_stop(
            phase="closing",
            field="llm_response.turns[0].text",
            value=text,
            reason=(
                f"tura ma tylko {word_count} słowo — zakaz jednosłownych "
                f"odpowiedzi"
            ),
        )

    tone = turn.get("tone")
    if tone not in VALID_TONES:
        hard_stop(
            phase="closing",
            field="llm_response.turns[0].tone",
            value=tone,
            reason=f"tone musi być jedną z wartości {VALID_TONES}",
        )

    return {
        "turns": [{"speaker": speaker, "text": text, "tone": tone}],
        "continues_previous_turn": False,
        "last_turn_closed": True,
    }


def merge_section_dialogs(section_results: list[dict]) -> list[dict]:
    merged_turns: list[dict] = []

    for section_index, section_result in enumerate(section_results):
        section_turns = section_result["turns"]

        for turn_index_in_section, turn in enumerate(section_turns):
            continues_previous = False

            if turn_index_in_section == 0 and section_index > 0:
                previous_section_result = section_results[section_index - 1]
                previous_last_turn_closed = previous_section_result["last_turn_closed"]
                this_continues_previous_turn = section_result["continues_previous_turn"]
                continues_previous = (
                    previous_last_turn_closed is False
                    and this_continues_previous_turn is True
                )

            merged_turns.append({
                "speaker": turn["speaker"],
                "text": turn["text"],
                "tone": turn["tone"],
                "continues_previous": continues_previous,
            })

    return merged_turns


CJK_PATTERN = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\uac00-\ud7af]"
)


def _build_casting_prompt() -> str:
    return (
        "Wygeneruj opis castingu dwóch współczesnych postaci dla "
        "wideo-podcastu o historii. Obie postacie żyją w XXI wieku i "
        "rozmawiają O historii z perspektywy współczesnej — NIE wcielają "
        "się w nikogo z przeszłości.\n\n"
        "Postać A: reporterka/dziennikarka, ~25-40 lat, prowadzi rozmowę, "
        "zadaje pytania. Strój smart-casual, współczesny, profesjonalny. "
        "Postać B: ekspert/historyk, ~40-60 lat, odpowiada na pytania, "
        "wyjaśnia. Strój akademicki (marynarka/sweter), współczesny, "
        "profesjonalny.\n\n"
        "Obie postacie siedzą w gabinecie/biurze historyka — książki, "
        "regały, biurko, stonowany akademicki wystrój.\n\n"
        "Dla każdej postaci podaj:\n"
        "1. description: krótki opis wieku/wyglądu fizycznego, ubrania, "
        "fryzury, ogólnego wyrazu/postawy. Rozróżnialność wizualna "
        "obowiązkowa (inny wiek, inny dominujący kolor ubrania, inna "
        "sylwetka/fryzura). NIE podawaj nazwisk rozpoznawalnych, realnych "
        "osób publicznych — to mają być archetypy roli, nie konkretne osoby.\n"
        "2. personality: krótki opis CHARAKTERU/OSOBOWOŚCI (np. sposób "
        "mówienia, temperament, nastawienie) — bez odniesień do wyglądu "
        "fizycznego. To pole posłuży do pisania dialogu \"z ludzkim "
        "pierwiastkiem\", nie do generowania obrazu.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"character_a": {"description": "...", "personality": "..."}, '
        '"character_b": {"description": "...", "personality": "..."}, '
        '"setting": "..."}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie."
    )


def generate_character_casting() -> dict:
    prompt = _build_casting_prompt()
    raw_response = llm_client.generate(
        prompt=prompt,
        system=HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="casting",
    )

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        hard_stop(
            phase="casting",
            field="casting.llm_response",
            value=raw_response[:500],
            reason=f"odpowiedź LLM nie jest poprawnym JSON-em: {exc}",
        )

    for key in ("character_a", "character_b", "setting"):
        if key not in parsed:
            hard_stop(
                phase="casting",
                field=f"casting.llm_response.{key}",
                value=None,
                reason=f"brakujące pole '{key}' w odpowiedzi castingu",
            )

    for char_key in ("character_a", "character_b"):
        char_obj = parsed[char_key] if isinstance(parsed[char_key], dict) else None
        for field in ("description", "personality"):
            value = char_obj.get(field) if char_obj is not None else None
            if not value or not value.strip():
                hard_stop(
                    phase="casting",
                    field=f"casting.llm_response.{char_key}.{field}",
                    value=value,
                    reason=f"pusty lub brakujący '{field}' postaci",
                )

    return parsed


def _build_review_prompt(text: str) -> str:
    return (
        "Poniższy tekst ma być w bezbłędnym, naturalnym języku polskim. "
        "Sprawdź go pod kątem:\n"
        "1. Błędów językowych (gramatyka, odmiana, kalki z innych języków).\n"
        "2. Obecności JAKICHKOLWIEK znaków z innych systemów pisma "
        "(chińskich, japońskich, koreańskich, cyrylicy, arabskich, etc.) — usuń je "
        "i zastąp poprawnym polskim słowem.\n\n"
        "Zwróć POPRAWIONĄ wersję tekstu — jeśli tekst był już poprawny, "
        "zwróć go bez zmian. Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"corrected_text": "..."}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- TEKST DO SPRAWDZENIA ---\n"
        f"{text}"
    )


def review_casting_text(text: str) -> str:
    prompt = _build_review_prompt(text)
    raw_response = llm_client.generate(
        prompt=prompt,
        json_mode=True,
        config_key="llm_reviewer",
    )

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        hard_stop(
            phase="casting",
            field="casting.review.llm_response",
            value=raw_response[:500],
            reason=f"odpowiedź recenzenta nie jest poprawnym JSON-em: {exc}",
        )

    corrected_text = parsed.get("corrected_text")
    if not corrected_text or not corrected_text.strip():
        hard_stop(
            phase="casting",
            field="casting.review.llm_response.corrected_text",
            value=corrected_text,
            reason="recenzent zwrócił pusty lub brakujący corrected_text",
        )

    corrected_text = CJK_PATTERN.sub("", corrected_text)

    return corrected_text


def run_casting() -> dict:
    casting = generate_character_casting()
    cfg = load_config()
    dialog_cfg = cfg.get("dialog", {})
    gender_a = dialog_cfg.get("gender_a", "female")
    gender_b = dialog_cfg.get("gender_b", "male")
    return {
        "character_a": {
            "description": review_casting_text(casting["character_a"]["description"]),
            "personality": review_casting_text(casting["character_a"]["personality"]),
            "gender": gender_a,
        },
        "character_b": {
            "description": review_casting_text(casting["character_b"]["description"]),
            "personality": review_casting_text(casting["character_b"]["personality"]),
            "gender": gender_b,
        },
        "setting": review_casting_text(casting["setting"]),
    }


def run_f1d_merge_validate(section_results: list[dict]) -> list[dict]:
    turns = merge_section_dialogs(section_results)
    turns = merge_consecutive_same_speaker(turns)
    validate_alternation(turns)
    return turns


def merge_consecutive_same_speaker(turns: list[dict]) -> list[dict]:
    if not turns:
        return []

    merged: list[dict] = [dict(turns[0])]
    for turn in turns[1:]:
        if turn["speaker"] == merged[-1]["speaker"]:
            merged[-1]["text"] = merged[-1]["text"].rstrip() + " " + turn["text"].lstrip()
        else:
            merged.append(dict(turn))
    return merged


def validate_alternation(turns: list[dict]) -> None:
    for i in range(1, len(turns)):
        prev_speaker = turns[i - 1]["speaker"]
        curr_speaker = turns[i]["speaker"]
        if prev_speaker == curr_speaker:
            hard_stop(
                phase="F1d",
                field=f"turns[{i}].speaker",
                value=curr_speaker,
                reason=(
                    f"naruszenie alternacji A/B po scaleniu — turns[{i-1}] i "
                    f"turns[{i}] mają tego samego mówcę ('{curr_speaker}'); to "
                    f"błąd logiki merge_consecutive_same_speaker, nie LLM"
                ),
            )


def run_f1(podcast_id: str) -> None:
    import sys
    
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

    paths = existing_podcast_paths(podcast_id)

    if not paths.source_json.exists():
        hard_stop(
            phase="F1",
            field="raw/source.json",
            value=str(paths.source_json),
            reason="plik nie istnieje — czy F0 zakończyło się poprawnie?",
        )

    with paths.source_json.open("r", encoding="utf-8") as f:
        source_data = json.load(f)

    title = source_data["title"]
    language = source_data["language"]
    source_text = source_data["source_text"]

    global HISTORICAL_TRUTH_SYSTEM_PROMPT
    culture_id = read_podcast_culture(paths)
    HISTORICAL_TRUTH_SYSTEM_PROMPT = historical_truth_system_prompt(culture_id)
    print(f"[F1] Kultura odcinka: {culture_id}", flush=True)

    print("[Casting] Generowanie postaci A/B + recenzja...", flush=True)
    characters = run_casting()
    print("[Casting] OK — postacie wygenerowane i zrecenzowane.", flush=True)

    print(f"[F1a] Segmentacja eseju ({len(source_text.split())} słów)...", flush=True)
    sections = run_f1a_segment_essay(source_text)
    print(f"[F1a] OK — {len(sections)} sekcji.", flush=True)

    print("\n[Wstęp] Generowanie tur otwierających...", flush=True)
    intro_result = run_intro(characters=characters, language=language)
    print(f"[Wstęp] OK — {len(intro_result['turns'])} tury.", flush=True)

    all_results: list[dict] = [intro_result]

    
    last_b_response: str | None = intro_result["turns"][-1]["text"]
    
    last_intro_turn = intro_result["turns"][-1]
    continuation_context: dict | None = {
        "last_sentence": last_intro_turn["text"],
        "last_speaker": last_intro_turn["speaker"],
        "turn_was_closed": intro_result["last_turn_closed"],
    }

    for i, section in enumerate(sections):
        word_count = len(section["raw_text"].split())
        print(f"\n[Sekcja {i+1}/{len(sections)}] ({word_count} słów)", flush=True)

        print(f"[F1b] Plan rozmowy dla sekcji {i+1}...", flush=True)
        plan = run_f1b_plan_section(section["raw_text"], section_index=i)
        print(f"[F1b] OK — {len(plan)} punktów planu.", flush=True)

        print(f"[F1c] Pisanie dialogu dla sekcji {i+1}...", flush=True)
        dialog_result = run_f1c_write_dialog(
            plan=plan,
            section_raw_text=section["raw_text"],
            language=language,
            continuation_context=continuation_context,
            characters=characters,
            section_index=i,
            last_b_response=last_b_response,
        )
        print(f"[F1c] OK — {len(dialog_result['turns'])} tur.", flush=True)
        all_results.append(dialog_result)

        last_turn = dialog_result["turns"][-1]
        turns_by_b = [t for t in reversed(dialog_result["turns"]) if t["speaker"] == "B"]
        if turns_by_b:
            last_turn_b = turns_by_b[0]
            last_b_response = last_turn_b["text"]

        continuation_context = {
            "last_sentence": last_turn["text"],
            "last_speaker": last_turn["speaker"],
            "turn_was_closed": dialog_result["last_turn_closed"],
        }

    print("\n[Zakończenie] Generowanie tury zamykającej...", flush=True)
    closing_result = run_closing(characters=characters, language=language)
    print(f"[Zakończenie] OK — {len(closing_result['turns'])} tura.", flush=True)
    all_results.append(closing_result)

    print(f"\n[F1d] Scalenie {len(all_results)} bloków + scalanie alternacji A/B...", flush=True)
    turns = run_f1d_merge_validate(all_results)
    print(f"[F1d] OK — {len(turns)} tur łącznie.", flush=True)

    with paths.scenario_json.open("w", encoding="utf-8") as f:
        json.dump({"turns": turns}, f, ensure_ascii=False, indent=2)

    with paths.characters_json.open("w", encoding="utf-8") as f:
        json.dump(characters, f, ensure_ascii=False, indent=2)

    print(f"\nF1 — gotowe. Zapisano: {paths.scenario_json}, {paths.characters_json}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="F1 — LLM dialog")
    parser.add_argument("podcast_id")
    args = parser.parse_args()

    try:
        run_f1(args.podcast_id)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()