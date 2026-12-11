from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


class WorkerError(RuntimeError):
    pass


class GpuWorker:
    def __init__(self, name: str, python: str, script: Path, args: list[str], device: str, env: dict | None = None):
        self.name, self.python, self.script, self.args = name, Path(python), Path(script), list(args)
        self.device, self.env = str(device).replace("cuda:", ""), env or {}
        self.proc: subprocess.Popen | None = None
        self.info: dict = {}

    def start(self) -> "GpuWorker":
        if not self.python.is_file():
            raise WorkerError(f"brak środowiska {self.name}: {self.python}")
        env = dict(os.environ, CUDA_DEVICE_ORDER="PCI_BUS_ID", CUDA_VISIBLE_DEVICES=self.device,
                   HF_HUB_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", **self.env)
        env.pop("PYTHONPATH", None)
        print(f"[{self.name}] ładowanie modelu na karcie {self.device}...", flush=True)
        self.proc = subprocess.Popen([str(self.python), "-u", str(self.script), *self.args],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
        self.info = self._reply()
        if self.info.get("blad"):
            self.close()
            raise WorkerError(f"{self.name}: {self.info['blad']}")
        print(f"[{self.name}] model załadowany", flush=True)
        return self

    def _reply(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            code = self.proc.wait()
            self.proc = None
            raise WorkerError(f"proces {self.name} zakończył się (kod {code}) — szczegóły wyżej w logu")
        return json.loads(line)

    def call(self, **job) -> dict:
        self.proc.stdin.write(json.dumps(job, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        reply = self._reply()
        if not reply.get("ok"):
            raise WorkerError(f"{self.name}: {reply.get('blad')}")
        return reply

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=30)
            except (subprocess.TimeoutExpired, OSError):
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def __enter__(self) -> "GpuWorker":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()
