from __future__ import annotations

import argparse
import copy
import random
import re
import shutil
import sys
from pathlib import Path

from src.api.speakers import VOICES_DIR
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.r5_motion import zwolnij_ollame
from src.reklamy import store
from src.reklamy.k3_understand import PIPELINE, production_settings
from src.reklamy.k5_script import S2V_MAX_S
from src.reklamy.k6_cast import chosen_script
from src.reklamy.llm_json import ask_json

PHASE = "K7"

URL_RE = re.compile(r"(?:https?://)?(?:www\.)?[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?:/[^\s,;!?)]*)?")
NUM_RE = re.compile(r"(?<![\w])\d+(?:[.,]\d+)?(?![\w])")

SYSTEM = PIPELINE + (
    "\n\nYour stage: voice direction. For every scene that has spoken text choose ONE tone preset from the list "
    "(it sets the voice's delivery for that scene). For every web address that appears in spoken text or is "
    "shown on screen, give how the voice-over SAYS it: only the brand/site name in natural words of the ad "
    "language — never 'www', 'dot', 'co uk' or other address parts (e.g. 'www.example-shop.co.uk' -> "
    "'Example Shop'). Also write a short music prompt in English for a music generator: genre, mood, "
    "instruments, tempo — background music under a voice-over, no vocals.\n"
    "Respond with a JSON object only."
)

PROMPT = """PRODUCTION SETTINGS:
{settings}

AD LANGUAGE: {ad_lang}
MUSIC MOOD FROM THE SCRIPT: {music}

TONE PRESETS (choose by name): {presets}

SCENES WITH SPOKEN TEXT:
{scenes}

WEB ADDRESSES TO NAME: {urls}

Return JSON:
{{"tones": [{{"scene": "<scene id>", "tone": "<preset name>", "why": "<short reason>"}}],
  "spoken_names": [{{"address": "<address as written>", "spoken": "<what the voice says>"}}],
  "music_prompt": "<English prompt for background music>"}}"""


def norm_url(u: str) -> str:
    u = re.sub(r"^https?://", "", u.strip().lower()).rstrip("/.")
    return re.sub(r"^www\.", "", u)


def find_urls(text: str) -> list[str]:
    return [m.group(0).rstrip(".") for m in URL_RE.finditer(text or "")]


def tts_text(text: str, language: str, spoken: dict) -> tuple[str, list[str]]:
    missing: list[str] = []

    def url(m: re.Match) -> str:
        raw = m.group(0)
        trail = ""
        while raw and raw[-1] in ".,":
            trail, raw = raw[-1] + trail, raw[:-1]
        name = spoken.get(norm_url(raw))
        if not name:
            missing.append(raw)
            return raw + trail
        return name + trail

    out = URL_RE.sub(url, text or "")
    if (language or "").lower().startswith("pl"):
        from num2words import num2words

        def num(m: re.Match) -> str:
            v = m.group(0).replace(",", ".")
            return num2words(float(v) if "." in v else int(v), lang="pl")
        out = NUM_RE.sub(num, out)
    return out, missing


def presets() -> dict:
    return dict((load_config().get("reklamy_audio") or {}).get("tone_presets") or {})


def speakers(script: dict) -> list[dict]:
    out = []
    if any(sc["kind"] in ("client_video", "i2v") and sc.get("narration") for sc in script["scenes"]):
        out.append({"id": "narrator", "name": "Lektor"})
    by_id = {c["id"]: c for c in script["characters"]}
    for cid in dict.fromkeys(sc["speaker"] for sc in script["scenes"] if sc["kind"] == "s2v" and sc.get("speaker")):
        c = by_id.get(cid) or {}
        out.append({"id": cid, "name": c.get("name") or cid})
    return out


def spoken_scenes(script: dict) -> list[dict]:
    out = []
    for sc in script["scenes"]:
        if sc["kind"] == "s2v" and sc.get("speech"):
            out.append({"id": sc["id"], "kind": sc["kind"], "who": sc["speaker"], "text": sc["speech"],
                        "scene_s": sc.get("duration_s")})
        elif sc["kind"] in ("client_video", "i2v") and sc.get("narration"):
            out.append({"id": sc["id"], "kind": sc["kind"], "who": "narrator", "text": sc["narration"],
                        "scene_s": sc.get("duration_s")})
    return out


def voice_key(v: dict | None) -> str | None:
    if not v:
        return None
    return f"clone:{v['name']}" if v.get("type") == "clone" else f"builtin:{v['name']}"


def fresh(e: dict, voice: str | None) -> bool:
    a = e.get("audio")
    return bool(a) and a.get("text") == e.get("tts_text") and a.get("tone") == e.get("tone") and a.get("voice") == voice


