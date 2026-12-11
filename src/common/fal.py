from __future__ import annotations

import base64
import mimetypes
import time
from pathlib import Path

import requests

from src.common import backends
from src.common.errors import hard_stop

QUEUE = "https://queue.fal.run"
POLL_S = 3


def _headers(phase: str) -> dict:
    key = backends.read()["media"]["api_key"]
    if not key:
        hard_stop(phase, "ustawienia modeli", None, "brak klucza fal.ai — wpisz go w oknie „Modele” w górnym pasku")
    return {"Authorization": f"Key {key}", "Content-Type": "application/json"}


def data_uri(path: Path | str, phase: str) -> str:
    p = Path(path)
    if not p.is_file():
        hard_stop(phase, "plik", str(p), "plik wejściowy dla API nie istnieje")
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode('ascii')}"


def _http(method: str, url: str, phase: str, **kw) -> requests.Response:
    last = ""
    for _ in range(4):
        try:
            r = requests.request(method, url, timeout=kw.pop("timeout", 120), **kw)
        except requests.RequestException as exc:
            last = str(exc)
            time.sleep(5)
            continue
        if r.status_code >= 500:
            last = f"HTTP {r.status_code}: {r.text[:300]}"
            time.sleep(5)
            continue
        return r
    hard_stop(phase, "fal.ai", url, f"brak połączenia z fal.ai: {last}")


def run(model: str, payload: dict, phase: str, timeout_s: float = 1800, log=print) -> dict:
    headers = _headers(phase)
    r = _http("POST", f"{QUEUE}/{model}", phase, headers=headers, json=payload)
    if r.status_code not in (200, 201, 202):
        hard_stop(phase, "fal.ai", r.status_code, f"fal.ai odrzuciło zlecenie ({model}): {r.text[:600]}")
    job = r.json()
    status_url, response_url = job.get("status_url"), job.get("response_url")
    if not status_url or not response_url:
        hard_stop(phase, "fal.ai", str(job)[:300], "odpowiedź fal.ai nie zawiera adresów status_url / response_url")
    started = last_log = time.time()
    while time.time() - started < timeout_s:
        s = _http("GET", status_url, phase, headers=headers)
        if s.status_code not in (200, 202):
            hard_stop(phase, "fal.ai", s.status_code, f"odpytanie o stan zadania nie powiodło się: {s.text[:400]}")
        state = s.json()
        if state.get("status") == "COMPLETED":
            if state.get("error"):
                hard_stop(phase, "fal.ai", state.get("error_type"), f"{model}: {str(state['error'])[:600]}")
            res = _http("GET", response_url, phase, headers=headers)
            if res.status_code != 200:
                hard_stop(phase, "fal.ai", res.status_code, f"{model} nie oddał wyniku: {res.text[:600]}")
            return res.json()
        if state.get("status") not in ("IN_QUEUE", "IN_PROGRESS"):
            hard_stop(phase, "fal.ai", state.get("status"), f"{model}: zadanie nie powiodło się: {s.text[:400]}")
        if time.time() - last_log >= 60:
            last_log = time.time()
            log(f"[{phase}] fal.ai {model}: {state.get('status')} ({(time.time() - started) / 60:.1f} min)", flush=True)
        time.sleep(POLL_S)
    hard_stop(phase, "fal.ai", timeout_s, f"{model}: przekroczono czas oczekiwania na wynik")


def file_url(value, phase: str, what: str) -> str:
    url = value.get("url") if isinstance(value, dict) else value
    if not isinstance(url, str) or not url.startswith("http"):
        hard_stop(phase, "fal.ai", str(value)[:300], f"wynik nie zawiera adresu pliku ({what})")
    return url


def download(url: str, out: Path | str, phase: str) -> None:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    r = _http("GET", url, phase, timeout=600, stream=True)
    if r.status_code != 200:
        hard_stop(phase, "fal.ai", r.status_code, f"nie udało się pobrać wyniku: {url}")
    tmp = out.with_name(out.name + ".part")
    with tmp.open("wb") as f:
        for chunk in r.iter_content(chunk_size=1 << 20):
            f.write(chunk)
    tmp.replace(out)


def download_audio(url: str, out: Path | str, phase: str) -> None:
    import subprocess

    out = Path(out)
    suffix = Path(url.split("?")[0]).suffix.lower() or ".bin"
    if suffix == out.suffix.lower():
        return download(url, out, phase)
    tmp = out.with_name(out.stem + ".pobrane" + suffix)
    download(url, tmp, phase)
    from src.film.media import ffmpeg_exe
    codec = ["-c:a", "pcm_s16le"] if out.suffix.lower() == ".wav" else []
    res = subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(tmp), *codec, str(out)],
                         capture_output=True, text=True)
    tmp.unlink(missing_ok=True)
    if res.returncode != 0:
        hard_stop(phase, "ffmpeg", url, f"nie udało się zapisać pobranego dźwięku: {res.stderr[-300:]}")


class ApiWorker:

    def __init__(self, name: str, fn):
        self.name, self.fn, self.info = name, fn, {}

    def start(self) -> "ApiWorker":
        print(f"[{self.name}] przez API (fal.ai) — bez ładowania modelu na karcie", flush=True)
        return self

    def call(self, **job) -> dict:
        from src.common.errors import PipelineStopError
        from src.common.gpu_worker import WorkerError
        try:
            return self.fn(**job) or {"ok": True}
        except PipelineStopError as exc:
            raise WorkerError(f"{self.name}: {exc.report.reason}") from exc

    def close(self) -> None:
        pass

    def __enter__(self) -> "ApiWorker":
        return self.start()

    def __exit__(self, *exc) -> None:
        pass
