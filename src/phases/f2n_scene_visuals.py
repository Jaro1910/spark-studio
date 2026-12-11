from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common.project_paths import existing_podcast_paths
from src.common import llm_client
from src.common.config import load_config
from src.common.cultures import (
    get_culture,
    historical_truth_system_prompt,
    period_setting_anchor,
    read_podcast_culture,
)
from src.phases.f1n_narration import HISTORICAL_TRUTH_SYSTEM_PROMPT

DEBUG_DUMP_DIR = Path("debug_dumps") / "f2n_scene_visuals"


def _dump_raw_response(identifier: str | int, raw_response: str) -> None:
    try:
        DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        (DEBUG_DUMP_DIR / f"scene{identifier}_{timestamp}.json").write_text(
            raw_response, encoding="utf-8"
        )
    except OSError:
        pass


TALKING_HEAD_BAN = (
    "ZAKAZ opisywania portretu czy zbliżenia na twarz osoby mówiącej — "
    "to NIE jest gadająca głowa do kamery. Opisz SCENĘ: miejsce, czynność, "
    "otoczenie, światło, to co się DZIEJE w danym momencie narracji. Jeśli "
    "w zdaniu jest wymieniona osoba, opisz ją jako CZĘŚĆ sceny (np. \"kobieta "
    "zbierająca zioła na polanie o zachodzie słońca\"), nie jako portret "
    'z bliska. Unikaj słów: "portret", "zbliżenie na twarz/usta", "headshot".'
)

METAPHOR_VS_LITERAL_RULE = (
    "- ROZPOZNAJ METAFORY i przenośnie w tekście — esej historyczny bywa "
    "pisany językiem poetyckim, gdzie zwroty typu \"ból fantomowy "
    "odciętej kończyny\", \"trucizna szepcząca do duszy\", \"apokalipsa "
    "spadła na ziemię\" NIE opisują fizycznego wydarzenia (nie ma tam "
    "naprawdę odciętej ręki, trucizny czy ognia z nieba) — to są obrazowe "
    "porównania opisujące coś INNEGO (utratę, strach, gwałtowność zmiany). "
    "NIE ilustruj metafory dosłownie. Zamiast tego, znajdź obraz "
    "symboliczny lub atmosferyczny, który oddaje UCZUCIE czy SENS metafory "
    '— np. dla "ból fantomowy odciętej kończyny" (metafora kulturowej '
    "straty) dobrym obrazem jest opuszczona, zniszczona ziemia, zarośnięta "
    "ścieżka, zimowy pejzaż bez ludzi — NIE fizyczna rana czy okaleczone "
    "ciało.\n"
    "- Jeśli nie jesteś pewien, czy fragment jest metaforą czy opisem "
    "realnego wydarzenia, wybierz bezpieczniejszą, bardziej ogólną/"
    "atmosferyczną interpretację, nie najbardziej dosłowną."
)

GRAPHIC_CONTENT_LIMIT = (
    "- Jeśli zdanie opisuje przemoc historyczną (egzekucja, kara, "
    "prześladowanie) jako faktyczne wydarzenie z eseju, możesz to "
    "zilustrować — to legitymalna część narracji historycznej, podobnie "
    "jak obrazy historyczne (np. Matejki) przedstawiają sceny wojny czy "
    "kary. ALE: NIE opisuj rozerwanych, oddzielonych czy rozszarpanych "
    "części ciała (odcięte kończyny, otwarte rany, wnętrzności) — "
    "zatrzymaj kadr PRZED momentem fizycznego okaleczenia albo PO nim, "
    "pokazując konsekwencję/atmosferę (np. opuszczone miejsce, ciemna "
    "sylwetka, narzędzie egzekucji) zamiast samego aktu czy jego skutku "
    "w detalu anatomicznym."
)


NO_INVENTED_SYMBOLISM_RULE = (
    "- ZAKAZ dodawania WŁASNYCH przedmiotów, symboli czy elementów "
    "wizualnych, których nie ma we fragmencie ani w pełnym zdaniu "
    "kontekstowym. Każdy przedmiot materialny w Twoim opisie MUSI wynikać "
    "z treści tekstu (wymieniony wprost, albo jednoznacznie konieczny dla "
    "czynności opisanej w zdaniu — np. \"rozpalał ognisko\" implikuje "
    'drewno i płomienie). NIE dodawaj przedmiotów \"bo pasują nastrojowo\" '
    '(np. lustra, świec, ozdobnych przedmiotów, zwierząt-symboli) — model '
    "generujący obraz narysuje je jako FIZYCZNĄ, dosłowną część sceny, "
    "co wygląda niespójnie, jeśli nic w narracji ich nie wprowadza.\n"
    "- Jeśli zdanie jest abstrakcyjne i nie opisuje żadnej konkretnej "
    "czynności czy miejsca, opisz NEUTRALNĄ scenę atmosferyczną zgodną z "
    "ogólnym tonem (krajobraz, światło, pogoda) — NIE wymyślaj "
    "konkretnych przedmiotów/symboli, żeby \"wypełnić\" opis."
)


