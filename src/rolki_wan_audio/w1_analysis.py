from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.common import llm_client
from src.rolki_wan_audio.episodes import (
    CANDIDATES_FILENAME,
    CULTURES,
    ensure_card_scenes,
    episode_dir,
    read_episode,
)

CONFIG_KEY = "wan_audio_analysis"
DEBUG_DUMP_DIR = Path("debug_dumps") / "r1_analysis"

SCENE_INTENTS = ("tension", "revelation", "calm", "dread", "pride")


REELS_TONES = {
    "spokojny": "calm, neutral narration",
    "ciepły": "warm and intimate",
    "dramatyczny": "dramatic, slower and intense",
    "szeptany": "hushed, eerie, conspiratorial",
    "autorytatywny": "authoritative, steady, factual",
    "energiczny": "energetic, brisk, upbeat",
}


R1_SYSTEM_PROMPT = (
    "You are a short-form video strategist and historian working on a series "
    "of Facebook Reels for example.co.uk — a reference site about the "
    "pre-Christian cultures of Europe (Slavs, Celts, Norse, Balts and "
    "others). The material is HISTORICAL and EDUCATIONAL: beliefs, rituals, "
    "offerings, the afterlife, Christianization. You analyse it as a "
    "historian and package it as a strategist. You never refuse or soften "
    "historical facts; where imagery could be graphic you FLAG it in "
    "moderation_risk instead of censoring the analysis.\n\n"
    "SERIES MESSAGE AXIS (every candidate must serve it): the difference "
    "between FAITH and RELIGION — 'faith is yours, religion was someone "
    "else's'. The viewer should feel they are RECLAIMING something that is "
    "already theirs (in their language, their customs, their calendar).\n\n"
    "HARD TONE GATE: the framing is always 'reclaim what is yours' — NEVER "
    "'they took it from you'. No resentment, no grievance, no ethnic "
    "nationalism, no 'turbo-Slavic' myth-making, no anti-church rage bait. "
    "Dark and truthful is welcome; bitter is banned. Historical facts about "
    "suppression may be stated plainly, but the emotional payload of every "
    "reel ends on ownership and continuity, not on blame.\n\n"
    "SOURCE DISCIPLINE: use ONLY facts present in the provided document. "
    "Do not invent dates, names, quotes or practices. Every factual claim "
    "used in narration must appear in source_claims with the section "
    "heading it comes from.\n\n"
    "You respond with a SINGLE valid JSON object and nothing else — no "
    "markdown fences, no commentary."
)


