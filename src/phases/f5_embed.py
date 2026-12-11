from __future__ import annotations

import argparse
import gc
import json
import sys
from pathlib import Path

import torch
from accelerate import init_empty_weights
from safetensors import safe_open
from safetensors.torch import load_file
from transformers import T5Tokenizer, UMT5Config, UMT5EncoderModel

from src.common.errors import PipelineStopError, hard_stop
from src.common.config import load_config
from src.common.project_paths import existing_podcast_paths


MAX_LEN = 512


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


def extract_tokenizer(safetensors_path: str | Path, work_dir: str | Path = None) -> T5Tokenizer:
    from safetensors import safe_open
    
    if work_dir is None:
        work_dir = Path("/tmp") if sys.platform != "win32" else Path.home() / ".cache" / "spark-studio"
    
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    
    spiece_path = work_dir / "spiece.model"
    if not spiece_path.exists():
        print(f"  wyciągam tokenizer z safetensors...")
        with safe_open(str(safetensors_path), framework="pt", device="cpu") as f:
            data = f.get_tensor("spiece_model")
        spiece_path.write_bytes(bytes(data.numpy().tobytes()))
        print(f"  ✓ tokenizer wyciągnięty -> {spiece_path} ({spiece_path.stat().st_size} B)")
    return T5Tokenizer(vocab_file=str(spiece_path), extra_ids=0, legacy=True)


def build_umt5(path: str | Path, device: str) -> UMT5EncoderModel:
    print(f"  wczytywanie UMT5 z {Path(path).name} (CPU preprocessing)...")
    sd = load_file(str(path))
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
    print(f"  ✓ model załadowany na {device}")
    return model


def embed_prompts(prompts: list[str], model: UMT5EncoderModel, tokenizer: T5Tokenizer, device: str) -> list[torch.Tensor]:
    embeddings = []
    for prompt in prompts:
        inputs = tokenizer(
            prompt,
            padding="max_length",
            truncation=True,
            max_length=MAX_LEN,
            return_tensors="pt",
            add_special_tokens=True,
            return_attention_mask=True,
        )
        ids = inputs.input_ids.to(device)
        mask = inputs.attention_mask.to(device)

        with torch.no_grad():
            hidden = model(ids, mask).last_hidden_state

        seq_len = int(mask.sum())
        hidden = hidden[:, :seq_len]
        pad = torch.zeros(
            1, MAX_LEN - seq_len, hidden.shape[-1],
            dtype=hidden.dtype, device=device,
        )
        embedding = torch.cat([hidden, pad], dim=1).cpu()
        embeddings.append(embedding)

    return embeddings