def _language(episode_id: str) -> str:
    return store.read_form(episode_id)["language"]


def sync(episode_id: str, data: dict) -> dict:
    script = chosen_script(episode_id)
    rev = store.read_episode(episode_id)["revisions"].get("k5")
    lang = _language(episode_id)
    current = {s["id"]: s for s in spoken_scenes(script)}
    data["scenes"] = {k: v for k, v in data["scenes"].items() if k in current}
    for sid, sc in current.items():
        e = data["scenes"].setdefault(sid, {"tone": None, "tts_text": None, "source_text": None, "audio": None})
        if e.get("source_text") != sc["text"]:
            e["source_text"] = sc["text"]
            e["tts_text"] = tts_text(sc["text"], lang, data["spoken_names"])[0]
    ids = {s["id"] for s in speakers(script)}
    data["voices"] = {k: v for k, v in data["voices"].items() if k in ids}
    data["k5_rev"] = rev
    return data


def _problems(episode_id: str, data: dict, script: dict) -> tuple[list[dict], dict]:
    frags = store.fragment_index(episode_id)
    pres = presets()
    problems, per_scene = [], {}
    for s in spoken_scenes(script):
        e = data["scenes"].get(s["id"]) or {}
        issues = []
        a = e.get("audio")
        voice = voice_key(data["voices"].get(s["who"]))
        if not e.get("tone") or e["tone"] not in pres:
            issues.append(("error", "wybierz ton"))
        if tts_text(e.get("source_text") or "", _language(episode_id), data["spoken_names"])[1]:
            issues.append(("warning", "adres www bez nazwy mówionej — uzupełnij nazwy"))
        if not a:
            issues.append(("error", "brak nagrania"))
        elif not fresh(e, voice):
            issues.append(("error", "nagranie nieaktualne (zmienił się tekst, ton albo głos)"))
        else:
            d = a["duration_s"]
            if s["kind"] == "s2v" and d > S2V_MAX_S:
                issues.append(("error", f"kwestia {d:g} s — S2V maks. {S2V_MAX_S:.1f} s (skróć w karcie 5)"))
            sc = next(x for x in script["scenes"] if x["id"] == s["id"])
            if s["kind"] == "client_video" and sc.get("video") in frags and d > frags[sc["video"]]["duration"] + 0.3:
                issues.append(("warning", f"lektor {d:g} s, a fragment {frags[sc['video']]['duration']:g} s"))
        per_scene[s["id"]] = [{"level": lv, "text": t} for lv, t in issues]
        problems += [{"level": lv, "text": f"{s['id']}: {t}"} for lv, t in issues]
    for sp in speakers(script):
        if not data["voices"].get(sp["id"]):
            problems.append({"level": "error", "text": f"wybierz głos: {sp['name']}"})
    if not data["music"]:
        problems.append({"level": "error", "text": "brak muzyki (ACE-Step albo Twój plik)"})
    return problems, per_scene


def ad_length(episode_id: str, data: dict, script: dict) -> float:
    total = 0.0
    frags = store.fragment_index(episode_id)
    for sc in script["scenes"]:
        a = ((data["scenes"].get(sc["id"]) or {}).get("audio") or {}).get("duration_s") or 0.0
        if sc["kind"] == "client_video":
            total += (frags.get(sc.get("video")) or {}).get("duration", sc.get("duration_s") or 0)
        elif sc["kind"] == "s2v":
            total += a or sc.get("duration_s") or 0
        else:
            total += max(float(sc.get("duration_s") or 0), a)
    return round(total, 1)


def view(episode_id: str) -> dict:
    data = store.read_audio(episode_id)
    sync(episode_id, data)
    script = chosen_script(episode_id)
    problems, per_scene = _problems(episode_id, data, script)
    names = {c["id"]: c.get("name") or c["id"] for c in script["characters"]}
    scenes = []
    for s in spoken_scenes(script):
        e = data["scenes"][s["id"]]
        scenes.append({**s, "who_name": "Lektor" if s["who"] == "narrator" else names.get(s["who"], s["who"]),
                       "tone": e.get("tone"), "tone_why": e.get("tone_why", ""), "tts_text": e.get("tts_text"),
                       "audio": e.get("audio"), "issues": per_scene[s["id"]]})
    urls = sorted({norm_url(u) for s in spoken_scenes(script) for u in find_urls(s["text"])}
                  | ({norm_url(u) for u in find_urls(_screen_url(episode_id))}))
    return {"script": {"id": script["id"], "title": script["title"], "music": script.get("music", "")},
            "language": _language(episode_id), "speakers": speakers(script), "voices": data["voices"],
            "scenes": scenes, "presets": presets(), "spoken_names": {u: data["spoken_names"].get(u, "") for u in urls},
            "music": data["music"], "music_prompt": data["music_prompt"], "ad_length_s": ad_length(episode_id, data, script),
            "problems": problems, "k5_rev": data["k5_rev"]}


