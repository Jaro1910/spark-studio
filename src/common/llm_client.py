from __future__ import annotations

import json
from typing import Any

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import hard_stop


LAST_META: dict[str, Any] = {}


def _is_soft_json_model(model_name: str) -> bool:
    return str(model_name).lower().strip().startswith("gemma4")


def _apply_gemma4_samplers(options: dict) -> None:
    options["temperature"] = 1.0
    options["top_p"] = 0.95
    options["top_k"] = 64


def _extract_final_json(raw: str) -> str:
    if not raw:
        return raw
    decoder = json.JSONDecoder()
    best: str | None = None
    idx = 0
    while idx < len(raw):
        starts = [i for i in (raw.find("{", idx), raw.find("[", idx)) if i != -1]
        if not starts:
            break
        candidate = min(starts)
        try:
            _obj, end_idx = decoder.raw_decode(raw, candidate)
            best = raw[candidate:end_idx]
            idx = end_idx
        except json.JSONDecodeError:
            idx = candidate + 1
    return best if best is not None else raw


def _generate_api(prompt: str, system: str | None, json_mode: bool, llm_cfg: dict, options: dict,
                  images: list | None, phase: str) -> str:
    raw, meta = backends.chat(prompt, system, options, float(llm_cfg["request_timeout_s"]), images=images, phase=phase)
    LAST_META.clear()
    LAST_META.update({**meta, "thinking_chars": len(meta["thinking"]), "response_chars": len(raw)})
    return _extract_final_json(raw) if json_mode else raw


def generate(
    prompt: str,
    system: str | None = None,
    json_mode: bool = False,
    config_key: str = "llm",
    stage: str | None = None,
) -> str:
    cfg = load_config()
    llm_cfg = cfg[config_key]

    options = dict(llm_cfg.get("options", {}))
    if stage is not None:
        stage_temps = llm_cfg.get("stage_temperature", {})
        if stage in stage_temps:
            options["temperature"] = stage_temps[stage]
        stage_ctx = llm_cfg.get("stage_num_ctx", {})
        if stage in stage_ctx:
            options["num_ctx"] = stage_ctx[stage]

    if backends.is_api("text"):
        return _generate_api(prompt, system, json_mode, llm_cfg, options, None, "LLM")

    soft_json = _is_soft_json_model(llm_cfg["model"])
    if soft_json:
        _apply_gemma4_samplers(options)

    payload: dict[str, Any] = {
        "model": llm_cfg["model"],
        "prompt": prompt,
        "stream": False,
        "options": options,
    }
    if system:
        payload["system"] = system
    if json_mode and not soft_json:
        payload["format"] = "json"

    url = f"{llm_cfg['base_url']}/api/generate"

    try:
        response = requests.post(url, json=payload, timeout=llm_cfg["request_timeout_s"])
    except requests.exceptions.ConnectionError:
        hard_stop(
            phase="LLM",
            field=f"{config_key}.base_url",
            value=llm_cfg["base_url"],
            reason="nie udało się połączyć z Ollama — czy serwer jest odpalony?",
        )
    except requests.exceptions.Timeout:
        hard_stop(
            phase="LLM",
            field=f"{config_key}.request_timeout_s",
            value=llm_cfg["request_timeout_s"],
            reason="Ollama nie odpowiedziało w wyznaczonym czasie",
        )

    if response.status_code != 200:
        hard_stop(
            phase="LLM",
            field=f"{config_key}.response.status_code",
            value=response.status_code,
            reason=f"Ollama zwróciło błąd: {response.text[:500]}",
        )

    data = response.json()
    raw = data.get("response", "")
    LAST_META.clear()
    LAST_META.update({"model": llm_cfg["model"], "done_reason": data.get("done_reason"),
                      "eval_count": data.get("eval_count"), "prompt_eval_count": data.get("prompt_eval_count"),
                      "num_ctx": options.get("num_ctx"), "num_predict": options.get("num_predict"),
                      "thinking_chars": len(data.get("thinking") or ""), "response_chars": len(raw or ""),
                      "thinking": data.get("thinking") or ""})
    if json_mode and soft_json:
        return _extract_final_json(raw)
    return raw