def run_f5(podcast_id: str, only_missing: bool = False) -> None:
    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    
    if not paths.scenario_json.exists():
        hard_stop(
            phase="F5",
            field="scenario/scenario.json",
            value=str(paths.scenario_json),
            reason="plik nie istnieje — czy F4 zakończyło się poprawnie?",
        )
    
    with paths.scenario_json.open("r", encoding="utf-8") as f:
        scenario = json.load(f)
    
    turns = scenario.get("turns", [])
    if not turns:
        hard_stop(
            phase="F5",
            field="scenario.turns",
            value="[]",
            reason="brak tur w scenario.json",
        )
    
    for turn_index, turn in enumerate(turns, start=1):
        if "motion_prompts" not in turn:
            hard_stop(
                phase="F5",
                field=f"turns[{turn_index-1}].motion_prompts",
                value="missing",
                reason=f"tura {turn_index} nie ma motion_prompts — czy F4 zakończyło się poprawnie?",
            )

    paths.embeds_dir.mkdir(parents=True, exist_ok=True)

    text_embed_cfg = cfg["text_embed"]
    device = text_embed_cfg["device"]
    model_path = text_embed_cfg.get("model_path")

    model = None
    tokenizer = None

    def _ensure_model_loaded() -> None:
        nonlocal model, tokenizer
        if model is not None:
            return
        if not model_path:
            hard_stop(
                phase="F5",
                field="config.text_embed.model_path",
                value="missing",
                reason="brak ścieżki do modelu umT5-xxl w konfiguracji. Dodaj text_embed.model_path w pipeline_config.yaml",
            )
        mp = Path(model_path)
        if not mp.exists():
            hard_stop(
                phase="F5",
                field="text_embed.model_path",
                value=str(mp),
                reason=f"plik modelu nie istnieje: {mp}",
            )
        print(f"[F5] Ładowanie umT5-xxl na {device} z lokalnego pliku...")
        try:
            tokenizer = extract_tokenizer(mp)
            model = build_umt5(mp, device)
        except Exception as exc:
            hard_stop(
                phase="F5",
                field="text_embed.model_path",
                value=str(mp),
                reason=f"nie udało się załadować modelu umT5-xxl: {exc}",
            )

    total_embeddings_saved = 0
    total_skipped = 0

    for turn_index, turn in enumerate(turns, start=1):
        speaker = turn["speaker"]
        motion_prompts = turn.get("motion_prompts", [])
        
        if not motion_prompts:
            print(f"[F5] tura {turn_index}{speaker}: brak motion promptów, pominaję")
            continue

        if only_missing:
            pending = [
                (i, frag) for i, frag in enumerate(motion_prompts)
                if not (paths.embeds_dir / f"{turn_index}{speaker}_{i}.pt").exists()
            ]
            n_skip_here = len(motion_prompts) - len(pending)
            total_skipped += n_skip_here
            if not pending:
                if n_skip_here:
                    print(f"[F5] tura {turn_index}{speaker}: wszystkie {n_skip_here} "
                          f"embeddingi już istnieją, pomijam")
                continue
            fragment_indices = [i for i, _ in pending]
            prompt_texts = [frag["prompt"] for _, frag in pending]
            print(f"[F5] tura {turn_index}{speaker}: enkodowanie {len(prompt_texts)} "
                  f"brakujących fragmentów (z {len(motion_prompts)}, "
                  f"{n_skip_here} już istnieje)...")
        else:
            fragment_indices = list(range(len(motion_prompts)))
            prompt_texts = [frag["prompt"] for frag in motion_prompts]
            print(f"[F5] tura {turn_index}{speaker}: enkodowanie {len(prompt_texts)} fragmentów...")

        _ensure_model_loaded()
        embeddings = embed_prompts(prompt_texts, model, tokenizer, device)

        for fragment_index, embedding in zip(fragment_indices, embeddings):
            embed_filename = f"{turn_index}{speaker}_{fragment_index}.pt"
            embed_path = paths.embeds_dir / embed_filename
            torch.save(embedding, embed_path)
            total_embeddings_saved += 1

    skip_msg = f", pominięto {total_skipped} już istniejących" if only_missing else ""
    print(f"[F5] Wypisane {total_embeddings_saved} embeddingów do embeds/{skip_msg}")

    if model is not None:
        del model
        torch.cuda.empty_cache()
        print("[F5] Model wypisany z VRAM, cuda cache wyczyszczony.")
    else:
        print("[F5] Model nie był potrzebny (wszystkie embeddingi już istniały).")


STATIC_DEFAULT_SUFFIX = (
    "Every element already described above holds its stated state; every "
    "other element of the scene stays completely motionless throughout "
    "the clip; the scene keeps exactly the elements visible in the first "
    "frame, locked composition."
)


def _with_static_default(motion_prompt: str) -> str:
    base = motion_prompt.strip().rstrip(".")
    return f"{base}. {STATIC_DEFAULT_SUFFIX}"


