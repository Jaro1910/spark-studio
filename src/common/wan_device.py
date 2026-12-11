from __future__ import annotations

import gc
from typing import Any

import torch


def _move(obj: Any, device: torch.device) -> Any:
    if torch.is_tensor(obj):
        return obj.to(device, non_blocking=True)
    if isinstance(obj, (list, tuple)):
        return type(obj)(_move(x, device) for x in obj)
    if isinstance(obj, dict):
        return {k: _move(v, device) for k, v in obj.items()}
    return obj


class DeviceProxy(torch.nn.Module):

    def __init__(self, module: torch.nn.Module, device: str, home_device: str):
        super().__init__()
        object.__setattr__(self, "_wrapped", module)
        object.__setattr__(self, "_dev", torch.device(device))
        object.__setattr__(self, "_home", torch.device(home_device))

    def forward(self, *args, **kwargs):
        args = _move(args, self._dev)
        kwargs = _move(kwargs, self._dev)
        out = self._wrapped(*args, **kwargs)
        return _move(out, self._home)

    def __getattr__(self, name: str):
        try:
            return super().__getattr__(name)
        except AttributeError:
            return getattr(object.__getattribute__(self, "_wrapped"), name)

    @property
    def device(self) -> torch.device:
        return self._home

    @property
    def dtype(self) -> torch.dtype:
        return self._wrapped.dtype

    def to(self, *args, **kwargs):
        return self


class GpuSlot:

    def __init__(self, device: str):
        self.device = torch.device(device)
        self.owner = None


class SwapProxy(torch.nn.Module):

    def __init__(self, module: torch.nn.Module, slot: GpuSlot):
        super().__init__()
        object.__setattr__(self, "_wrapped", module)
        object.__setattr__(self, "_slot", slot)

    def _claim_slot(self) -> None:
        slot = self._slot
        if slot.owner is self:
            return
        if slot.owner is not None:
            slot.owner._wrapped.to("cpu")
            slot.owner = None
            gc.collect()
            with torch.cuda.device(slot.device):
                torch.cuda.empty_cache()
        self._wrapped.to(slot.device)
        slot.owner = self

    def forward(self, *args, **kwargs):
        self._claim_slot()
        args = _move(args, self._slot.device)
        kwargs = _move(kwargs, self._slot.device)
        return self._wrapped(*args, **kwargs)

    def __getattr__(self, name: str):
        try:
            return super().__getattr__(name)
        except AttributeError:
            return getattr(object.__getattribute__(self, "_wrapped"), name)

    @property
    def device(self) -> torch.device:
        return self._slot.device

    @property
    def dtype(self) -> torch.dtype:
        return self._wrapped.dtype

    def to(self, *args, **kwargs):
        return self