def generate_vision(
    prompt: str,
    image_paths: list[str] | list,
    system: str | None = None,
    json_mode: bool = False,
    config_key: str = "llm_vlm",
    stage: str | None = None,
) -> str:
    import base64
    from pathlib import Path

    cfg = load_config()
    llm_cfg = cfg[config_key]

    images_b64: list[str] = []
    for img_path in image_paths:
        p = Path(img_path)
        if not p.exists():
            hard_stop(
                phase="LLM_VLM",
                field="image_paths",
                value=str(p),
                reason="plik obrazu nie istnieje — nie można wysłać do VLM",
            )
        images_b64.append(base64.b64encode(p.read_bytes()).decode("ascii"))

    options = dict(llm_cfg.get("options", {}))
    if stage is not None:
        stage_temps = llm_cfg.get("stage_temperature", {})
        if stage in stage_temps:
            options["temperature"] = stage_temps[stage]
        stage_ctx = llm_cfg.get("stage_num_ctx", {})
        if stage in stage_ctx:
            options["num_ctx"] = stage_ctx[stage]

    if backends.is_api("text"):
        return _generate_api(prompt, system, json_mode, llm_cfg, options, list(image_paths), "LLM_VLM")

    message: dict[str, Any] = {"role": "user", "content": prompt, "images": images_b64}
    messages = [message]
    if system:
        messages = [{"role": "system", "content": system}, message]

    soft_json = _is_soft_json_model(llm_cfg["model"])
    if soft_json:
        _apply_gemma4_samplers(options)

    payload: dict[str, Any] = {
        "model": llm_cfg["model"],
        "messages": messages,
        "stream": False,
        "options": options,
    }
    if json_mode and not soft_json:
        payload["format"] = "json"

    url = f"{llm_cfg['base_url']}/api/chat"

    try:
        response = requests.post(url, json=payload, timeout=llm_cfg["request_timeout_s"])
    except requests.exceptions.ConnectionError:
        hard_stop(
            phase="LLM_VLM",
            field=f"{config_key}.base_url",
            value=llm_cfg["base_url"],
            reason="nie udało się połączyć z Ollama — czy serwer jest odpalony?",
        )
    except requests.exceptions.Timeout:
        hard_stop(
            phase="LLM_VLM",
            field=f"{config_key}.request_timeout_s",
            value=llm_cfg["request_timeout_s"],
            reason="Ollama nie odpowiedziało w wyznaczonym czasie",
        )

    if response.status_code != 200:
        hard_stop(
            phase="LLM_VLM",
            field=f"{config_key}.response.status_code",
            value=response.status_code,
            reason=f"Ollama zwróciło błąd: {response.text[:500]}",
        )

    data = response.json()
    raw = data.get("message", {}).get("content", "")
    if json_mode and soft_json:
        return _extract_final_json(raw)
    return raw


def list_models(base_url: str = "http://localhost:11434") -> list[str]:
    url = f"{base_url}/api/tags"
    try:
        response = requests.get(url, timeout=10)
    except requests.exceptions.ConnectionError:
        return []
    if response.status_code != 200:
        return []
    tags = response.json().get("models", [])
    names = sorted(m.get("name") for m in tags if m.get("name"))
    return names


def check_model_available(config_key: str = "llm") -> bool:
    cfg = load_config()
    llm_cfg = cfg[config_key]
    url = f"{llm_cfg['base_url']}/api/tags"

    try:
        response = requests.get(url, timeout=10)
    except requests.exceptions.ConnectionError:
        return False

    if response.status_code != 200:
        return False

    tags = response.json().get("models", [])
    names = {m.get("name") for m in tags}
    return llm_cfg["model"] in names