def run_f5n(podcast_id: str, only_missing: bool = False) -> None:
    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()

    if not paths.scenes_json.exists():
        hard_stop(
            phase="F5n",
            field="scenario/scenes.json",
            value=str(paths.scenes_json),
            reason="plik nie istnieje — czy F4-motion zakończyło się poprawnie?",
        )

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)

    scenes = data.get("scenes", [])
    if not scenes:
        hard_stop(phase="F5n", field="scenes_json.scenes", value="[]", reason="brak scen")

    for scene in scenes:
        subscenes = scene.get("subscenes")
        if not subscenes:
            hard_stop(
                phase="F5n",
                field=f"scenes[{scene['scene_index']}].subscenes",
                value="missing",
                reason="scena nie ma pod-fragmentów — czy F4-split zakończyło się poprawnie?",
            )
        for subscene in subscenes:
            if not subscene.get("motion_prompt"):
                hard_stop(
                    phase="F5n",
                    field=f"scenes[{scene['scene_index']}].subscenes[{subscene['subscene_index']}].motion_prompt",
                    value="missing",
                    reason="pod-fragment nie ma motion_prompt — czy F4-motion zakończyło się poprawnie?",
                )

    paths.embeds_dir.mkdir(parents=True, exist_ok=True)

    text_embed_cfg = cfg["text_embed"]
    device = text_embed_cfg["device"]
    model_path = text_embed_cfg.get("model_path")

    model = None
    tokenizer = None

    def _ensure_model_loaded() -> None:
        nonlocal model, tokenizer
        if model is not None:
            return
        if not model_path:
            hard_stop(
                phase="F5n",
                field="config.text_embed.model_path",
                value="missing",
                reason="brak ścieżki do modelu umT5-xxl w konfiguracji.",
            )
        mp = Path(model_path)
        if not mp.exists():
            hard_stop(
                phase="F5n",
                field="text_embed.model_path",
                value=str(mp),
                reason=f"plik modelu nie istnieje: {mp}",
            )
        print(f"[F5n] Ładowanie umT5-xxl na {device} z lokalnego pliku...")
        try:
            tokenizer = extract_tokenizer(mp)
            model = build_umt5(mp, device)
        except Exception as exc:
            hard_stop(
                phase="F5n",
                field="text_embed.model_path",
                value=str(mp),
                reason=f"nie udało się załadować modelu umT5-xxl: {exc}",
            )

    total_embeddings_saved = 0
    total_skipped = 0

    for scene in scenes:
        idx = scene["scene_index"]
        subscenes = scene["subscenes"]

        if only_missing:
            pending = [
                sub for sub in subscenes
                if not paths.scene_embed_pt(idx, sub["subscene_index"]).exists()
            ]
            n_skip_here = len(subscenes) - len(pending)
            total_skipped += n_skip_here
            if not pending:
                if n_skip_here:
                    print(f"[F5n] scena {idx}: wszystkie {n_skip_here} embeddingi już istnieją, pomijam")
                continue
            subscene_indices = [sub["subscene_index"] for sub in pending]
            prompt_texts = [_with_static_default(sub["motion_prompt"]) for sub in pending]
            print(f"[F5n] scena {idx}: enkodowanie {len(prompt_texts)} brakujących "
                  f"pod-fragmentów (z {len(subscenes)}, {n_skip_here} już istnieje)...")
        else:
            subscene_indices = [sub["subscene_index"] for sub in subscenes]
            prompt_texts = [_with_static_default(sub["motion_prompt"]) for sub in subscenes]
            print(f"[F5n] scena {idx}: enkodowanie {len(prompt_texts)} pod-fragmentów...")

        _ensure_model_loaded()
        embeddings = embed_prompts(prompt_texts, model, tokenizer, device)

        for subscene_index, embedding in zip(subscene_indices, embeddings):
            embed_path = paths.scene_embed_pt(idx, subscene_index)
            torch.save(embedding, embed_path)
            total_embeddings_saved += 1

    skip_msg = f", pominięto {total_skipped} już istniejących" if only_missing else ""
    print(f"[F5n] Wypisane {total_embeddings_saved} embeddingów do embeds/{skip_msg}")

    if model is not None:
        del model
        torch.cuda.empty_cache()
        print("[F5n] Model wypisany z VRAM, cuda cache wyczyszczony.")
    else:
        print("[F5n] Model nie był potrzebny (wszystkie embeddingi już istniały).")


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    else:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, AttributeError):
            pass

    parser = argparse.ArgumentParser(description="F5 — Embed (umT5-xxl)")
    parser.add_argument("podcast_id")
    parser.add_argument("--only-missing", action="store_true",
                        help="przelicz TYLKO fragmenty, których embeds/*.pt jeszcze "
                             "nie istnieje — reszta pominięta (workflow edycji "
                             "jednego klipu razem z F6 --resume)")
    parser.add_argument("--mode", choices=["dialog", "narration"], default="dialog",
                        help="dialog (domyślnie, scenario.json) albo narration "
                             "(tryb Rolki, scenes.json)")
    args = parser.parse_args()

    from src.common import backends
    if backends.is_api("video"):
        print("[F5] wideo przez API (okno „Modele”) — embeddingi umT5 niepotrzebne, pomijam", flush=True)
        return

    try:
        if args.mode == "narration":
            run_f5n(args.podcast_id, only_missing=args.only_missing)
        else:
            run_f5(args.podcast_id, only_missing=args.only_missing)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()