LEXICAL_FIDELITY_RULE = (
    "- DOKŁADNOŚĆ LEKSYKALNA: każdy rzeczownik, który wpisujesz do opisu "
    "(zwierzę, przedmiot, roślina, zjawisko) MUSI być dosłownie tym samym "
    "słowem/znaczeniem, które jest w tekście fragmentu lub pełnego zdania "
    "kontekstowego — NIE słowem podobnym fonetycznie lub wizualnie. "
    'PRZYKŁAD BŁĘDU DO UNIKNIĘCIA: tekst mówi "słońce" (ciało niebieskie, '
    'gwiazda) — NIE wolno tego zapisać jako "słoń" (zwierzę) tylko dlatego, '
    "że te słowa są do siebie podobne. Zanim wpiszesz nazwę zwierzęcia lub "
    "przedmiotu do opisu, sprawdź w myślach: czy TO KONKRETNE słowo "
    "naprawdę występuje w podanym tekście, czy to tylko słowo podobne, "
    "które przypadkiem przyszło na myśl?\n"
    "- Zwróć szczególną uwagę na NAZWY ZWIERZĄT — jeśli wpisujesz zwierzę "
    "do opisu, MUSI być wymienione w tekście wprost (np. \"wilk\", \"koń\", "
    '"jeleń"). Zwierzę nieobecne w tekście, które \"wydaje się pasować\" '
    "do sceny, jest błędem — to jest szczególny przypadek "
    "NO_INVENTED_SYMBOLISM (powyżej), ale zwierzęta są w praktyce "
    "najczęstszym i najbardziej widocznym wizualnie błędem tego typu, "
    "więc wymagają dodatkowej, świadomej kontroli.\n"
    "- SPÓJNOŚĆ FIZYCZNA CZĘŚCI/CECH: jeśli opisujesz CZĘŚĆ albo CECHĘ "
    "jakiegoś obiektu (kształt, element budowy, fragment), ta część MUSI "
    "być fizycznie możliwa dla TEGO konkretnego obiektu — nie podstawiaj "
    "słowa pasującego do innej, niespokrewnionej kategorii rzeczy, nawet "
    'jeśli brzmi naturalnie. PRZYKŁAD BŁĘDU: gwiazdozbiór (np. "Wielki '
    'Wóz") opisany jako mający "korę" jest BŁĘDNE — kora jest cechą '
    "drzew, nie gwiazdozbiorów (które nie mają żadnej fizycznej "
    'powierzchni). Gwiazdozbiór w kształcie wozu ma "dyszel"/"rączkę", '
    "nie korę. Przed wpisaniem części/cechy obiektu, sprawdź czy ta "
    "część w ogóle ISTNIEJE dla kategorii tego obiektu (drzewo ma korę i "
    "konary, gwiazdozbiór ma kształt/układ gwiazd, rzeka ma brzegi i "
    "nurt — nie miksuj cech między kategoriami)."
)


def _biome_fidelity_rule(culture: dict[str, str]) -> str:
    return (
        "- WIERNOŚĆ BIOMU: sceneria narracji to ZAWSZE "
        f"{culture['biome_allowed_pl']}. KAŻDY opis tła ma być spójny z "
        "tym biomem, niezależnie od pory dnia czy pogody opisanej w "
        "zdaniu.\n"
        "- \"Południe\" / \"południowy\" w odniesieniu do SŁOŃCA oznacza "
        "PORĘ DNIA (słońce w zenicie, w najwyższym punkcie), a NIE strefę "
        "geograficzną ani ciepły/suchy klimat. Wysokie słońce w zenicie "
        "opisz jako jasne światło dnia nad krajobrazem opisanym powyżej — "
        "NIE jako upalny, południowy, suchy krajobraz. Nie tłumacz pory "
        "dnia na geografię.\n"
        "- ZAKAZ opisywania krajobrazów typu: "
        f"{culture['biome_forbidden_pl']}. "
        "Te biomy nie pasują do opisywanej kultury i model obrazowy "
        "wypełnia je obcą fauną i florą (np. słoń, lew), co jest poważnym "
        "błędem wizualnym. Jeśli zdanie sugeruje suszę, upał czy otwartą "
        "przestrzeń, oddaj to środkami WŁAŚCIWEGO biomu (opisanego "
        "powyżej), nie obcymi."
    )


