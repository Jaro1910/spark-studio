from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import requests

from src.common.config import load_config
from src.common.errors import hard_stop

FILENAME = "_backends.json"
MODES = ("local", "api")
DEFAULTS: dict = {
    "text": {"mode": "local", "base_url": "", "api_key": "", "model": "", "vision_model": "", "embed_model": ""},
    "media": {"api_key": ""},
    "image": {"mode": "local", "model": "fal-ai/flux-2/klein/4b", "edit_model": "fal-ai/flux-2/klein/4b/edit"},
    "tts": {"mode": "local", "model": "bytedance/seed-audio-1.5/text-to-audio"},
    "video": {"mode": "local", "i2v_model": "fal-ai/wan/v2.2-a14b/image-to-video",
              "s2v_model": "fal-ai/wan/v2.2-14b/speech-to-video"},
    "audio": {"mode": "local", "sfx_model": "fal-ai/stable-audio-25/text-to-audio", "music_model": "fal-ai/ace-step"},
}
FAL_KINDS = {"image": "obrazy", "tts": "głos", "video": "wideo", "audio": "efekty i muzyka"}
ENV_KEYS = {"text": "PODCAST_TEXT_API_KEY", "media": "FAL_KEY"}
SECRET = "api_key"


def path() -> Path:
    return Path(load_config()["paths"]["output_root"]) / FILENAME


def read() -> dict:
    out = {kind: dict(vals) for kind, vals in DEFAULTS.items()}
    p = path()
    if p.is_file():
        try:
            saved = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as exc:
            hard_stop("USTAWIENIA", str(p), None, f"plik ustawień modeli jest uszkodzony ({exc}) — popraw go albo usuń")
        for kind, vals in out.items():
            vals.update({k: v for k, v in (saved.get(kind) or {}).items() if k in vals})
    for kind, env in ENV_KEYS.items():
        if not out[kind].get(SECRET):
            out[kind][SECRET] = os.environ.get(env, "")
    return out


def public() -> dict:
    out = read()
    for vals in out.values():
        if SECRET in vals:
            vals["has_key"] = bool(vals.pop(SECRET))
    return out


def write(changes: dict) -> dict:
    p = path()
    saved = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    for kind, vals in (changes or {}).items():
        if kind not in DEFAULTS or not isinstance(vals, dict):
            raise ValueError(f"nieznany rodzaj modelu: {kind}")
        cur = dict(DEFAULTS[kind], **(saved.get(kind) or {}))
        for key, value in vals.items():
            if key not in DEFAULTS[kind]:
                raise ValueError(f"nieznane ustawienie: {kind}.{key}")
            value = str(value or "").strip()
            if key == "mode" and value not in MODES:
                raise ValueError(f"{kind}.mode: dozwolone {MODES}")
            if key == SECRET and not value:
                continue
            cur[key] = value
        saved[kind] = cur
    for kind in changes or {}:
        if saved[kind].get("mode") == "api":
            _check(kind, saved)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass
    return public()


def _check(kind: str, saved: dict) -> None:
    vals = dict(DEFAULTS[kind], **(saved.get(kind) or {}))
    if kind in FAL_KINDS:
        media = dict(DEFAULTS["media"], **(saved.get("media") or {}))
        if not (media[SECRET] or os.environ.get(ENV_KEYS["media"])):
            raise ValueError(f"{FAL_KINDS[kind]} przez API: najpierw zapisz klucz fal.ai")
        if not all(v for k, v in vals.items() if k != "mode"):
            raise ValueError(f"{FAL_KINDS[kind]} przez API: podaj nazwę modelu fal.ai")
    if kind == "text":
        if not vals["base_url"].startswith(("http://", "https://")):
            raise ValueError("tekst przez API: podaj adres serwera (np. https://…/v1)")
        if not vals["model"]:
            raise ValueError("tekst przez API: podaj nazwę modelu")


def is_api(kind: str) -> bool:
    return read()[kind]["mode"] == "api"


def text_models() -> list[str]:
    t = read()["text"]
    return [m for m in dict.fromkeys((t["model"], t["vision_model"])) if m]


