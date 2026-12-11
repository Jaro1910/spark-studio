from __future__ import annotations

import gc
from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F
from accelerate import init_empty_weights
from safetensors import safe_open
from safetensors.torch import load_file

from diffusers.loaders.single_file_utils import (
    convert_wan_transformer_to_diffusers,
    convert_wan_vae_to_diffusers,
)
from diffusers import AutoencoderKLWan, WanTransformer3DModel
from transformers import T5Tokenizer, UMT5Config, UMT5EncoderModel


class Fp8Linear(nn.Module):

    def __init__(self, in_features: int, out_features: int, has_bias: bool):
        super().__init__()
        self.register_buffer("weight", torch.empty(out_features, in_features, dtype=torch.float8_e4m3fn))
        self.register_buffer("scale_weight", torch.empty((), dtype=torch.float32))
        self._dtype_anchor = nn.Parameter(torch.empty(0, dtype=torch.bfloat16), requires_grad=False)
        if has_bias:
            self.register_buffer("bias", torch.empty(out_features, dtype=torch.bfloat16))
        else:
            self.bias = None

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        w = self.weight.to(x.dtype) * self.scale_weight.to(x.dtype)
        b = self.bias.to(x.dtype) if self.bias is not None else None
        return F.linear(x, w, b)


def build_wan_expert(path: str | Path, device: str,
                     convert_device: str | None = None) -> WanTransformer3DModel:
    path = Path(path)
    work = convert_device or ("cuda:0" if device == "cpu" else device)

    sd = load_file(str(path), device=work, backend="mmap")
    sd.pop("scaled_fp8", None)

    for k in [k for k in sd if k.endswith(".scale_input")]:
        del sd[k]
    sd = convert_wan_transformer_to_diffusers(sd)
    for k, v in list(sd.items()):
        if v.dtype == torch.float16:
            sd[k] = v.to(torch.bfloat16)

    in_channels = sd["patch_embedding.weight"].shape[1]
    with init_empty_weights():
        model = WanTransformer3DModel(in_channels=in_channels)

    fp8_modules: dict[str, Fp8Linear] = {}
    for name, module in model.named_modules():
        for child_name, child in list(module.named_children()):
            full = f"{name}.{child_name}" if name else child_name
            if isinstance(child, nn.Linear) and f"{full}.scale_weight" in sd:
                new = Fp8Linear(child.in_features, child.out_features, child.bias is not None)
                setattr(module, child_name, new)
                fp8_modules[full] = new

    fp8_prefixes = tuple(f + "." for f in fp8_modules)
    rest = {k: v for k, v in sd.items()
            if not k.startswith(fp8_prefixes) and not k.endswith(".scale_input")}
    missing, unexpected = model.load_state_dict(rest, strict=False, assign=True)

    for full, mod in fp8_modules.items():
        mod.weight = sd[f"{full}.weight"]
        mod.scale_weight = sd[f"{full}.scale_weight"]
        mod._dtype_anchor = nn.Parameter(
            torch.empty(0, dtype=torch.bfloat16, device=work), requires_grad=False)
        if mod.bias is not None:
            mod.bias = sd[f"{full}.bias"]

    leftover = [n for n, p in model.named_parameters() if p.is_meta]
    leftover += [n for n, b in model.named_buffers() if b.is_meta]
    if leftover:
        raise RuntimeError(f"Tensory nieprzypisane (meta): {leftover[:8]}")

    real_missing = [m for m in missing
                    if "_dtype_anchor" not in m and not m.startswith(fp8_prefixes)]
    if real_missing or unexpected:
        raise RuntimeError(
            f"Niedopasowanie kluczy!\n  missing ({len(real_missing)}): {real_missing[:8]}\n"
            f"  unexpected ({len(unexpected)}): {unexpected[:8]}")

    model.eval()
    model.to(device)
    if device == "cpu":
        with torch.cuda.device(work):
            torch.cuda.empty_cache()
    del sd
    gc.collect()
    return model


def build_wan_vae(path: str | Path, device: str) -> AutoencoderKLWan:
    print(f"  wczytywanie VAE {Path(path).name}...")
    sd = load_file(str(path), backend="mmap")
    sd = convert_wan_vae_to_diffusers(sd)
    sd = {k: v.to(torch.float32) for k, v in sd.items()}
    vae = AutoencoderKLWan()
    vae.load_state_dict(sd, strict=True, assign=True)
    return vae.to(device).eval()


UMT5_XXL_CONFIG = dict(
    vocab_size=256384,
    d_model=4096,
    d_kv=64,
    num_heads=64,
    num_layers=24,
    d_ff=10240,
    feed_forward_proj="gated-gelu",
    relative_attention_num_buckets=32,
    relative_attention_max_distance=128,
    dropout_rate=0.0,
    layer_norm_epsilon=1e-6,
    tie_word_embeddings=False,
    is_encoder_decoder=False,
    use_cache=False,
    pad_token_id=0,
    eos_token_id=1,
)


def extract_tokenizer(safetensors_path: str | Path, work_dir: str | Path) -> T5Tokenizer:
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    spiece_path = work_dir / "spiece.model"
    if not spiece_path.exists():
        with safe_open(str(safetensors_path), framework="pt", device="cpu") as f:
            data = f.get_tensor("spiece_model")
        spiece_path.write_bytes(bytes(data.numpy().tobytes()))
    return T5Tokenizer(vocab_file=str(spiece_path), extra_ids=0, legacy=True)


def build_umt5(path: str | Path, device: str) -> UMT5EncoderModel:
    print(f"  wczytywanie UMT5 {Path(path).name} (CPU preprocessing)...")
    sd = load_file(str(path), backend="mmap")
    sd.pop("spiece_model", None)
    sd = {k: v.to(torch.bfloat16) for k, v in sd.items()}
    if "encoder.embed_tokens.weight" not in sd:
        sd["encoder.embed_tokens.weight"] = sd["shared.weight"]

    with init_empty_weights():
        model = UMT5EncoderModel(UMT5Config(**UMT5_XXL_CONFIG))

    missing, unexpected = model.load_state_dict(sd, strict=False, assign=True)
    missing = [m for m in missing if "embed_tokens" not in m]
    if missing or unexpected:
        raise RuntimeError(
            f"Niedopasowanie kluczy UMT5!\n  missing: {missing[:8]}\n  unexpected: {unexpected[:8]}"
        )
    model.tie_weights()
    model.to(device).eval()
    del sd
    gc.collect()
    return model
