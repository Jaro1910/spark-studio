from __future__ import annotations

import re

from src.common.config import load_config

_TLDS = r"(?:co\.uk|org\.uk|com\.pl|com|net|org|pl|uk|de|eu|io|shop|store|info|biz|fr|es|it|nl|cz)"
URL_RE = re.compile(
    rf"(?:https?://)?(?:www\.)?(?P<core>[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*?)\.{_TLDS}\b(?:/[^\s,;!?)]*)?",
    re.IGNORECASE)


def _cfg() -> dict:
    return load_config().get("ads_tts") or {}


def _host(url: str) -> str:
    host = re.sub(r"^https?://", "", (url or "").strip(), flags=re.IGNORECASE)
    return re.sub(r"^www\.", "", host, flags=re.IGNORECASE).split("/")[0].lower()


def episode_url_speech(form: dict | None) -> dict[str, str]:
    brand = (form or {}).get("brand") or {}
    host = _host(brand.get("website") or "")
    spoken = (brand.get("website_spoken") or brand.get("name") or "").strip()
    return {host: spoken} if host and spoken else {}


def episode_pronunciation(form: dict | None) -> dict[str, str]:
    out = {}
    for line in ((form or {}).get("brand") or {}).get("pronunciation") or []:
        word, _, spoken = str(line).partition("=")
        if word.strip() and spoken.strip():
            out[word.strip()] = spoken.strip()
    return out


def speak_urls(text: str, form: dict | None = None) -> str:
    table = {k.lower().removeprefix("www."): v for k, v in (_cfg().get("url_speech") or {}).items()}
    table.update(episode_url_speech(form))

    def repl(m: re.Match) -> str:
        full = m.group(0)
        host = re.sub(r"^https?://", "", full, flags=re.IGNORECASE)
        host = re.sub(r"^www\.", "", host, flags=re.IGNORECASE).split("/")[0].lower()
        if host in table:
            return table[host]
        core = m.group("core").split(".")[-1]
        return core.replace("-", " ")

    return URL_RE.sub(repl, text)


def apply_pronunciation(text: str, lang: str, form: dict | None = None) -> str:
    table = dict((_cfg().get("pronunciation") or {}).get(lang) or {})
    table.update(episode_pronunciation(form))
    for word, spoken in table.items():
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", spoken, text)
    return text


NUMBERS_SYSTEM = (
    "You prepare Polish voice-over text for a text-to-speech engine. Rewrite the "
    "sentence so that EVERY number, year, date, time, percentage, price, measurement "
    "and unit abbreviation is written fully in Polish words with the grammatically "
    "correct case and gender for its context (e.g. 'w 1952 roku' -> 'w tysiąc "
    "dziewięćset pięćdziesiątym drugim roku', '1 g' -> 'jeden gram', '4 min' -> "
    "'cztery minuty', '14,99 zł' -> 'czternaście złotych dziewięćdziesiąt dziewięć "
    "groszy'). Change NOTHING else: same words, same order, same punctuation. "
    "Respond with JSON only."
)

NUMBERS_PROMPT = """SENTENCE: {text}

Return JSON: {{"text": "<the sentence with all numbers written in words>"}}"""


def _words(text: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[^\W\d_]+", text) if len(w) > 2]


def _valid(original: str, rewritten: str) -> str | None:
    if re.search(r"\d", rewritten):
        return "w tekście zostały cyfry"
    kept = _words(rewritten)
    orig = _words(original)
    if orig:
        present = sum(1 for w in orig if w in kept)
        if present / len(orig) < 0.9:
            return "model zmienił pozostałe słowa"
    return None


def _num2words_fallback(text: str, lang: str) -> str | None:
    try:
        from num2words import num2words
    except ImportError:
        return None

    def repl(m: re.Match) -> str:
        raw = m.group(0).replace(",", ".")
        try:
            value = float(raw) if "." in raw else int(raw)
            return num2words(value, lang=lang)
        except (ValueError, NotImplementedError, OverflowError):
            return m.group(0)
    return re.sub(r"\d+(?:[.,]\d+)?", repl, text)


def numbers_to_words(text: str, lang: str, model: str | None) -> tuple[str, str]:
    if not re.search(r"\d", text) or lang not in (_cfg().get("numbers_as_words") or ["pl"]):
        return text, ""
    from src.reklamy import llm
    try:
        data, _raw = llm.generate_json(NUMBERS_PROMPT.format(text=text), NUMBERS_SYSTEM, model)
        out = str(data.get("text") or "").strip()
        problem = _valid(text, out) if out else "pusta odpowiedź"
    except ValueError as exc:
        out, problem = "", f"odpowiedź nie jest JSON ({exc})"
    if not problem:
        return out, ""
    fallback = _num2words_fallback(text, lang)
    if fallback and not re.search(r"\d", fallback):
        return fallback, f"liczby bez odmiany (num2words) — model: {problem}; popraw ręcznie, jeśli trzeba"
    return text, f"liczby zostały cyfrowo — model: {problem}; popraw tekst lektora ręcznie"


def for_voice(text: str, lang: str, model: str | None, form: dict | None = None) -> tuple[str, str]:
    spoken = speak_urls(text, form)
    spoken, note = numbers_to_words(spoken, lang, model)
    return apply_pronunciation(spoken, lang, form), note