def _text(phase: str) -> dict:
    t = read()["text"]
    try:
        _check("text", {"text": t})
    except ValueError as exc:
        hard_stop(phase, "ustawienia modeli", None, f"{exc} — okno „Modele” w górnym pasku")
    return t


def _headers(t: dict) -> dict:
    return {"Authorization": f"Bearer {t[SECRET]}"} if t[SECRET] else {}


def _post(t: dict, route: str, payload: dict, timeout_s: float, phase: str) -> requests.Response:
    url = f"{t['base_url'].rstrip('/')}/{route}"
    try:
        return requests.post(url, json=payload, headers=_headers(t), timeout=timeout_s)
    except requests.exceptions.Timeout:
        hard_stop(phase, "request_timeout_s", timeout_s, f"serwer API ({url}) nie odpowiedział w wyznaczonym czasie")
    except requests.exceptions.RequestException as exc:
        hard_stop(phase, "adres API", url, f"brak połączenia z serwerem API: {exc}")


def message_content(prompt: str, images: list | None, phase: str) -> str | list:
    if not images:
        return prompt
    content: list = [{"type": "text", "text": prompt}]
    for image in images:
        p = Path(image)
        if not p.is_file():
            hard_stop(phase, "obraz", str(p), "plik obrazu nie istnieje")
        mime = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode('ascii')}"}})
    return content


def chat(prompt: str, system: str | None, options: dict, timeout_s: float, images: list | None = None,
         phase: str = "LLM") -> tuple[str, dict]:
    t = _text(phase)
    model = (t["vision_model"] or t["model"]) if images else t["model"]
    messages = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": message_content(prompt, images, phase)}]
    payload: dict = {"model": model, "messages": messages, "stream": False}
    for key in ("temperature", "top_p"):
        if options.get(key) is not None:
            payload[key] = float(options[key])
    if options.get("seed") is not None:
        payload["seed"] = int(options["seed"])
    limit = int(options.get("num_predict") or 0)
    if limit > 0:
        payload["max_tokens"] = limit
    r = _post(t, "chat/completions", payload, timeout_s, phase)
    if r.status_code == 400 and "max_completion_tokens" in r.text and "max_tokens" in payload:
        payload["max_completion_tokens"] = payload.pop("max_tokens")
        r = _post(t, "chat/completions", payload, timeout_s, phase)
    if r.status_code != 200:
        hard_stop(phase, "serwer API", r.status_code, f"serwer API ({model}) zwrócił błąd: {r.text[:500]}")
    try:
        data = r.json()
        choice = data["choices"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        hard_stop(phase, "serwer API", r.text[:300], "odpowiedź serwera API nie ma formatu OpenAI (choices)")
    msg = choice.get("message") or {}
    usage = data.get("usage") or {}
    content = msg.get("content") or ""
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    meta = {"model": data.get("model") or model, "done_reason": choice.get("finish_reason"),
            "eval_count": usage.get("completion_tokens"), "prompt_eval_count": usage.get("prompt_tokens"),
            "num_ctx": options.get("num_ctx"), "num_predict": options.get("num_predict"),
            "thinking": msg.get("reasoning_content") or msg.get("reasoning") or ""}
    return content, meta


def embed(texts: list[str], timeout_s: float, phase: str) -> list[list[float]]:
    t = _text(phase)
    if not t["embed_model"]:
        hard_stop(phase, "ustawienia modeli", None,
                  "tekst przez API: brak modelu embeddingów — wpisz go w oknie „Modele” albo wyłącz pamięć odcinka")
    r = _post(t, "embeddings", {"model": t["embed_model"], "input": texts}, timeout_s, phase)
    if r.status_code != 200:
        hard_stop(phase, "serwer API", r.status_code, f"embeddingi ({t['embed_model']}): {r.text[:500]}")
    try:
        rows = sorted(r.json()["data"], key=lambda d: d.get("index", 0))
        return [row["embedding"] for row in rows]
    except (ValueError, KeyError, TypeError):
        hard_stop(phase, "serwer API", r.text[:300], "odpowiedź embeddingów nie ma formatu OpenAI (data)")
