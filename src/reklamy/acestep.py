from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import requests

from src.common import backends
from src.common.config import load_config


class AceStepError(RuntimeError):
    pass


def _cfg() -> dict:
    return (load_config().get("reklamy_audio") or {}).get("acestep") or {}


def _url() -> str:
    return str(_cfg().get("url") or "http://127.0.0.1:8001").rstrip("/")


def health() -> bool:
    try:
        return requests.get(f"{_url()}/health", timeout=5).ok
    except requests.RequestException:
        return False


LOG_PATH = Path(__file__).resolve().parents[2] / "logs" / "acestep_service.log"


def _log_tail(lines: int = 15) -> str:
    try:
        return "".join(LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines(True)[-lines:])
    except OSError:
        return "(brak logu)"


def ensure_running(log=print) -> subprocess.Popen | None:
    if backends.is_api("audio"):
        return None
    if health():
        return None
    cfg = _cfg()
    if not cfg.get("autostart", True):
        raise AceStepError(f"ACE-Step nie odpowiada ({_url()}) — auto-start wyłączony (reklamy_audio.acestep.autostart)")
    python, workdir = Path(str(cfg.get("python") or "")), Path(str(cfg.get("dir") or ""))
    if not python.is_file():
        raise AceStepError(f"brak interpretera ACE-Step: {python} — popraw reklamy_audio.acestep.python w configu")
    if not (workdir / "acestep" / "api_server.py").is_file():
        raise AceStepError(f"brak acestep/api_server.py w {workdir} — popraw reklamy_audio.acestep.dir w configu")
    u = urlparse(_url())
    cmd = [str(python), "-u", str(Path("acestep") / "api_server.py"), "--host", u.hostname or "127.0.0.1",
           "--port", str(u.port or 8001)]
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    kwargs = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" \
        else {"start_new_session": True}
    log(f"  ACE-Step nie działa — uruchamiam: {' '.join(cmd)} (katalog {workdir}, log {LOG_PATH})")
    with LOG_PATH.open("ab") as out:
        proc = subprocess.Popen(cmd, cwd=str(workdir), stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                close_fds=True, **kwargs)
    deadline = time.time() + float(cfg.get("start_timeout_s", 300))
    while time.time() < deadline:
        if proc.poll() is not None:
            raise AceStepError(f"ACE-Step zakończył się przy starcie (kod {proc.returncode}). Koniec logu:\n{_log_tail()}")
        if health():
            log("  ACE-Step gotowy")
            return proc
        time.sleep(2)
    proc.terminate()
    raise AceStepError(f"ACE-Step nie odpowiedział w {cfg.get('start_timeout_s', 300)} s. Koniec logu:\n{_log_tail()}")


def stop(proc: subprocess.Popen | None, log=print) -> None:
    if proc is None or not _cfg().get("stop_after", True) or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
    log("  ACE-Step zamknięty (zwolnione GPU)")


def release_task(payload: dict) -> str:
    r = requests.post(f"{_url()}/release_task", json=payload, timeout=float(_cfg().get("release_timeout_s", 900)))
    if not r.ok:
        try:
            detail = r.json()
        except ValueError:
            detail = r.text[:800]
        raise AceStepError(f"ACE-Step HTTP {r.status_code}: {detail}")
    data = r.json()
    if data.get("code") != 200:
        raise AceStepError(f"ACE-Step: {data.get('error')}")
    return data["data"]["task_id"]


def query_result(task_id: str) -> dict | None:
    r = requests.post(f"{_url()}/query_result", json={"task_id_list": [task_id]}, timeout=30)
    r.raise_for_status()
    results = r.json().get("data") or []
    result = results[0] if isinstance(results, list) and results else results
    if not isinstance(result, dict) or result.get("status") in (0, "0", None, "queued", "processing", "running"):
        return None
    raw = result.get("result")
    if isinstance(raw, str):
        try:
            result["result"] = json.loads(raw)
        except ValueError:
            pass
    return result