def _screen_url(episode_id: str) -> str:
    f = store.read_form(episode_id)["screen_url"]
    return f["value"] if f.get("use") else ""


def check_ready(episode_id: str) -> None:
    errors = [p["text"] for p in view(episode_id)["problems"] if p["level"] == "error"]
    if errors:
        raise ValueError("do poprawy: " + "; ".join(errors))


def _save(episode_id: str, data: dict) -> dict:
    store.write_audio(episode_id, data)
    store.clear_approvals_from(episode_id, "k7")
    return view(episode_id)


def set_voice(episode_id: str, who: str, vtype: str, name: str) -> dict:
    data = sync(episode_id, store.read_audio(episode_id))
    if who not in {s["id"] for s in speakers(chosen_script(episode_id))}:
        raise ValueError(f"nikt taki nie mówi w scenariuszu: {who}")
    if not name:
        data["voices"].pop(who, None)
    elif vtype not in ("builtin", "clone"):
        raise ValueError("typ głosu: builtin albo clone")
    else:
        data["voices"][who] = {"type": vtype, "name": name}
    return _save(episode_id, data)


def set_scene(episode_id: str, scene: str, tone: str | None, text: str | None) -> dict:
    data = sync(episode_id, store.read_audio(episode_id))
    if scene not in data["scenes"]:
        raise ValueError(f"scena bez tekstu mówionego: {scene}")
    if tone is not None:
        if tone and tone not in presets():
            raise ValueError(f"nieznany ton: {tone}")
        data["scenes"][scene]["tone"] = tone or None
    if text is not None:
        data["scenes"][scene]["tts_text"] = text.strip()
    return _save(episode_id, data)


def set_names(episode_id: str, names: dict) -> dict:
    data = sync(episode_id, store.read_audio(episode_id))
    data["spoken_names"].update({norm_url(k): str(v or "").strip() for k, v in names.items()})
    data["spoken_names"] = {k: v for k, v in data["spoken_names"].items() if v}
    lang = _language(episode_id)
    for e in data["scenes"].values():
        if find_urls(e.get("source_text") or ""):
            e["tts_text"] = tts_text(e["source_text"], lang, data["spoken_names"])[0]
    return _save(episode_id, data)


def set_music_prompt(episode_id: str, prompt: str) -> dict:
    data = store.read_audio(episode_id)
    data["music_prompt"] = str(prompt or "").strip()
    store.write_audio(episode_id, data)
    return view(episode_id)


def add_music_file(episode_id: str, filename: str, stream) -> dict:
    ext = Path(filename or "").suffix.lower()
    allowed = (load_config().get("reklamy_audio") or {}).get("music_ext") or [".mp3", ".wav"]
    if ext not in allowed:
        raise ValueError(f"{filename}: dozwolone {', '.join(allowed)}")
    d = store.episode_dir(episode_id) / "audio"
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"music_own_{store.now().replace(':', '')}{ext}"
    with dest.open("wb") as out:
        shutil.copyfileobj(stream, out, length=8 * 1024 * 1024)
    data = store.read_audio(episode_id)
    data["music"] = {"source": "file", "file": str(dest.relative_to(store.episode_dir(episode_id))).replace("\\", "/"),
                     "name": Path(filename).name, "created_at": store.now()}
    return _save(episode_id, data)


def _llm_key(episode_id: str) -> str:
    model = store.read_episode(episode_id)["models"].get("llm")
    if not model:
        hard_stop(PHASE, "model LLM", None, "wybierz model LLM (lista z ollama list)")
    cfg = load_config()
    runtime = copy.deepcopy(cfg["reklamy_llm"])
    runtime["model"] = model
    cfg["_reklamy_llm_runtime"] = runtime
    return "_reklamy_llm_runtime"