def _anachronism_guard_rule(culture: dict[str, str]) -> str:
  anchor = f"{culture['period_anchor_en']} {culture['setting_anchor_en']}"
  return (
    "- TWARDY ZAKAZ używania słowa z KATEGORII OGÓLNEJ (broń, narzędzie, "
    "naczynie, budowla, pojazd, ubranie, ozdoba) BEZ jednoczesnego, "
    "obowiązkowego opisu KONKRETNEGO WYKONANIA w tym samym fragmencie "
    "zdania. To nie jest rekomendacja stylistyczna — to TWARDY WYMÓG: "
    "model generujący obraz wypełnia każdą kategorię ogólną swoim "
    "najbardziej rozpowszechnionym, współczesnym przykładem, jeśli nie "
    "dostanie konkretnego opisu wykonania — więc samo słowo kategorii bez "
    "opisu ZAWSZE prowadzi do anachronizmu (rzeczy z innej, późniejszej epoki).\n"
    "  ZAKAZANE (kategoria bez wykonania): \"broń\", \"łuk\", \"miecz\", "
    '"dom", "naczynie", "ozdoba", "pojazd", "ubranie".\n'
    "  WYMAGANE (kategoria + materiał + konstrukcja + forma, wszystko w "
    "jednym fragmencie): \"drewniany długi łuk z napiętą cięciwą ze "
    'ścięgna zwierzęcego"; "krótki żelazny miecz jednosieczny z prostą '
    'gardą i drewnianą rękojeścią"; "niska chata z bali drewnianych '
    'krytych strzechą"; "gliniane naczynie lepione ręcznie, bez polewy, '
    'z prostym ornamentem rytym na powierzchni".\n'
    "- ZAKAZ JAKIEJKOLWIEK NEGACJI w opisie, nawet pojedynczego słowa — "
    "NIE pisz \"nie X\"/\"bez X\" wymieniając z nazwy jakikolwiek "
    "współczesny/anachroniczny przedmiot, którego chcesz UNIKNĄĆ. Model "
    "przetwarza słowa po skojarzeniach z danych treningowych, NIE po "
    "logice zdania — sama OBECNOŚĆ nazwy niechcianego przedmiotu w "
    "tekście (nawet zanegowana) wzmacnia jego cechy wizualne w "
    "generowanym obrazie i może je ZLEPIĆ z opisywanym przedmiotem "
    "(dostajesz hybrydę dwóch rzeczy naraz, nie czystą wersję historyczną). "
    "JEDYNA poprawna obrona to CZYSTO POZYTYWNY, wyczerpująco konkretny "
    "opis pożądanego przedmiotu — w opisie ma się znaleźć WYŁĄCZNIE to, "
    "co ma być widoczne na obrazie, bez żadnej wzmianki o tym, czego nie ma być.\n"
    "- Ta reguła dotyczy WSZYSTKICH przedmiotów w opisie, nie tylko broni — "
    "każdy rzeczownik nazywający KATEGORIĘ przedmiotu materialnego musi "
    "mieć opis wykonania, zanim trafi do tekstu.\n"
    "- Na końcu opisu dodaj JEDNĄ krótką frazę zakotwiczającą scenę w "
    "epoce I BIOMIE, opisaną POZYTYWNIE (bez słów wykluczających) — "
    "DOKŁADNIE tę (przepisz 1:1):\n"
    f'"{anchor}"\n'
    "— same pozytywne cechy technologii epoki ORAZ właściwego biomu, bez "
    "wymieniania niczego, czego ma NIE być. Człon \"Setting: ...\" "
    "dociąża właściwy krajobraz, żeby model obrazowy nie wypełniał sceny "
    "obcą fauną/florą."
  )


