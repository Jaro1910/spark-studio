from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import hard_stop


def _ollama_url() -> str:
    return load_config()["ads_llm"].get("base_url", "http://localhost:11434").rstrip("/")


def free_ollama(tag: str) -> None:
    url = _ollama_url()
    try:
        loaded = requests.get(f"{url}/api/ps", timeout=10).json().get("models") or []
    except (requests.RequestException, ValueError):
        return
    for m in loaded:
        name = m.get("name") or m.get("model")
        try:
            requests.post(f"{url}/api/generate", json={"model": name, "keep_alive": 0}, timeout=60)
            print(f"{tag} Ollama: wyładowano {name}", flush=True)
        except requests.RequestException:
            pass
    for _ in range(30):
        try:
            if not requests.get(f"{url}/api/ps", timeout=5).json().get("models"):
                return
        except (requests.RequestException, ValueError):
            return
        time.sleep(1)


def qwen():
    if backends.is_api("image"):
        from src.common import api_image
        return api_image
    service_dir = load_config()["paths"].get("qwen_service_dir")
    if not service_dir or not (Path(service_dir) / "qwen_client.py").is_file():
        hard_stop("ADS", "paths.qwen_service_dir", service_dir,
                  "brak qwen_client.py w katalogu usługi Qwen-Image 2.1 (config: paths.qwen_service_dir)")
    if service_dir not in sys.path:
        sys.path.insert(0, service_dir)
    import qwen_client
    return qwen_client


def _qwen_port() -> int:
    return int((load_config().get("ads_frames") or {}).get("qwen_port", 8010))


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _pid_on_port(port: int) -> int | None:
    if os.name != "nt":
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"], capture_output=True, text=True).stdout
        return int(out.split()[0]) if out.strip() else None
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[2] in ("0.0.0.0:0", "[::]:0") \
                and parts[-1].isdigit():
            return int(parts[-1])
    return None


def stop_qwen(tag: str) -> None:
    port = _qwen_port()
    if not _port_open(port):
        return
    pid = _pid_on_port(port)
    if not pid:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        subprocess.run(["kill", str(pid)], capture_output=True)
    for _ in range(30):
        if not _port_open(port):
            break
        time.sleep(1)
    print(f"{tag} Qwen: zatrzymano usługę (PID {pid}), GPU wolne", flush=True)