def prepare(episode_id: str, data: dict, log) -> None:
    script = chosen_script(episode_id)
    scenes = spoken_scenes(script)
    urls = sorted({u for s in scenes for u in find_urls(s["text"])} | set(find_urls(_screen_url(episode_id))))
    lines = [f"- {s['id']} ({'voice-over' if s['who'] == 'narrator' else 'character talking to camera'}): {s['text']}"
             for s in scenes]
    prompt = PROMPT.format(settings=production_settings(episode_id),
                           ad_lang=store.LANGUAGES.get(_language(episode_id), _language(episode_id)),
                           music=script.get("music") or "-", presets=", ".join(presets()),
                           scenes="\n".join(lines) or "(none)", urls=", ".join(urls) or "(none)")
    key = _llm_key(episode_id)
    log(f"LLM {load_config()[key]['model']}: tony scen, nazwy mówione adresów, prompt muzyki")
    out = ask_json(PHASE, key, SYSTEM, prompt, store.episode_dir(episode_id) / "audio", "rezyseria",
                   episode_id=episode_id)
    pres = presets()
    for t in out.get("tones") or []:
        if not isinstance(t, dict) or t.get("scene") not in data["scenes"]:
            continue
        tone = str(t.get("tone") or "").strip()
        if tone in pres:
            data["scenes"][t["scene"]]["tone"] = tone
            data["scenes"][t["scene"]]["tone_why"] = str(t.get("why") or "").strip()
        else:
            log(f"  {t['scene']}: model podał ton spoza listy „{tone}” — wybierz w karcie")
    for n in out.get("spoken_names") or []:
        if isinstance(n, dict) and n.get("address") and n.get("spoken"):
            data["spoken_names"][norm_url(str(n["address"]))] = str(n["spoken"]).strip()
    if str(out.get("music_prompt") or "").strip():
        data["music_prompt"] = str(out["music_prompt"]).strip()
        log(f"  prompt muzyki: {data['music_prompt']}")
    else:
        log("  model nie podał promptu muzyki — zostanie dopisany przy „Generuj muzykę”")
    lang = _language(episode_id)
    for e in data["scenes"].values():
        e["tts_text"] = tts_text(e["source_text"], lang, data["spoken_names"])[0]
    for sid, e in data["scenes"].items():
        log(f"  {sid}: ton {e.get('tone')} — {e['tts_text'][:120]}")
    for k, v in data["spoken_names"].items():
        log(f"  adres {k} -> „{v}”")


def synthesize(episode_id: str, data: dict, ids: list[str], log) -> None:
    from src.phases import f3_tts
    from src.rolki_wan_audio.w4_tts import collapse_long_pauses

    cfg = load_config().get("reklamy_audio") or {}
    script = chosen_script(episode_id)
    by_id = {s["id"]: s for s in spoken_scenes(script)}
    pres = presets()
    lang = _language(episode_id)
    if not lang:
        hard_stop(PHASE, "język reklamy", None, "wybierz język w karcie 1")
    for sid in ids:
        e, s = data["scenes"][sid], by_id[sid]
        if not e.get("tone") or e["tone"] not in pres:
            hard_stop(PHASE, "ton", sid, "wybierz ton sceny")
        if not data["voices"].get(s["who"]):
            hard_stop(PHASE, "głos", s["who"], "wybierz głos (opis głosu albo klon)")
        if not (e.get("tts_text") or "").strip():
            hard_stop(PHASE, "tekst dla XTTS", sid, "pusty tekst")
    f3_tts.TONE_PARAMS.update({k: dict(v) for k, v in pres.items()})
    zwolnij_ollame(load_config()["reklamy_llm"]["base_url"], tag=f"[{PHASE}]")
    out_dir = store.episode_dir(episode_id) / "audio"
    out_dir.mkdir(parents=True, exist_ok=True)
    for sid in ids:
        e, s = data["scenes"][sid], by_id[sid]
        v = data["voices"][s["who"]]
        wav = str(VOICES_DIR / v["name"]) if v["type"] == "clone" else None
        if wav and not Path(wav).is_file():
            hard_stop(PHASE, "próbka głosu", wav, "nie ma tej próbki w src/voices")
        log(f"TTS {sid} [{s['who']}] ton={e['tone']} głos={voice_key(v)}: {e['tts_text'][:100]}")
        audio, dur = f3_tts.synthesize_turn(text=e["tts_text"], speaker_name=None if wav else v["name"], language=lang,
                                            tone=e["tone"], chunk_max_chars=int(cfg.get("chunk_max_chars", 220)),
                                            chunk_min_chars=int(cfg.get("chunk_min_chars", 150)), speaker_wav=wav,
                                            cuda_device=str(cfg.get("cuda_device", "cuda:0")))
        if cfg.get("collapse_pauses", True):
            audio, dur = collapse_long_pauses(audio, max_pause_s=float(cfg.get("max_pause_s", 0.6)),
                                              threshold_db=float(cfg.get("silence_threshold_db", -40.0)))
        dest = out_dir / f"{sid}.wav"
        f3_tts.save_audio(audio, dest)
        e["audio"] = {"file": f"audio/{sid}.wav", "duration_s": round(float(dur), 2), "text": e["tts_text"],
                      "tone": e["tone"], "voice": voice_key(v), "created_at": store.now()}
        store.write_audio(episode_id, data)
        log(f"  -> audio/{sid}.wav ({e['audio']['duration_s']} s)")


