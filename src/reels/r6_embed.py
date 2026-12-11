from __future__ import annotations

import argparse
import sys

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.episodes import clip_embed_rel, episode_dir, read_candidates


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("R6-embed", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (są: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("R6-embed", "production_status", "approved",
                  "żaden kandydat nie jest zatwierdzony — zatwierdź w karcie R1 "
                  "(albo podaj --candidate)")
    return approved


def run_r6_embed(
    episode_id: str,
    candidate_id: str | None = None,
    force_all: bool = False,
) -> None:
    from src.phases.f5_embed import (
        STATIC_DEFAULT_SUFFIX,
        build_umt5,
        embed_prompts,
        extract_tokenizer,
    )
    import torch

    cfg = load_config()
    text_cfg = cfg.get("text_embed") or {}
    device = text_cfg.get("device") or "cuda:1"
    model_path = text_cfg.get("model_path")
    if not model_path:
        hard_stop("R6-embed", "config.text_embed.model_path", model_path,
                  "brak ścieżki do umT5-xxl w configu")

    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("R6-embed", "candidates.json", episode_id, str(exc))

    targets = _select_candidates(data, candidate_id)
    ep_dir = episode_dir(episode_id)

    jobs: list[tuple[str, str, str]] = []
    missing_prompt: list[str] = []
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            for clip in scene.get("clips", []) or []:
                prompt = str(clip.get("motion_prompt", "")).strip()
                if not prompt:
                    missing_prompt.append(f"{candidate['id']}/{clip.get('id')}")
                    continue
                rel = clip_embed_rel(candidate["id"], clip["id"])
                if force_all or not (ep_dir / rel).is_file():
                    jobs.append((candidate["id"], clip["id"], prompt))
    if missing_prompt:
        hard_stop("R6-embed", "motion_prompt", missing_prompt,
                  "clipy bez motion promptu — uruchom najpierw R5")
    if not jobs:
        print("[R6-embed] Nic do zrobienia — wszystkie clipy mają embeddingi "
              "(przeliczenie: --all).")
        return

    print(f"[R6-embed] umT5 na {device}, clipów: {len(jobs)}")
    tokenizer = extract_tokenizer(model_path)
    model = build_umt5(model_path, device)
    try:
        for done, (cand_id, clip_id, prompt) in enumerate(jobs, start=1):
            text = f"{prompt.rstrip().rstrip('.')}. {STATIC_DEFAULT_SUFFIX}"
            embedding = embed_prompts([text], model, tokenizer, device)[0]
            out_file = ep_dir / clip_embed_rel(cand_id, clip_id)
            out_file.parent.mkdir(parents=True, exist_ok=True)
            torch.save(embedding, out_file)
            print(f"[R6-embed]   OK ({done}/{len(jobs)}) {cand_id}/{clip_id}")
    finally:
        del model
        import gc
        gc.collect()
        torch.cuda.empty_cache()

    print(f"[R6-embed] OK — {len(jobs)} embeddingów zapisanych.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="R6-embed — umT5 dla motion promptów clipów (tryb Rolki FB)")
    parser.add_argument("episode_id", help="ID odcinka Rolki")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--all", action="store_true", dest="force_all",
                        help="przelicz WSZYSTKIE clipy, także te z embeddingiem")
    args = parser.parse_args()
    from src.common import backends
    if backends.is_api("video"):
        print("[R6-embed] wideo przez API (okno „Modele”) — embeddingi umT5 niepotrzebne, pomijam", flush=True)
        return
    try:
        run_r6_embed(args.episode_id, candidate_id=args.candidate,
                     force_all=args.force_all)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