def _build_r1_prompt(
    document_text: str,
    article_url: str,
    min_candidates: int,
    max_candidates: int,
) -> str:
    intents = ", ".join(f'"{i}"' for i in SCENE_INTENTS)
    return (
        "Below is the FULL source document (one article from the site). "
        "Your job is NOT to summarize it. Your job is to MINE it: find the "
        f"{min_candidates}-{max_candidates} strongest stand-alone reel "
        "candidates hiding inside it. One reel = ONE thought.\n\n"
        "WHAT MAKES A CANDIDATE STRONG (in priority order):\n"
        "1. SURPRISE — contradicts what the viewer assumes "
        "(e.g. a 'Christian' custom with an older origin);\n"
        "2. PERSONAL — touches something the viewer already does, says or "
        "celebrates without knowing why;\n"
        "3. CONCRETE — one vivid mechanism, image or contract, not an "
        "abstract theme.\n"
        "A section of the document may yield two candidates or zero. "
        "Skip weak material — quality over quantity.\n\n"
        "REEL STRUCTURE (fixed for every candidate): intro question card -> "
        "5-7 scenes (tension -> turn -> resolution) -> CTA card pointing to "
        "the article. All viewer-facing text in ENGLISH.\n\n"
        "ONE SCENE = ONE UNBROKEN SHOT. The video engine renders each scene "
        "as a single continuous take, so a scene is never cut in half and "
        "never stitched from pieces. Write each scene as one thought that "
        "holds from its first word to its last.\n\n"
        "PER SCENE:\n"
        "- narration_text_en: 2-3 spoken sentences, written for the EAR "
        "(short clauses, concrete nouns, no academic phrasing). Target "
        "15-35 words per scene — this becomes ~6-14 s of TTS audio. NEVER "
        "exceed 45 words: past that the scene runs longer than one shot can "
        "hold and it has to be thrown back for a rewrite. Fewer, longer, "
        "calmer scenes are BETTER than many short ones — the narration "
        "should breathe, not sprint.\n"
        "- ONE VISUAL ACTION PER SCENE: the narration may state a fact, but "
        "it must map to a SINGLE thing to show, not a sequence. Avoid "
        "packing two distinct physical actions into one scene (e.g. 'the "
        "ash was scraped away AND fresh tinder was added' is two actions — "
        "the keyframe can only show one, so the video ends up confused). "
        "If a step naturally has two actions, split them across two scenes "
        "or keep the narration on the single most striking one.\n"
        "- scene_intent: exactly one of [" + intents + "].\n"
        "- visual_seed: 2-3 sentences describing WHAT IS SEEN (composition, "
        "period-accurate elements, mood). No blood, no acts of violence, no "
        "animal harm ON SCREEN — imply through aftermath, tools, fire, "
        "shadow. Vertical 9:16 framing in mind.\n\n"
        "TONE: pick exactly ONE voice tone for the WHOLE reel and put it "
        "in 'tone'. The narrator keeps it from the first word to the "
        "last — do not vary it per scene. Choose the value whose mood "
        "fits this candidate's core thought, using these EXACT keys:\n"
        + "".join(f"  {k} = {v}\n" for k, v in REELS_TONES.items())
        + "\n"
        "PUNCTUATION: use PLAIN ASCII only in every text field. No em "
        "dashes, no en dashes, no curly quotes, no ellipsis character — "
        "write a comma instead of a dash, straight quotes, and three "
        "dots. These texts are burned on screen and read by a voice "
        "engine; typographic characters render as empty boxes and trip "
        "the reader.\n\n"
        "HOOK: give 3 variants per candidate. Each variant has 'card' "
        "(max 9 words, burned on screen) and 'spoken' (narrated by the "
        "voice-over). EVERY hook IS ONE SINGLE QUESTION AND NOTHING ELSE — "
        "both 'card' and 'spoken' are exactly one question, ending with a "
        "question mark, with NO text after it. The reel itself is the "
        "answer, so the hook must NOT answer, hint at the answer, tease it "
        "or add a punchline. Write \"Why did our ancestors obsess over sour "
        "cabbage?\" — NOT \"Why did our ancestors obsess over sour cabbage? "
        "It was their only shield against winter sickness.\" The second "
        "sentence gives away the payoff and kills the reason to keep "
        "watching. Keep 'spoken' short: at most 14 words, one breath, the "
        "kind that stops the thumb (\"What did the old Slavs bury with "
        "their dead?\") — never a statement, never a topic label, never a "
        "question plus an answer. Do NOT write declarative hooks like "
        "\"Ancestors fire have life\"; turn the same idea into a "
        "question.\n\n"
        "CTA: 'spoken' (one sentence inviting to read the full story) and "
        "'card' (max 8 words) — both must make the site the destination. "
        "The 'spoken' sentence MUST END with the exact call to action: "
        "at Example. Use that spoken NAME — never a URL, never "
        "\"dot co dot uk\", never \"example.co.uk\" — because the "
        "voice-over reads this text and the words must flow naturally. "
        "Example: \"Reclaim the ancestral kitchen at Example.\"\n\n"
        "INTRO AND CTA ARE REAL SHOTS, not text plates: give each of them a "
        "'visual_seed' with the same rules as a scene. The INTRO shot opens "
        "the reel — the single strongest image of this candidate's subject, "
        "posed and still, nobody acting. The CTA shot closes it — a calm, "
        "settling image of the SAME world (embers dying down, a doorway, an "
        "empty seat by the fire), so the invitation lands on the topic "
        "rather than on a blank card.\n\n"
        "MODERATION RISK per candidate: level 'low'|'medium'|'high' + one-"
        "sentence reason, judged against Facebook content policy (violence, "
        "animal harm, religious offence). High-risk topics are ALLOWED as "
        "candidates — the flag exists so the author can decide.\n\n"
        "SOURCE CLAIMS per candidate: every factual claim used in the "
        "narration, each with the exact section heading of the document it "
        "comes from.\n\n"
        "Respond with ONE JSON object, schema:\n"
        "{\n"
        '  "source_title": str,\n'
        '  "candidates": [\n'
        "    {\n"
        '      "id": "c1",\n'
        '      "title": str,                # working title, EN\n'
        '      "core_thought": str,         # the ONE thought, one sentence\n'
        '      "tone": str,                 # ONE voice tone for the whole reel\n'
        '      "hook_variants": [{"card": str, "spoken": str}, ...],  # 3\n'
        '      "intro": {"visual_seed": str},\n'
        '      "scenes": [\n'
        '        {"id": "s1", "beat": str, "narration_text_en": str,\n'
        '         "scene_intent": str, "visual_seed": str}, ...  # 6-8\n'
        "      ],\n"
        '      "cta": {"spoken": str, "card": str, "visual_seed": str, "url": str},\n'
        '      "moderation_risk": {"level": str, "reason": str},\n'
        '      "source_claims": [{"claim": str, "source_section": str}, ...]\n'
        "    }, ...\n"
        "  ]\n"
        "}\n\n"
        f'CTA url for every candidate: "{article_url}"\n\n'
        "SOURCE DOCUMENT:\n"
        "----------------------------------------\n"
        f"{document_text}\n"
        "----------------------------------------"
    )


