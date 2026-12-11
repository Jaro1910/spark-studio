from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from src.common.cultures import historical_truth_system_prompt, read_podcast_culture
from src.common.errors import PipelineStopError, hard_stop
from src.common.project_paths import existing_podcast_paths
from src.common import llm_client
from src.common.config import load_config

DEBUG_DUMP_DIR = Path("debug_dumps") / "f1n_narration"


def _dump_raw_response(raw_response: str, tag: str = "narration") -> None:
    try:
        DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        (DEBUG_DUMP_DIR / f"{tag}_{timestamp}.json").write_text(
            raw_response, encoding="utf-8"
        )
    except OSError:
        pass


HISTORICAL_TRUTH_SYSTEM_PROMPT = historical_truth_system_prompt(None)

SOURCE_META_BAN = (
    "ZAKAZ meta-komentarzy o materiale źródłowym — wypowiedź ma brzmieć "
    "jak głos eksperta/narratora mówiącego z własnej wiedzy, NIE jak "
    "referowanie dokumentu. NIE używaj żadnego z tych (ani podobnych) "
    'zwrotów: "w tym tekście", "w tekście", "w tym materiale", '
    '"w materiałach", "w materiale", "na podstawie dostarczonych źródeł", '
    '"na podstawie źródeł", "według źródeł", "w dostarczonym materiale", '
    '"w eseju", "w notatkach", "w dokumencie", "z tekstu źródłowego", '
    '"jak czytamy", "jak podaje tekst". NIE wspominaj o eseju, notatkach, '
    "tekście źródłowym, materiale ani o procesie tworzenia tego odcinka "
    "w JAKIEJKOLWIEK formie."
)