MUSIC_SYSTEM = PIPELINE + (
    "\n\nYour stage: write ONE short English prompt for a music generator (ACE-Step): background music under "
    "a voice-over, no vocals — genre, mood, instruments, tempo. Respond with a JSON object only."
)


def music_prompt_llm(episode_id: str, log) -> str:
    script = chosen_script(episode_id)
    prompt = (f"PRODUCTION SETTINGS:\n{production_settings(episode_id)}\n\nMUSIC MOOD FROM THE SCRIPT: "
              f"{script.get('music') or '-'}\n\nReturn JSON: {{\"music_prompt\": \"<English prompt>\"}}")
    key = _llm_key(episode_id)
    log(f"LLM {load_config()[key]['model']}: prompt muzyki (pole było puste)")
    out = ask_json(PHASE, key, MUSIC_SYSTEM, prompt, store.episode_dir(episode_id) / "audio", "prompt_muzyki",
                   episode_id=episode_id)
    text = str(out.get("music_prompt") or "").strip()
    if not text:
        hard_stop(PHASE, "prompt muzyki", None, "model nie podał promptu muzyki — wpisz go w karcie")
    log(f"  prompt muzyki: {text}")
    return text


def music(episode_id: str, data: dict, log) -> None:
    from src.reklamy import acestep

    if not data["music_prompt"]:
        data["music_prompt"] = music_prompt_llm(episode_id, log)
        store.write_audio(episode_id, data)
    script = chosen_script(episode_id)
    length = ad_length(episode_id, data, script) + float((load_config()["reklamy_audio"].get("acestep") or {}).get("tail_s", 1.5))
    zwolnij_ollame(load_config()["reklamy_llm"]["base_url"], tag=f"[{PHASE}]")
    seed = random.randint(0, 2**31 - 1)
    prompt = f"instrumental, no vocals, {data['music_prompt']}"
    log(f"ACE-Step: {length:.1f} s — {prompt[:160]}")
    proc = None
    try:
        proc = acestep.ensure_running(log=log)
        src = acestep.generate_instrumental(prompt, length, seed, log=log)
        if not Path(src).is_file():
            hard_stop(PHASE, "ACE-Step — plik", src, "ACE-Step zwrócił ścieżkę, której nie ma na dysku")
        dest = store.episode_dir(episode_id) / "audio" / f"music_ace_{store.now().replace(':', '')}{Path(src).suffix}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    except acestep.AceStepError as exc:
        hard_stop(PHASE, "ACE-Step", acestep._url(), str(exc))
    finally:
        acestep.stop(proc, log=log)
    data["music"] = {"source": "ace", "file": str(dest.relative_to(store.episode_dir(episode_id))).replace("\\", "/"),
                     "prompt": prompt, "seed": seed, "duration_s": round(length, 1), "created_at": store.now()}
    log(f"  -> {data['music']['file']}")


def run(episode_id: str) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k6"):
        hard_stop(PHASE, "karta 6", None, "najpierw zatwierdź kartę 6 (Obsada)")
    data = sync(episode_id, store.read_audio(episode_id))
    req = data.get("request") or {}
    mode = req.get("mode")
    if mode not in ("prepare", "tts", "music"):
        hard_stop(PHASE, "zlecenie", mode, "brak zlecenia — uruchom z karty 7")
    data["request"] = None
    store.write_audio(episode_id, data)
    log = lambda msg: print(msg, flush=True)
    if mode == "prepare":
        prepare(episode_id, data, log)
    elif mode == "tts":
        wanted = req.get("scenes") or list(data["scenes"])
        if req.get("only_stale"):
            who = {s["id"]: s["who"] for s in spoken_scenes(chosen_script(episode_id))}
            wanted = [s for s in wanted if s in data["scenes"]
                      and not fresh(data["scenes"][s], voice_key(data["voices"].get(who[s])))]
        ids = [s for s in wanted if s in data["scenes"]]
        if not ids:
            log("wszystkie sceny mają aktualne nagrania")
        else:
            synthesize(episode_id, data, ids, log)
    else:
        music(episode_id, data, log)
    store.write_audio(episode_id, data)
    store.clear_approvals_from(episode_id, "k7")
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 7: Audio i narracja")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