def wait_for_result(task_id: str) -> dict:
    cfg = _cfg()
    deadline = time.time() + float(cfg.get("wait_timeout_s", 1800))
    poll = float(cfg.get("poll_interval_s", 3.0))
    errors, last_log = 0, time.time()
    while time.time() < deadline:
        try:
            result = query_result(task_id)
            errors = 0
        except requests.RequestException as exc:
            errors += 1
            if errors >= 10:
                raise AceStepError(f"ACE-Step: {errors} nieudanych odpytań z rzędu ({exc})") from exc
            time.sleep(poll)
            continue
        if result is not None:
            if result.get("status") in (2, "2", "failed"):
                inner = result.get("result")
                err = result.get("error") or (inner[0].get("error") if isinstance(inner, list) and inner
                                              and isinstance(inner[0], dict) else None)
                raise AceStepError(f"ACE-Step: zadanie nieudane — {err or 'nieznany błąd'}")
            return result
        if time.time() - last_log > 15:
            print(f"  ACE-Step: zadanie {task_id} w toku…", flush=True)
            last_log = time.time()
        time.sleep(poll)
    raise AceStepError(f"ACE-Step: brak wyniku w {cfg.get('wait_timeout_s', 1800)} s (zadanie {task_id})")


def resolve_path(raw: str | None) -> str | None:
    if not raw:
        return None
    s = str(raw).strip().strip('"')
    if "path=" in s:
        q = parse_qs(urlparse(s.replace("\\", "/")).query)
        cand = (q.get("path") or [None])[0]
        return unquote(cand) if cand else unquote(s.split("path=", 1)[1].split("&")[0])
    return s


def audio_path(result: dict) -> str | None:
    inner = result.get("result")
    if isinstance(inner, list):
        for item in inner:
            if isinstance(item, dict):
                p = item.get("file") or item.get("audio_path") or item.get("path")
                if p:
                    return resolve_path(p)
            elif isinstance(item, str) and item:
                return resolve_path(item)
    for key in ("file", "audio_path", "output_path", "file_path", "path"):
        if result.get(key):
            return resolve_path(result[key])
    return None


def generate_instrumental(prompt: str, duration_s: float, seed: int, log=print) -> str:
    if backends.is_api("audio"):
        import tempfile

        from src.common import fal
        result = fal.run(backends.read()["audio"]["music_model"],
                         {"tags": prompt, "lyrics": "[instrumental]", "duration": float(duration_s), "seed": int(seed)},
                         "ACE-Step", log=log)
        url = fal.file_url(result.get("audio"), "ACE-Step", "muzyka")
        suffix = Path(url.split("?")[0]).suffix or ".wav"
        out = Path(tempfile.mkdtemp(prefix="spark-studio-muzyka-")) / f"muzyka_{seed}{suffix}"
        fal.download(url, out, "ACE-Step")
        return str(out)
    cfg = _cfg()
    payload = {
        "task_type": "text2music",
        "prompt": prompt,
        "lyrics": "[Instrumental]",
        "audio_duration": round(float(duration_s), 1),
        "use_random_seed": False,
        "seed": int(seed),
        "guidance_scale": float(cfg.get("guidance_scale", 2.0)),
        "inference_steps": int(cfg.get("inference_steps", 8)),
        "audio_format": str(cfg.get("audio_format", "wav")),
        "thinking": False,
    }
    attempts = int(cfg.get("release_attempts", 2))
    task_id, last = None, None
    for n in range(1, attempts + 1):
        try:
            task_id = release_task(payload)
            break
        except (requests.RequestException, AceStepError) as exc:
            last = exc
            log(f"  ACE-Step: zlecenie {n}/{attempts} nieudane ({exc})")
            if n < attempts:
                log("  ACE-Step prawdopodobnie ładuje modele — czekam 60 s")
                time.sleep(60)
    if task_id is None:
        raise AceStepError(f"ACE-Step nie przyjął zadania: {last}")
    log(f"  ACE-Step: zadanie {task_id}, {payload['audio_duration']} s, seed {seed}")
    path = audio_path(wait_for_result(task_id))
    if not path:
        raise AceStepError("ACE-Step: w wyniku nie ma ścieżki pliku")
    return path
