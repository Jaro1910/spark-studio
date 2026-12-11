from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from pathlib import Path

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import hard_stop

KEY = "film_strata"


def config() -> dict:
    return load_config()[KEY]


def health() -> dict | None:
    try:
        r = requests.get(f"{config()['base_url']}/health", timeout=5)
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def _check_model(h: dict, phase: str) -> None:
    want = str(config().get("model") or "").strip()
    if want and str(h.get("model") or "") != want:
        hard_stop(phase, "Strata", h.get("model"),
                  f"na {config()['base_url']} działa Strata z innym modelem niż film_strata.model ({want}) — zamknij ją "
                  f"albo zmień konfigurację")


def _tail(path: Path, lines: int = 15) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def start(phase: str) -> subprocess.Popen | None:
    cfg = config()
    h = health()
    if h:
        _check_model(h, phase)
        print(f"[{phase}] Strata już działa ({h.get('model')}) — używam jej i nie zamknę po fazie", flush=True)
        _wait_loaded(None, phase)
        return None
    launcher = Path(str(cfg["launcher"])).expanduser()
    if not launcher.is_file():
        hard_stop(phase, "film_strata.launcher", str(launcher), "nie ma takiego skryptu startowego Straty")
    log_path = Path(str(cfg["log"])).expanduser()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[{phase}] uruchamiam Stratę: {launcher} (log: {log_path})", flush=True)
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(["bash", str(launcher)], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True, env=dict(os.environ, BROWSER="true"))
    try:
        _wait_loaded(proc, phase)
    except BaseException:
        stop(proc, phase)
        raise
    return proc


def _wait_loaded(proc: subprocess.Popen | None, phase: str) -> None:
    cfg = config()
    deadline = time.time() + float(cfg["start_timeout_s"])
    log_path = Path(str(cfg["log"])).expanduser()
    while time.time() < deadline:
        h = health()
        if h and h.get("loaded"):
            _check_model(h, phase)
            print(f"[{phase}] Strata gotowa: {h.get('model')}, kontekst {h.get('max_context')}, "
                  f"obrazy: {'tak' if h.get('images') else 'nie'}", flush=True)
            return
        if proc is not None and proc.poll() is not None:
            hard_stop(phase, "Strata", proc.returncode, f"Strata zakończyła się przy starcie — koniec logu {log_path}:\n{_tail(log_path)}")
        time.sleep(3)
    hard_stop(phase, "film_strata.start_timeout_s", cfg["start_timeout_s"],
              f"Strata nie załadowała modelu w wyznaczonym czasie — koniec logu {log_path}:\n{_tail(log_path)}")


def stop(proc: subprocess.Popen | None, phase: str) -> None:
    if proc is None or proc.poll() is not None:
        return
    print(f"[{phase}] zamykam Stratę", flush=True)
    for sig, wait in ((signal.SIGTERM, 60), (signal.SIGKILL, 10)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


@contextlib.contextmanager
def session(phase: str):
    if backends.is_api("text"):
        yield
        return
    proc = start(phase)
    try:
        yield
    finally:
        stop(proc, phase)


def chat(prompt: str, system: str | None, options: dict, timeout_s: float, images: list | None = None,
         phase: str = "LLM") -> tuple[str, dict]:
    if backends.is_api("text"):
        return backends.chat(prompt, system, options, timeout_s, images=images, phase=phase)
    cfg = config()
    content = backends.message_content(prompt, images, phase)
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    payload = {"messages": messages, "stream": False, "max_tokens": int(options["num_predict"]),
               "temperature": float(options.get("temperature", 0.6))}
    if str(cfg.get("model") or "").strip():
        payload["model"] = cfg["model"]
    if options.get("seed") is not None:
        payload["seed"] = int(options["seed"])
    try:
        r = requests.post(f"{cfg['base_url']}/v1/chat/completions", json=payload, timeout=timeout_s)
    except requests.exceptions.ConnectionError:
        hard_stop(phase, "film_strata.base_url", cfg["base_url"], "brak połączenia ze Stratą — przerwała pracę? (log: "
                                                                 f"{cfg['log']})")
    except requests.exceptions.Timeout:
        hard_stop(phase, "request_timeout_s", timeout_s, "Strata nie odpowiedziała w wyznaczonym czasie")
    if r.status_code != 200:
        hard_stop(phase, "Strata", r.status_code, f"Strata zwróciła błąd: {r.text[:500]}")
    data = r.json()
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    usage = data.get("usage") or {}
    meta = {"model": data.get("model"), "done_reason": choice.get("finish_reason"),
            "eval_count": usage.get("completion_tokens"), "prompt_eval_count": usage.get("prompt_tokens"),
            "num_ctx": options.get("num_ctx"), "num_predict": options.get("num_predict"),
            "thinking": msg.get("reasoning_content") or ""}
    return msg.get("content") or "", meta
