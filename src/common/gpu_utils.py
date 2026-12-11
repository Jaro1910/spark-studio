from __future__ import annotations

import gc

import torch


def vram_report(tag: str = "") -> None:
    parts = []
    for i in range(torch.cuda.device_count()):
        alloc = torch.cuda.memory_allocated(i) / 1e9
        reserv = torch.cuda.memory_reserved(i) / 1e9
        total = torch.cuda.get_device_properties(i).total_memory / 1e9
        parts.append(f"cuda:{i} {alloc:.1f}/{reserv:.1f}/{total:.1f}GB (alloc/reserved/total)")
    print(f"[VRAM]{' ' + tag if tag else ''}  " + " | ".join(parts))


def teardown(*objs) -> None:
    for o in objs:
        del o
    gc.collect()
    for i in range(torch.cuda.device_count()):
        with torch.cuda.device(i):
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()


def assert_two_gpus() -> None:
    n = torch.cuda.device_count()
    if n < 2:
        raise RuntimeError(
            f"Wykryto {n} GPU. Pipeline wymaga 2. Sprawdź CUDA_VISIBLE_DEVICES "
            f"i czy obie karty są widoczne w nvidia-smi."
        )
    for i in range(2):
        p = torch.cuda.get_device_properties(i)
        print(f"cuda:{i} = {p.name}, {p.total_memory / 1e9:.0f}GB")