PHOTOGRAPHABLE_ONLY_RULE = (
    "- TEST KAMERY (zasada nadrzędna dla całego opisu): opis może zawierać "
    "WYŁĄCZNIE to, co prawdziwa kamera fizycznie uchwyciłaby w jednej "
    "chwili — materię (teren, rośliny, wodę, niebo, obiekty, ludzi, "
    "zwierzęta, pogodę) i światło (źródła, kierunek, cienie, kolor). "
    "Model obrazowy umie namalować TYLKO materię i światło. NIE umie "
    "namalować idei, metody, sposobu użycia, celu, kierunku, wskazania "
    "ani zależności między obiektami — każde takie słowo namaluje jako "
    "FIZYCZNY przedmiot (dosłowną kreskę, promień, strzałkę w scenie).\n"
    "- Dlatego ZAKAZ konstrukcji relacyjnych i instruktażowych w opisie, "
    "niezależnie od tematu: \"pointing toward/at\", \"connecting\", "
    "\"forming a line/axis/path\", \"aligned with\", \"leading to\", "
    "\"guiding\", \"indicating\", \"marking the direction\", \"extended "
    "toward\", \"in relation to\" — oraz wszelkich wyimaginowanych linii, "
    "osi, łuków, promieni i kierunków, których nie widać fizycznie.\n"
    "- Jeśli fragment narracji opisuje METODĘ (jak coś jest używane, do "
    "czego służy, co z czego wynika, co na co wskazuje) — POMIŃ metodę "
    "całkowicie. Opisz wyłącznie fizyczne obiekty, o których mowa, tak "
    "jak naturalnie wyglądają w scenie, każdy z osobna, bez łączenia ich "
    "ze sobą jakąkolwiek relacją. Widz ma zobaczyć naturalną scenę; "
    "wyjaśnienie metody niesie NARRACJA (audio), nie obraz.\n"
    "- Opis pisz WYŁĄCZNIE POZYTYWNIE: wymieniaj to, co JEST w kadrze. "
    "ZERO negacji (\"no ...\", \"without ...\", \"nothing ...\") — model "
    "obrazowy nie rozumie negacji i namaluje wymieniony obiekt, mimo że "
    "napisałeś \"bez niego\".\n"
    "- SPRAWDZENIE KOŃCOWE: przeczytaj swój opis zdanie po zdaniu i usuń "
    "każde sformułowanie, którego nie dałoby się sfotografować."
)


def _build_f2n_prompt(
    fragment_text: str,
    full_scene_text: str,
    culture: dict[str, str],
) -> str:
    return (
        "Poniżej jest FRAGMENT zdania z narracji historycznej (część "
        "dłuższego zdania, ~5 sekund mówienia). Opisz CO WIDAĆ w tym "
        "fragmencie — scenę, miejsce, czynność, kompozycję, oświetlenie. "
        "NIE cytuj tekstu fragmentu, NIE opisuj słów, opisz OBRAZ, który "
        "dobrze ilustruje TEN fragment.\n\n"
        "Opis ma być OBSZERNYM, DOSŁOWNYM inwentarzem fizycznej sceny: "
        "co konkretnie znajduje się w kadrze i gdzie (pierwszy plan, "
        "drugi plan, tło), z czego jest zrobione / jak wygląda jego "
        "powierzchnia, jaka jest pora dnia i roku, skąd pada światło i "
        "jakie rzuca cienie. Jak opis fotografii dla kogoś, kto jej nie "
        "widzi — nie jak wyjaśnienie, o czym scena \"jest\".\n\n"
        "*** OPIS NAPISZ PO ANGIELSKU ***\n"
        "Pole \"visual_description\" MUSI być w języku ANGIELSKIM. Trafia "
        "wprost do modelu generującego obrazy (Qwen Image), trenowanego "
        "głównie na angielskich opisach, więc angielski daje znacznie lepsze "
        "obrazy. Angielski ELIMINUJE też polskie pułapki znaczeniowe, które "
        "mylą model obrazowy — np. \"słońce\" myli się ze \"słoń\" "
        "(elephant), a \"południe\" znaczy zarazem porę dnia i stronę świata. "
        "Te instrukcje czytaj po polsku, ale SAM OPIS pisz WYŁĄCZNIE po "
        "angielsku.\n\n"
        f"{PHOTOGRAPHABLE_ONLY_RULE}\n\n"
        f"{TALKING_HEAD_BAN}\n\n"
        f"{METAPHOR_VS_LITERAL_RULE}\n\n"
        f"{NO_INVENTED_SYMBOLISM_RULE}\n\n"
        f"{LEXICAL_FIDELITY_RULE}\n\n"
        f"{GRAPHIC_CONTENT_LIMIT}\n\n"
        f"{_biome_fidelity_rule(culture)}\n\n"
        f"{_anachronism_guard_rule(culture)}\n\n"
        "Pełne zdanie, z którego pochodzi ten fragment (kontekst, NIE "
        "opisuj całego zdania, tylko fragment poniżej — kontekst służy "
        "tylko do zrozumienia sytuacji):\n"
        f"  {full_scene_text}\n\n"
        "Format opisu: zwykły ANGIELSKI opis tekstowy gotowy do wstrzyknięcia "
        "do promptu generatora obrazów — ciąg konkretnych fraz rzeczownikowych "
        "z przymiotnikami (obiekt + materiał/wygląd + położenie w kadrze) "
        "plus frazy o świetle i porze, oddzielone przecinkami. NIE surowy "
        "opis fabularny, NIE wyjaśnienie tematu sceny.\n\n"
        "Zwróć WYŁĄCZNIE poprawny JSON w formacie (wartość PO ANGIELSKU):\n"
        '{"visual_description": "... (in English)"}\n\n'
        "Bez żadnego dodatkowego tekstu przed lub po JSON-ie.\n\n"
        "--- FRAGMENT DO ZILUSTROWANIA ---\n"
        f"{fragment_text}"
    )


