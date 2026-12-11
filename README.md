# Spark Studio

Filmy, rolki i reklamy z tekstu — lokalnie albo przez API.

Program do robienia filmów z tekstu: z artykułu, scenariusza albo powieści powstaje gotowe wideo z głosem,
obrazem, ruchem, muzyką i napisami. Działa w przeglądarce (serwer FastAPI + panel), a każdy etap można
obejrzeć, poprawić i uruchomić ponownie.

Modele mogą pracować **lokalnie** (własne karty graficzne) albo **przez API** zewnętrznego dostawcy —
wybierasz to osobno dla tekstu, głosu, obrazów, wideo oraz efektów i muzyki.

## Tryby

| Tryb | Co robi |
|---|---|
| Dialog | rozmowa dwóch prowadzących na podstawie tekstu źródłowego |
| Rolki (narracja) | krótki film z jednym narratorem |
| Rolki FB | pionowe rolki z artykułu: kilka wersji do wyboru, napisy, wezwanie do działania |
| Rolki Wan Audio | rolki z mówiącą postacią (ruch ust z nagrania) |
| API Video | rolki generowane modelami wideo dostawców zewnętrznych |
| Reklamy | spot reklamowy: koncepcje, scenariusz, obsada, klatki, wideo, montaż |
| Film | dłuższy film ze scenariusza lub powieści: sceny, ujęcia, postacie, głosy, wideo, dźwięk |

## Wymagania

- Linux albo Windows, Python 3.11 (instalator pobiera go sam przez [uv](https://docs.astral.sh/uv/)).
- `pandoc` — tylko do wczytywania plików `.docx`.
- `zenity` (Linux) — systemowe okno wyboru pliku i katalogu w trybie Film.
- Praca lokalna: karta NVIDIA i modele pobrane osobno (ścieżki w `config/pipeline_config.yaml`).
- Praca przez API: klucze dostawców, żadnej karty graficznej.

Instalator pobiera kilka gigabajtów bibliotek (m.in. PyTorch), także wtedy, gdy chcesz pracować tylko przez API.

## Instalacja i start

```bash
./install.sh          # Windows: install.bat
./spark-start.sh      # Windows: spark-start.bat
```

Panel otwiera się pod adresem `http://127.0.0.1:8000/`. Wyniki trafiają do katalogu `output/`
(zmienisz to w `config/pipeline_config.yaml`, klucz `paths.output_root`).

## Praca przez API

Kliknij **Modele** w górnym pasku i dla każdego rodzaju wybierz „lokalnie” albo „przez API”.

- **Tekst** — dowolna usługa zgodna z API OpenAI: adres, klucz i nazwy modeli (tekstowy, czytający obrazy,
  embeddingi).
- **Głos, obrazy, wideo, efekty i muzyka** — [fal.ai](https://fal.ai), jeden wspólny klucz; nazwy modeli
  można podmienić w tym samym oknie.

Klucze są zapisywane w `output/_backends.json` na Twoim komputerze i nie trafiają do repozytorium.
Zamiast wpisywać je w oknie możesz ustawić zmienne środowiskowe `PODCAST_TEXT_API_KEY` i `FAL_KEY`.

Przed startem wideo przez API program pokazuje, ile płatnych zadań wyśle, i czeka na potwierdzenie.
Podaje liczbę zadań, nie kwotę — cenniki sprawdź u dostawcy.

Ograniczenia trybu API:

- Tryb nie był jeszcze sprawdzony z prawdziwym dostawcą, tylko na serwerach testowych — traktuj go jako
  eksperymentalny i zacznij od jednego krótkiego ujęcia.
- Powiększanie obrazu i naprawa twarzy (Real-ESRGAN, SeedVR2, GFPGAN) działają tylko lokalnie; bez karty
  graficznej wyłącz je w ustawieniach montażu.
- Domyślne modele wideo WAN 2.2 na fal.ai mają zostać wycofane 4 stycznia 2027 — po tej dacie wpisz
  w oknie „Modele” inne.
- Obrazy przez API robi FLUX.2 klein, lokalnie Qwen-Image, więc wyglądają inaczej.

## Praca lokalna

Ścieżki do modeli i zewnętrznych programów w `config/pipeline_config.yaml` to przykłady
(`/sciezka/do/...`) — wpisz własne. Program korzysta m.in. z Ollamy, WAN 2.2, ComfyUI (wideo z mową),
VoxCPM2 (głos), Qwen-Image, Stable Audio i ACE-Step; każdy tryb potrzebuje tylko części z nich.

## Czego nie ma w repozytorium

- **Próbki głosu** — wrzuć własne pliki `.wav` do `src/voices/`.
- **Pula klatek dla Rolek** — wrzuć własne obrazy do podkatalogów `keyframes/<kultura>/`
  (np. `keyframes/slavic/`); program losuje z nich klatki scen.
- **Czcionki** — w `src/fonts/` są tylko czcionki na wolnej licencji; własne dorzucisz do tego folderu.

## Dopasowanie Rolek do własnej strony

Rolki FB i Rolki Wan Audio kończą się wezwaniem do odwiedzenia strony. Nazwa strony jest wpisana w kod
jako `Example` / `example.co.uk` — zmień ją w `src/reels/r1_analysis.py` i `src/rolki_wan_audio/w1_analysis.py`
(stała `SITE_SPOKEN_NAME` i tekst polecenia dla modelu) oraz w domyślnym adresie w panelach R1 i W1.

## Licencja

MIT — patrz [LICENSE](LICENSE). Czcionki mają własne licencje (SIL Open Font License).