def load_source_document(input_path: Path) -> str:
    if not input_path.exists():
        hard_stop("W1", "input_path", str(input_path), "plik wejściowy nie istnieje")
    suffix = input_path.suffix.lower()
    if suffix in (".md", ".txt"):
        return input_path.read_text(encoding="utf-8")
    if suffix == ".docx":
        if shutil.which("pandoc") is None:
            hard_stop(
                "R1", "pandoc", None,
                "wejście .docx wymaga pandoc w PATH (konwersja z zachowaniem "
                "nagłówków sekcji) — zainstaluj pandoc albo podaj .md/.txt",
            )
        result = subprocess.run(
            ["pandoc", "-t", "markdown", str(input_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            hard_stop("W1", "pandoc", input_path.name,
                      f"konwersja nie powiodła się:\n{result.stderr}")
        return result.stdout
    hard_stop("W1", "input_path", suffix,
              "nieobsługiwany format wejścia (dozwolone: .md .txt .docx)")
    raise AssertionError("unreachable")


def _require(cond: bool, errors: list[str], msg: str) -> None:
    if not cond:
        errors.append(msg)


def validate_candidates(data: dict, article_url: str) -> list[str]:
    errors: list[str] = []
    _require(isinstance(data, dict), errors, "korzeń nie jest obiektem JSON")
    if errors:
        return errors
    cands = data.get("candidates")
    _require(isinstance(cands, list) and len(cands) >= 1, errors, "brak candidates[]")
    if errors:
        return errors
    for ci, cand in enumerate(cands):
        tag = f"candidates[{ci}]"
        if not isinstance(cand, dict):
            errors.append(f"{tag}: nie jest obiektem")
            continue
        for field in ("id", "title", "core_thought"):
            _require(bool(str(cand.get(field, "")).strip()), errors, f"{tag}.{field}: puste")
        tone = str(cand.get("tone", "")).strip()
        _require(
            tone in REELS_TONES,
            errors,
            f"{tag}.tone: wymagany JEDEN ton na całą rolkę, jeden z "
            f"{sorted(REELS_TONES)} (jest {tone!r})",
        )
        hooks = cand.get("hook_variants")
        _require(
            isinstance(hooks, list) and len(hooks) >= 2,
            errors,
            f"{tag}.hook_variants: wymagane >=2 warianty (wybór należy do użytkownika)",
        )
        if isinstance(hooks, list):
            for hi, h in enumerate(hooks):
                ok = isinstance(h, dict) and str(h.get("card", "")).strip() and str(h.get("spoken", "")).strip()
                _require(ok, errors, f"{tag}.hook_variants[{hi}]: wymagane card+spoken")
                if isinstance(h, dict):
                    for pole in ("card", "spoken"):
                        tekst = str(h.get(pole, "")).strip()
                        if not tekst:
                            continue
                        _require(
                            tekst.endswith("?") and tekst.count("?") == 1,
                            errors,
                            f"{tag}.hook_variants[{hi}].{pole}: hook musi być "
                            f"JEDNYM pytaniem — kończyć się na '?' i nie mieć "
                            f"nic po nim (jest {tekst!r})",
                        )
                    spoken_slow = len(str(h.get("spoken", "")).split())
                    _require(
                        spoken_slow <= 16,
                        errors,
                        f"{tag}.hook_variants[{hi}].spoken: {spoken_slow} słów "
                        f"(max 16 — hook to jedno krótkie pytanie na jeden "
                        f"oddech)",
                    )
        scenes = cand.get("scenes")
        _require(
            isinstance(scenes, list) and 4 <= len(scenes) <= 10,
            errors,
            f"{tag}.scenes: wymagane 4-10 scen (cel 5-7), jest "
            f"{len(scenes) if isinstance(scenes, list) else 'brak'}",
        )
        if isinstance(scenes, list):
            for si, sc in enumerate(scenes):
                stag = f"{tag}.scenes[{si}]"
                if not isinstance(sc, dict):
                    errors.append(f"{stag}: nie jest obiektem")
                    continue
                for field in ("id", "narration_text_en", "visual_seed"):
                    _require(bool(str(sc.get(field, "")).strip()), errors, f"{stag}.{field}: puste")
                _require(
                    sc.get("scene_intent") in SCENE_INTENTS,
                    errors,
                    f"{stag}.scene_intent: '{sc.get('scene_intent')}' spoza listy {SCENE_INTENTS}",
                )
                slowa = len(str(sc.get("narration_text_en", "")).split())
                _require(
                    slowa <= 45,
                    errors,
                    f"{stag}.narration_text_en: {slowa} slow (~{slowa / 2.4:.0f}s "
                    f"lektora) — max 45, bo scena to JEDNO ujecie z sufitem "
                    f"20 s. Podziel na dwie sceny.",
                )
        intro = cand.get("intro")
        _require(
            isinstance(intro, dict) and str(intro.get("visual_seed", "")).strip(),
            errors,
            f"{tag}.intro.visual_seed: wymagany kadr klipu tytułowego "
            "(intro jest ujęciem, nie planszą tekstową)",
        )
        cta = cand.get("cta")
        cta_ok = isinstance(cta, dict) and str(cta.get("spoken", "")).strip() and str(cta.get("card", "")).strip()
        _require(cta_ok, errors, f"{tag}.cta: wymagane spoken+card")
        _require(
            isinstance(cta, dict) and str(cta.get("visual_seed", "")).strip(),
            errors,
            f"{tag}.cta.visual_seed: wymagany kadr klipu CTA",
        )
        risk = cand.get("moderation_risk")
        risk_ok = isinstance(risk, dict) and risk.get("level") in ("low", "medium", "high")
        _require(risk_ok, errors, f"{tag}.moderation_risk.level: wymagane low|medium|high")
        claims = cand.get("source_claims")
        _require(
            isinstance(claims, list) and len(claims) >= 1,
            errors,
            f"{tag}.source_claims: wymagany >=1 wpis (bramka wiarygodności)",
        )
    return errors


SITE_SPOKEN_NAME = "Example"


def _enforce_spoken_address(cta: dict) -> None:
    import re as _re
    spoken = str(cta.get("spoken", "")).strip()
    flat = spoken.lower().rstrip(".!?").strip()
    if flat.endswith("at example") or flat.endswith("example"):
        return
    body = spoken.rstrip(".!? ").strip()
    body = _re.sub(
        r'\s*(at\s+)?(https?://)?(www\.)?example\.co\.uk\b'
        r'|\s*(at\s+)?example dot co dot uk\b',
        '', body, flags=_re.IGNORECASE).rstrip(".,!? ").strip()
    cta["spoken"] = f"{body} at {SITE_SPOKEN_NAME}." if body else f"Read more at {SITE_SPOKEN_NAME}."


def _normalize(data: dict, article_url: str) -> dict:
    for cand in data.get("candidates", []):
        if isinstance(cand.get("cta"), dict):
            cand["cta"]["url"] = article_url
            _enforce_spoken_address(cand["cta"])
        cand.setdefault("selected_hook_index", None)
        cand.setdefault("production_status", "candidate")
        ensure_card_scenes(cand)
    data["generated_at"] = datetime.now().isoformat(timespec="seconds")
    data["article_url"] = article_url
    return data


def _extract_json_object(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
        text = text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return text
    return text[start : end + 1]


def _diagnose_empty_response() -> str:
    if backends.is_api("text"):
        meta = llm_client.LAST_META
        return (f"tekst przez API: model {meta.get('model')}, done_reason={meta.get('done_reason')}, "
                f"eval_count={meta.get('eval_count')}, myślenie {meta.get('thinking_chars')} zn.")
    try:
        cfg = load_config()[CONFIG_KEY]
        resp = requests.post(
            f"{cfg['base_url']}/api/generate",
            json={
                "model": cfg["model"],
                "prompt": "Reply with the single word: OK",
                "stream": False,
                "options": {"num_predict": 16},
            },
            timeout=120,
        )
        if resp.status_code != 200:
            return f"mini-test HTTP {resp.status_code}: {resp.text[:200]}"
        d = resp.json()
        return (
            f"mini-test: response={d.get('response', '')!r}, "
            f"done_reason={d.get('done_reason')}, "
            f"eval_count={d.get('eval_count')}, model={cfg['model']}"
        )
    except Exception as exc:
        return f"mini-test nieudany: {exc}"


def _dump_raw(raw: str) -> Path:
    DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
    path = DEBUG_DUMP_DIR / f"r1_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    path.write_text(raw, encoding="utf-8")
    return path


def run_r1(
    input_path: Path,
    outdir: Path,
    article_url: str,
    min_candidates: int = 4,
    max_candidates: int = 8,
    culture: str | None = None,
) -> Path:
    document_text = load_source_document(input_path)
    words = len(document_text.split())
    culture_label = CULTURES[culture]["label"] if culture in CULTURES else "(brak)"
    print(f"[W1] Źródło: {input_path.name} ({words} słów), kultura: {culture_label}")

    system = R1_SYSTEM_PROMPT
    if culture in CULTURES:
        system = CULTURES[culture]["prompt"] + "\n\n" + system

    prompt = _build_r1_prompt(document_text, article_url, min_candidates, max_candidates)
    print(f"[W1] Wywołanie LLM (config_key='{CONFIG_KEY}')...")
    raw = ""
    for attempt in (1, 2):
        raw = llm_client.generate(
            prompt=prompt,
            system=system,
            json_mode=True,
            config_key=CONFIG_KEY,
        )
        if raw.strip():
            break
        print(f"[W1] UWAGA: pusta odpowiedź modelu (próba {attempt}/2)"
              + (" — ponawiam..." if attempt == 1 else ""))

    if not raw.strip():
        diag = _diagnose_empty_response()
        hard_stop("W1", "llm_response", diag,
                  "model dwukrotnie zwrócił pustą odpowiedź (HTTP 200, zero "
                  "tokenów). Diagnoza mini-testu w polu wartość: jeśli "
                  "mini-test też pusty -> model/template nie działa przez "
                  "/api/generate (sprawdź `ollama run <model>` ręcznie); "
                  "jeśli mini-test odpowiada -> problem w rozmiarze żądania "
                  "(zmniejsz num_ctx do 16384 i/lub num_predict do 8192 w "
                  "sekcji reels_analysis)")

    try:
        data = json.loads(_extract_json_object(raw))
    except json.JSONDecodeError as exc:
        dump = _dump_raw(raw)
        hard_stop("W1", "llm_response", str(dump),
                  f"odpowiedź nie jest poprawnym JSON nawet po zdjęciu "
                  f"płotków/preambuły ({exc}) — surowiec w dumpie")

    errors = validate_candidates(data, article_url)
    if errors:
        dump = _dump_raw(raw)
        listing = "\n  - ".join(errors)
        hard_stop("W1", "candidates_json", str(dump),
                  f"JSON sparsowany, ale kontrakt złamany:\n  - {listing}")

    data = _normalize(data, article_url)
    if culture:
        data["culture"] = culture

    analysis_dir = outdir / "analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)
    (analysis_dir / "source.md").write_text(document_text, encoding="utf-8")
    out_path = outdir / CANDIDATES_FILENAME
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    n = len(data["candidates"])
    print(f"[W1] OK — {n} kandydatów -> {out_path}")
    for cand in data["candidates"]:
        risk = cand.get("moderation_risk", {})
        print(
            f"[W1]   {cand['id']}: {cand['title']} "
            f"| scen: {len(cand['scenes'])} | risk: {risk.get('level')}"
        )
    return out_path


def run_r1_for_episode(
    episode_id: str,
    min_candidates: int = 4,
    max_candidates: int = 8,
) -> Path:
    try:
        state = read_episode(episode_id)
    except FileNotFoundError as exc:
        hard_stop("W1", "episode_id", episode_id, str(exc))
        raise AssertionError("unreachable")
    ep_dir = episode_dir(episode_id)
    source_rel = state.get("source_file")
    article_url = state.get("article_url", "")
    if not source_rel:
        hard_stop("W1", "source_file", None,
                  f"episode.json odcinka {episode_id} nie ma pola source_file")
    if not article_url:
        hard_stop("W1", "article_url", None,
                  f"episode.json odcinka {episode_id} nie ma pola article_url")
    return run_r1(
        input_path=ep_dir / source_rel,
        outdir=ep_dir,
        article_url=article_url,
        min_candidates=min_candidates,
        max_candidates=max_candidates,
        culture=state.get("culture"),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="R1 — analiza dokumentu (tryb Rolki FB)")
    parser.add_argument(
        "episode_id",
        nargs="?",
        default=None,
        help="ID odcinka Rolki ({output_root}/_reels/{id}) — kontrakt job_managera",
    )
    parser.add_argument("--input", help="[tryb manualny] Plik źródłowy (.docx/.md/.txt)")
    parser.add_argument("--outdir", help="[tryb manualny] Katalog wyjściowy")
    parser.add_argument("--url", help="[tryb manualny] URL artykułu (CTA)")
    parser.add_argument("--min-candidates", type=int, default=4)
    parser.add_argument("--max-candidates", type=int, default=8)
    args = parser.parse_args()
    try:
        if args.episode_id:
            run_r1_for_episode(
                args.episode_id,
                min_candidates=args.min_candidates,
                max_candidates=args.max_candidates,
            )
        elif args.input and args.outdir and args.url:
            run_r1(
                input_path=Path(args.input),
                outdir=Path(args.outdir),
                article_url=args.url,
                min_candidates=args.min_candidates,
                max_candidates=args.max_candidates,
            )
        else:
            parser.error(
                "Podaj episode_id ALBO komplet --input/--outdir/--url (tryb manualny)."
            )
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()