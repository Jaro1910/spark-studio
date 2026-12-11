from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import requests

from src.common.config import load_config
from src.common.errors import hard_stop


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex((host, port)) == 0


def pid_on_port(port: int) -> int | None:
    if os.name == "nt":
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
        for line in out.splitlines():
            parts = line.split()
            if (len(parts) >= 5 and parts[1].endswith(f":{port}")
                    and parts[2] in ("0.0.0.0:0", "[::]:0") and parts[-1].isdigit()):
                return int(parts[-1])
        return None
    inode = None
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            cols = row.split()
            if len(cols) > 9 and cols[3] == "0A" and int(cols[1].rsplit(":", 1)[1], 16) == port:
                inode = cols[9]
                break
        if inode:
            break
    if not inode:
        return None
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                if os.readlink(fd) == f"socket:[{inode}]":
                    return int(proc.name)
        except OSError:
            continue
    return None


def stop_port(port: int, tag: str) -> bool:
    pid = pid_on_port(port)
    if not pid:
        return False
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        subprocess.run(["kill", str(pid)], capture_output=True)
    for _ in range(30):
        if not port_open(port):
            break
        time.sleep(1)
    print(f"{tag} zatrzymano proces na porcie {port} (PID {pid})", flush=True)
    return True


def free_vram(tag: str) -> None:
    from src.reels.r5_motion import zwolnij_ollame
    cfg = load_config()
    zwolnij_ollame(cfg.get("ads_llm", {}).get("base_url", "http://localhost:11434"), tag=tag)
    qwen_port = int((cfg.get("ads_frames") or {}).get("qwen_port", 8010))
    if port_open(qwen_port):
        stop_port(qwen_port, tag + " Qwen:")


def _music_cfg() -> dict:
    cfg = load_config().get("ads_music") or {}
    if not cfg.get("acestep_dir"):
        hard_stop("K7", "ads_music.acestep_dir", None, "brak ścieżki do repo ACE-Step w configu")
    return cfg


def _url(cfg: dict) -> str:
    return f"http://127.0.0.1:{int(cfg.get('port', 8001))}"


def acestep_healthy(cfg: dict) -> bool:
    try:
        return requests.get(f"{_url(cfg)}/health", timeout=3).ok
    except requests.RequestException:
        return False


def acestep_start(tag: str) -> bool:
    cfg = _music_cfg()
    if acestep_healthy(cfg):
        print(f"{tag} ACE-Step już działa ({_url(cfg)}) — używam istniejącego", flush=True)
        return False
    repo = Path(cfg["acestep_dir"])
    python = repo / cfg.get("python", "venv_acestep/Scripts/python.exe")
    script = repo / cfg.get("script", "acestep/api_server.py")
    for p, what in ((python, "interpreter venv ACE-Step"), (script, "api_server.py")):
        if not p.is_file():
            hard_stop("K7", "ads_music.acestep_dir", str(p), f"brak pliku: {what}")
    from src.reklamy.episodes import ads_root
    log_path = ads_root() / "_services" / "acestep.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    with open(log_path, "ab") as log:
        proc = subprocess.Popen([str(python), "-u", str(script), "--host", "127.0.0.1",
                                 "--port", str(int(cfg.get("port", 8001)))],
                                cwd=str(repo), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                close_fds=True, **kwargs)
    print(f"{tag} uruchamiam ACE-Step (PID {proc.pid}), log: {log_path}", flush=True)
    deadline = time.time() + float(cfg.get("start_timeout_s", 300))
    while time.time() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
            hard_stop("K7", "ACE-Step", proc.returncode, f"serwer zakończył się przy starcie. Koniec logu:\n{tail}")
        if acestep_healthy(cfg):
            print(f"{tag} ACE-Step gotowy", flush=True)
            return True
        time.sleep(3)
    hard_stop("K7", "ACE-Step", None, f"serwer nie odpowiedział w {cfg.get('start_timeout_s', 300)} s — zobacz {log_path}")
    return True


def acestep_stop(tag: str) -> None:
    stop_port(int(_music_cfg().get("port", 8001)), tag + " ACE-Step:")


def _resolve_audio(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = str(raw).strip().strip('"')
    if "path=" in raw:
        q = parse_qs(urlparse(raw.replace("\\", "/")).query)
        cand = (q.get("path") or [None])[0]
        return unquote(cand) if cand else unquote(raw.split("path=", 1)[1].split("&")[0])
    return raw


def acestep_text2music(payload: dict, tag: str) -> str:
    cfg = _music_cfg()
    url = _url(cfg)
    task_id = None
    for attempt in (1, 2):
        try:
            r = requests.post(f"{url}/release_task", json=payload, timeout=900)
            if not r.ok:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:500]}")
            data = r.json()
            if data.get("code") != 200:
                raise RuntimeError(f"ACE-Step: {data.get('error')}")
            task_id = data["data"]["task_id"]
            break
        except (requests.RequestException, RuntimeError, KeyError, ValueError) as exc:
            print(f"{tag} ACE-Step release — próba {attempt}/2 nieudana: {exc}", flush=True)
            if attempt == 1:
                time.sleep(60)
    if not task_id:
        hard_stop("K7", "ACE-Step", None, "serwer nie przyjął zadania muzyki")
    deadline = time.time() + float(cfg.get("task_timeout_s", 1800))
    errors = 0
    while time.time() < deadline:
        try:
            r = requests.post(f"{url}/query_result", json={"task_id_list": [task_id]}, timeout=30)
            r.raise_for_status()
            items = r.json().get("data") or []
            errors = 0
        except (requests.RequestException, ValueError):
            errors += 1
            if errors >= 10:
                hard_stop("K7", "ACE-Step", task_id, "10 nieudanych odpytań z rzędu")
            time.sleep(3)
            continue
        item = items[0] if isinstance(items, list) and items else items
        status = item.get("status") if isinstance(item, dict) else None
        if status in (0, "0", None, "queued", "processing", "running"):
            time.sleep(3)
            continue
        result = item.get("result")
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                pass
        if status in (2, "2", "failed"):
            hard_stop("K7", "ACE-Step", task_id, f"generacja nieudana: {item.get('error') or result}")
        raw = None
        if isinstance(result, list):
            for it in result:
                if isinstance(it, dict):
                    raw = it.get("file") or it.get("audio_path") or it.get("path")
                elif isinstance(it, str):
                    raw = it
                if raw:
                    break
        path = _resolve_audio(raw)
        if not path or not Path(path).is_file():
            hard_stop("K7", "ACE-Step", raw, "wynik bez pliku audio na dysku")
        return path
    hard_stop("K7", "ACE-Step", task_id, "przekroczony czas oczekiwania na muzykę")
    return ""