def generate_visual_description(
    fragment_text: str,
    full_scene_text: str,
    scene_index: int = -1,
    subscene_index: int = -1,
    culture: dict[str, str] | None = None,
    system: str | None = None,
) -> str:
    prompt = _build_f2n_prompt(fragment_text, full_scene_text, culture or get_culture(None))
    raw_response = llm_client.generate(
        prompt=prompt,
        system=system or HISTORICAL_TRUTH_SYSTEM_PROMPT,
        json_mode=True,
        stage="f2n_visual_desc",
    )
    _dump_raw_response(f"{scene_index}_{subscene_index}", raw_response)

    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        print(
            f"  [F2n] UWAGA: scena {scene_index}/{subscene_index} — odpowiedź "
            f"LLM nie jest poprawnym JSON-em ({exc}), fallback na tekst fragmentu"
        )
        return fragment_text

    visual_description = parsed.get("visual_description")
    if not visual_description or not visual_description.strip():
        print(
            f"  [F2n] UWAGA: scena {scene_index}/{subscene_index} — puste "
            "visual_description, fallback na tekst fragmentu"
        )
        return fragment_text

    return visual_description.strip()


def run_f2n(podcast_id: str) -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    else:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, AttributeError):
            pass

    paths = existing_podcast_paths(podcast_id)

    if not paths.scenes_json.exists():
        hard_stop(
            phase="F2n",
            field="scenario/scenes.json",
            value=str(paths.scenes_json),
            reason="plik nie istnieje — czy F1n zakończyło się poprawnie?",
        )

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)

    scenes = data["scenes"]
    if not scenes:
        hard_stop(
            phase="F2n",
            field="scenes_json.scenes",
            value="[]",
            reason="brak scen w scenes.json",
        )

    culture_id = read_podcast_culture(paths)
    culture = get_culture(culture_id)
    system_prompt = historical_truth_system_prompt(culture_id)
    print(f"[F2n] Kultura odcinka: {culture_id}", flush=True)

    total_subscenes = 0
    for scene in scenes:
        idx = scene["scene_index"]
        subscenes = scene.get("subscenes")
        if not subscenes:
            hard_stop(
                phase="F2n",
                field=f"scenes[{idx}].subscenes",
                value=subscenes,
                reason="brak pod-fragmentów — czy F4-split (f4n_split.py) "
                       "zakończyło się dla tej sceny? F2n MUSI być wywołane PO F4-split.",
            )

        for subscene in subscenes:
            sub_idx = subscene["subscene_index"]
            print(f"[F2n] scena {idx}/{len(scenes)}, pod-fragment {sub_idx + 1}/{len(subscenes)}...", flush=True)
            visual_description = generate_visual_description(
                subscene["text_fragment"], scene["text"],
                scene_index=idx, subscene_index=sub_idx,
                culture=culture, system=system_prompt,
            )
            subscene["visual_description"] = visual_description
            total_subscenes += 1

    with paths.scenes_json.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"\nF2n — gotowe ({total_subscenes} pod-fragmentów). "
          f"Zaktualizowano: {paths.scenes_json}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="F2n — Opisy wizualne per scena (tryb Rolki)")
    parser.add_argument("podcast_id")
    args = parser.parse_args()

    try:
        run_f2n(args.podcast_id)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()