NUMBERS_AS_WORDS_RULE = (
    "- WSZYSTKIE liczby zapisuj SŁOWNIE, nie cyframi — w gramatycznie "
    "poprawnej formie i odmianie wymuszonej przez kontekst zdania. To "
    "dotyczy dat, lat, wieków, liczebników głównych i porządkowych, "
    "wszystkiego. Rozróżniaj formę głównego liczebnika od porządkowego: "
    'np. rok "928" w dacie to "dziewięćset dwudziesty ósmy rok" '
    '(porządkowy, bo to KTÓRY rok), a "było ich 28" to "było ich '
    'dwadzieścia osiem" (główny, bo to ILE). Wiek zapisz słownie, nie '
    'jako liczbę rzymską/arabską. Zamiast "p.n.e."/"n.e." pisz w pełni '
    '"przed naszą erą"/"naszej ery" (to też redukuje liczbę skrótów z '
    "kropką w środku zdania — patrz NO_ABBREVIATIONS_RULE). Tekst idzie "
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

NO_ABBREVIATIONS_RULE = (
    "- NIE używaj skrótów ze skróconą formą z kropką w środku zdania — "
    'pisz pełnymi słowami: "między innymi" (NIE "m.in."), "tak zwany" '
    '(NIE "tzw."), "na przykład" (NIE "np."), "to znaczy" (NIE "tzn."), '
    '"i tak dalej" (NIE "itd."), "i tym podobne" (NIE "itp."). Taki skrót '
    "z kropką w środku zdania myli mechaniczny podział narracji na "
    "pojedyncze zdania (każda kropka kończąca zdanie staje się granicą "
    "kolejnej scemy wideo) — pisanie pełnymi słowami eliminuje ten problem "
    "u źródła."
)


def _build_extract_prompt(source_text: str, min_points: int, max_points: int) -> str:
    return (
        f"Z poniższego eseju o historii przedchrześcijańskiej Europy wybierz "
        f"OD {min_points} DO {max_points} NAJWAŻNIEJSZYCH, RÓŻNYCH od siebie "
        "elementów — faktów, metod, zjawisk albo sposobów działania — "
        "najlepiej nadających się na osobne sceny krótkiego materiału "
        "wideo.\n\n"
        "ZASADY:\n"
        f"- MINIMUM {min_points}, MAKSIMUM {max_points} punktów, KAŻDY o "
        "INNEJ rzeczy. Żadnych powtórzeń ani dwóch wariantów tego samego "
        "(to najważniejsze — ma uciąć powtarzalność narracji). Jeśli esej "
        f"zawiera więcej niż {max_points} odrębnych elementów, wybierz "
        f"{max_points} najciekawszych.\n"
        "- Każdy punkt KONKRETNY i na tyle szczegółowy, że da się z niego "
        "zrobić jedną scenę: co, jak, dlaczego. Przykład dobrego punktu: "
        "\"cień pionowo wbitego patyka w południe jest najkrótszy i wskazuje "
        "północ\". Zły (za ogólny): \"orientacja w terenie\".\n"
        "- Trzymaj się treści eseju — nie zmyślaj faktów ani rzeczy, których "
        "tam nie ma.\n"
        "- Punkty w kolejności, w jakiej najlepiej opowiedzieć je w narracji.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"points": ["punkt pierwszy", "punkt drugi", "..."]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- TEKST ŹRÓDŁOWY ---\n"
        f"{source_text}"
    )


def _build_extract_more_prompt(
    source_text: str,
    found_points: list[str],
    n_more_min: int,
    n_more_max: int,
) -> str:
    found_block = "\n".join(f"  {i+1}. {p}" for i, p in enumerate(found_points))
    return (
        "Z poniższego eseju o historii przedchrześcijańskiej Europy "
        "wyciągnięto DOTĄD następujące elementy (fakty, metody, zjawiska):\n"
        f"{found_block}\n\n"
        "Esej zawiera WIĘCEJ odrębnych elementów niż powyższa lista. "
        f"Znajdź OD {n_more_min} DO {n_more_max} KOLEJNYCH, INNYCH "
        "elementów — takich, których NIE MA na liście powyżej i które nie "
        "są wariantem/parafrazą żadnego punktu z listy.\n\n"
        "ZASADY:\n"
        "- Zwróć WYŁĄCZNIE NOWE punkty (bez powtarzania listy powyżej).\n"
        "- Każdy punkt KONKRETNY i na tyle szczegółowy, że da się z niego "
        "zrobić jedną scenę: co, jak, dlaczego.\n"
        "- Trzymaj się treści eseju — nie zmyślaj faktów ani rzeczy, "
        "których tam nie ma.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"points": ["nowy punkt pierwszy", "nowy punkt drugi", "..."]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- TEKST ŹRÓDŁOWY ---\n"
        f"{source_text}"
    )


def _parse_points_response(raw: str, context: str) -> list[str]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    points = parsed.get("points")
    if not isinstance(points, list):
        return []
    return [str(p).strip() for p in points if str(p).strip()]


def _normalize_point(p: str) -> str:
    return " ".join(p.lower().split())


def extract_key_points(
    source_text: str,
    min_points: int,
    max_points: int,
    system: str | None = None,
    max_retries: int = 2,
) -> list[str]:
    prompt = _build_extract_prompt(source_text, min_points, max_points)
    raw = llm_client.generate(
        prompt=prompt,
        system=system or HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f1n_extract",
    )
    _dump_raw_response(raw, tag="keypoints")

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        looks_truncated = not raw.rstrip().endswith("}")
        reason = (
            f"odpowiedź LLM (ekstrakcja punktów) jest UCIĘTA: {exc}. "
            "Zwiększ llm.stage_num_ctx.f1n_extract w configu."
            if looks_truncated else
            f"odpowiedź LLM (ekstrakcja punktów) nie jest poprawnym JSON-em: {exc}"
        )
        hard_stop(phase="F1n", field="llm_response.points", value=raw[:500], reason=reason)

    points_raw = parsed.get("points")
    if not isinstance(points_raw, list) or not points_raw:
        hard_stop(
            phase="F1n",
            field="llm_response.points",
            value=points_raw,
            reason="pole 'points' jest puste, nieobecne albo nie jest listą",
        )

    points: list[str] = []
    seen: set[str] = set()
    for p in points_raw:
        p = str(p).strip()
        key = _normalize_point(p)
        if p and key not in seen:
            seen.add(key)
            points.append(p)

    if not points:
        hard_stop(
            phase="F1n", field="llm_response.points", value=parsed.get("points"),
            reason="lista punktów po oczyszczeniu jest pusta",
        )

    print(f"  [F1n] wyciągnięto {len(points)} punktów (widełki: {min_points}-{max_points}).", flush=True)

    attempt = 0
    while len(points) < min_points and attempt < max_retries:
        attempt += 1
        n_more_min = min_points - len(points)
        n_more_max = max_points - len(points)
        print(
            f"  [F1n] za mało punktów ({len(points)} < {min_points}) — "
            f"dogrywka {attempt}/{max_retries}: proszę o {n_more_min}-{n_more_max} "
            "KOLEJNYCH punktów (znalezione zachowane).", flush=True,
        )
        raw_more = llm_client.generate(
            prompt=_build_extract_more_prompt(source_text, points, n_more_min, n_more_max),
            system=system or HISTORICAL_TRUTH_SYSTEM_PROMPT,
            json_mode=True,
            stage="f1n_extract",
        )
        _dump_raw_response(raw_more, tag=f"keypoints_more_{attempt}")

        added = 0
        for p in _parse_points_response(raw_more, context=f"dogrywka {attempt}"):
            key = _normalize_point(p)
            if key in seen:
                continue
            seen.add(key)
            points.append(p)
            added += 1
            if len(points) >= max_points:
                break
        print(f"  [F1n] dogrywka {attempt}: +{added} nowych punktów (razem {len(points)}).", flush=True)
        if added == 0:
            break

    if len(points) > max_points:
        print(
            f"  [F1n] za dużo punktów ({len(points)} > {max_points}) — "
            f"przycinam do pierwszych {max_points}.", flush=True,
        )
        points = points[:max_points]

    if len(points) < min_points:
        print(
            f"  [F1n] UWAGA: po dogrywkach nadal {len(points)} < {min_points} "
            "punktów — zapisuję znalezione i kontynuuję (esej może faktycznie "
            "nie zawierać więcej odrębnych elementów).", flush=True,
        )

    return points


def _build_narration_prompt(
    source_text: str, key_points: list[str], approx_words_per_scene: int,
) -> str:
    numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(key_points, 1))
    n = len(key_points)
    return (
        f"Poniżej jest LISTA {n} punktów (najważniejsze elementy wybrane z "
        "eseju) oraz pełny esej jako KONTEKST. Napisz narrację do nagrania "
        "głosowego (jeden narrator, głos eksperta): DLA KAŻDEGO PUNKTU jedno "
        "pełne, samodzielne zdanie po polsku, w tej samej kolejności co "
        "punkty.\n\n"
        "ZASADY:\n"
        f"- Dokładnie JEDNO zdanie na punkt -> {n} zdań, w kolejności punktów. "
        "Punkt 1 -> zdanie 1, punkt 2 -> zdanie 2, i tak dalej.\n"
        "- Każde zdanie niesie KONKRETNĄ wiedzę z danego punktu (co, jak, "
        "dlaczego), jasno i obrazowo, jak tłumaczy ekspert — widz ma się "
        "czegoś NAUCZYĆ, to nie ma być ogólnikowa, nastrojowa scenka.\n"
        "- Korzystaj z eseju dla detali i poprawności, ale trzymaj się TEMATU "
        "danego punktu; NIE mieszaj treści między punktami i NIE powtarzaj "
        "tej samej myśli w różnych zdaniach (każde zdanie o czym innym).\n"
        "- Nie zmyślaj postaci ani fabuły — opisuj wiedzę i sposoby działania, "
        "nie wymyśloną historyjkę o bohaterze.\n"
        f"- Każde zdanie pełne, zakończone kropką, niezbyt długie (do mniej "
        f"więcej {approx_words_per_scene} słów), tak by dało się je "
        "zilustrować jednym konkretnym, widzialnym obrazem.\n\n"
        f"{SOURCE_META_BAN}\n\n"
        f"{NUMBERS_AS_WORDS_RULE}\n\n"
        f"{NO_ABBREVIATIONS_RULE}\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"sentences": ["zdanie do punktu 1", "zdanie do punktu 2", "..."]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- PUNKTY (po jednym zdaniu na każdy) ---\n"
        f"{numbered}\n\n"
        "--- ESEJ (KONTEKST, dla detali i poprawności) ---\n"
        f"{source_text}"
    )


def run_f1n_generate_narration(
    source_text: str, key_points: list[str], approx_words_per_scene: int,
    system: str | None = None,
) -> list[str]:
    prompt = _build_narration_prompt(source_text, key_points, approx_words_per_scene)
    raw_response = llm_client.generate(
        prompt=prompt,
        system=system or HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f1n_narration",
    )
    _dump_raw_response(raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        looks_truncated = not raw_response.rstrip().endswith("}")
        if looks_truncated:
            reason = (
                f"odpowiedź LLM jest UCIĘTA (nie kończy się '}}'): {exc}. "
                "Najpewniej esej przekroczył okno kontekstu — zwiększ "
                "llm.stage_num_ctx.f1n_narration w configu."
            )
        else:
            reason = f"odpowiedź LLM nie jest poprawnym JSON-em: {exc}"
        hard_stop(phase="F1n", field="llm_response", value=raw_response[:500], reason=reason)

    sentences = parsed.get("sentences")
    if not isinstance(sentences, list) or not sentences:
        hard_stop(
            phase="F1n",
            field="llm_response.sentences",
            value=sentences,
            reason="pole 'sentences' jest puste, nieobecne albo nie jest listą",
        )

    sentences = [str(s).strip() for s in sentences if str(s).strip()]
    if not sentences:
        hard_stop(
            phase="F1n", field="llm_response.sentences", value=parsed.get("sentences"),
            reason="lista zdań po oczyszczeniu jest pusta",
        )

    total_words = sum(len(s.split()) for s in sentences)
    if len(sentences) != len(key_points):
        print(
            f"  [F1n] UWAGA: {len(sentences)} zdań przy {len(key_points)} punktach "
            "(LLM nie trzymał się 1:1) — przyjmuję tyle, ile przyszło.",
            flush=True,
        )
    print(
        f"  [F1n] narracja: {len(sentences)} zdań/scen, {total_words} słów "
        "(1 zdanie = 1 punkt = 1 scena).", flush=True,
    )
    return sentences


GEMMA_CORRECTION_SYSTEM_PROMPT = (
    "Jesteś skrupulatnym redaktorem tekstu po polsku. Poprawiasz błędy "
    "językowe ORAZ ewidentne błędy słowne i merytoryczne, tak aby tekst był "
    "poprawny i MIAŁ SENS. Nie przepisujesz jednak treści od nowa, nie "
    "dodajesz nowych faktów i nie zmieniasz tego, co już jest poprawne."
)


def _build_correction_prompt(sentences: list[str]) -> str:
    listing = "\n".join(f"{i}. {s}" for i, s in enumerate(sentences, 1))
    n = len(sentences)
    return (
        f"Poniżej jest {n} zdań narracji po polsku (każde to osobna scena "
        "wideo), które pójdą PROSTO do syntezatora mowy. W KAŻDYM zdaniu "
        "popraw błędy językowe ORAZ ewidentne błędy słowne i merytoryczne, "
        "tak aby zdanie było poprawne i MIAŁO SENS.\n\n"
        "1) BŁĘDY JĘZYKOWE:\n"
        "- liczebniki i liczby zapisane słownie — poprawna forma i odmiana "
        "(główne i porządkowe),\n"
        "- zgodność liczby pojedynczej i mnogiej oraz rodzaju, np. "
        '"dwa gwiazdy" -> "dwie gwiazdy", "całą rok" -> "cały rok", '
        '"dokładnym obserwacją" -> "dokładną obserwacją",\n'
        "- zgodność przypadków i końcówek w zdaniu,\n"
        '- literówki oraz urwane/niepełne słowa, np. "wyimaginą" -> '
        '"wyimaginowaną",\n'
        "- oczywiste błędy składniowe i brakujące słowa, np. "
        '"więc trakcie zagubienia" -> "więc w trakcie zagubienia".\n\n'
        "2) BŁĘDY SŁOWNE I MERYTORYCZNE (tylko EWIDENTNE — gdy słowo jest "
        "wyraźnie źle użyte albo zdanie nie ma sensu):\n"
        '- źle dobrane słowo, np. "wątki z drzewa pocięte" (wątek = nitka) '
        '-> "nacięcia/karby na drzewie"; "pożar ratunkowy" -> "sygnał '
        'ratunkowy" (trzy ogniska to sygnał, nie pożar),\n'
        '- błędna fraza, np. "Wysokiej wiosny" -> "Wczesną wiosną",\n'
        "- ZMYŚLONE imiona/postaci wstawione tam, gdzie tekst jest "
        'rzeczowy, np. "stosowane codziennie przez Sławnika wychodzącego '
        'na południe" -> usuń wymyśloną postać i zostaw rzeczową treść '
        '("stosowane na co dzień w terenie"). UWAGA: NIE ruszaj prawdziwych, '
        'poprawnych nazw (np. "Gwiazda Polarna", "Wielki Wóz").\n\n'
        "TWARDE ZASADY (hamulce, żeby nie przesadzić):\n"
        "- Poprawiaj TYLKO to, co jest wyraźnie błędne albo bezsensowne. "
        "Zdanie, które już jest poprawne i ma sens, PRZEPISZ BEZ ZMIAN.\n"
        "- NIE dodawaj NOWYCH faktów ani szczegółów, których w zdaniu nie "
        "ma. NIE zmieniaj faktów, które są poprawne. NIE przepisuj zdania od "
        "nowa dla samego stylu — minimalna zmiana naprawiająca błąd.\n"
        f"- Zwróć DOKŁADNIE {n} zdań, w TEJ SAMEJ kolejności (zdanie 1 -> "
        "poprawione zdanie 1, itd.). NIE łącz, nie dziel, nie dodawaj i nie "
        "usuwaj zdań.\n"
        "- Liczby zostaw zapisane SŁOWNIE — NIE zamieniaj ich na cyfry "
        "(tekst czyta lektor).\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie:\n"
        '{"sentences": ["poprawione zdanie 1", "poprawione zdanie 2", "..."]}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- ZDANIA DO KOREKTY ---\n"
        f"{listing}"
    )


def correct_narration_with_gemma(sentences: list[str]) -> list[str]:
    try:
        prompt = _build_correction_prompt(sentences)
        raw = llm_client.generate(
            prompt=prompt,
            system=GEMMA_CORRECTION_SYSTEM_PROMPT,
            json_mode=True,
            config_key="llm_reviewer",
        )
        _dump_raw_response(raw, tag="correction")

        parsed = json.loads(raw)
        corrected = parsed.get("sentences")
        if not isinstance(corrected, list):
            print("  [F1n] UWAGA: gemma nie zwróciła listy zdań — zostawiam oryginał.", flush=True)
            return sentences

        corrected = [str(s).strip() for s in corrected if str(s).strip()]
        if len(corrected) != len(sentences):
            print(
                f"  [F1n] UWAGA: gemma zwróciła {len(corrected)} zdań zamiast "
                f"{len(sentences)} — rozjechałoby sceny, zostawiam oryginał.",
                flush=True,
            )
            return sentences

        print("  [F1n] korekta gemmą OK (liczba zdań zachowana).", flush=True)
        return corrected
    except Exception as exc:
        print(
            f"  [F1n] UWAGA: korekta gemmą nie powiodła się ({type(exc).__name__}: "
            f"{exc}) — zostawiam oryginalną narrację.", flush=True
        )
        return sentences

KNOWN_ABBREVIATIONS = (
    "np", "tzw", "tzn", "m.in", "itd", "itp", "dr", "mgr", "prof", "ul",
    "w.n.e", "p.n.e", "n.e", "godz", "tys", "mln", "mld", "r", "w",
)

_SENTENCE_END_PATTERN = re.compile(
    r"(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ])"
)


def _ends_with_known_abbreviation(text_before_split: str) -> bool:
    stripped = text_before_split.rstrip().rstrip(".")
    for abbrev in KNOWN_ABBREVIATIONS:
        if stripped.endswith(abbrev) and len(stripped) >= len(abbrev):
            char_before = stripped[: -len(abbrev)][-1:] if len(stripped) > len(abbrev) else " "
            if not char_before.isalnum():
                return True
    return False


def split_into_sentences(narration_text: str) -> list[str]:
    text = re.sub(r"\s+", " ", narration_text.strip())

    sentences: list[str] = []
    pos = 0
    for match in _SENTENCE_END_PATTERN.finditer(text):
        boundary = match.start() + 1
        candidate_before = text[pos:boundary]
        if _ends_with_known_abbreviation(candidate_before):
            continue
        sentences.append(text[pos:boundary].strip())
        pos = match.end()

    tail = text[pos:].strip()
    if tail:
        sentences.append(tail)

    return [s for s in sentences if s.strip()]


def run_f1n(podcast_id: str) -> None:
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
    min_points = int(narration_cfg.get("min_scenes", 6))
    max_points = int(narration_cfg.get("max_scenes", 10))
    if min_points > max_points:
        min_points, max_points = max_points, min_points
    approx_words_per_scene = int(narration_cfg.get("max_words_per_scene", 30))

    if not paths.source_json.exists():
        hard_stop(
            phase="F1n",
            field="raw/source.json",
            value=str(paths.source_json),
            reason="plik nie istnieje — czy F0 zakończyło się poprawnie?",
        )

    with paths.source_json.open("r", encoding="utf-8") as f:
        source_data = json.load(f)

    source_text = source_data["source_text"]

    culture_id = read_podcast_culture(paths)
    system_prompt = historical_truth_system_prompt(culture_id)
    print(f"[F1n] Kultura odcinka: {culture_id}", flush=True)

    print(
        f"[F1n] Krok 1/2: ekstrakcja {min_points}-{max_points} punktów "
        f"({len(source_text.split())} słów źródła)...", flush=True,
    )
    key_points = extract_key_points(
        source_text, min_points, max_points, system=system_prompt,
    )

    print("[F1n] Krok 2/2: narracja z punktów (esej jako kontekst)...", flush=True)
    sentences = run_f1n_generate_narration(
        source_text, key_points, approx_words_per_scene, system=system_prompt,
    )
    print("[F1n] OK — narracja wygenerowana.", flush=True)

    print("[F1n] Korekta językowa (gemma)...", flush=True)
    sentences = correct_narration_with_gemma(sentences)
    print("[F1n] OK — korekta zakończona.", flush=True)

    if not sentences:
        hard_stop(
            phase="F1n",
            field="narration_sentences",
            value=sentences,
            reason="po generacji/korekcie brak zdań narracji",
        )

    scenes = [
        {
            "scene_index": i + 1,
            "text": sentence,
            "key_point": key_points[i] if i < len(key_points) else None,
            "visual_description": None,
            "image_path": None,
            "motion_effect": None,
            "duration_s": None,
        }
        for i, sentence in enumerate(sentences)
    ]
    print(f"[F1n] OK — {len(scenes)} scen.", flush=True)

    narration_full_text = " ".join(sentences)
    paths.scenario_dir.mkdir(parents=True, exist_ok=True)
    with paths.scenes_json.open("w", encoding="utf-8") as f:
        json.dump(
            {
                "narration_full_text": narration_full_text,
                "key_points": key_points,
                "scenes": scenes,
            },
            f, ensure_ascii=False, indent=2,
        )

    print(f"\nF1n — gotowe. Zapisano: {paths.scenes_json}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="F1n — Narracja (tryb Rolki)")
    parser.add_argument("podcast_id")
    args = parser.parse_args()

    try:
        run_f1n(args.podcast_id)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()