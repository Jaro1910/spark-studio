#!/usr/bin/env python3
import json
import os
import sys

proto = os.fdopen(os.dup(1), "w", buffering=1)
os.dup2(2, 1)


def blad(e):
    if type(e).__name__ == "OutOfMemoryError":
        return "za mało wolnej pamięci na wybranej karcie (tts_voxcpm.device) — zwolnij ją albo wybierz inną"
    return f"{type(e).__name__}: {e}"


def main():
    import numpy as np
    import soundfile as sf
    import torch
    from voxcpm import VoxCPM
    try:
        model = VoxCPM.from_pretrained(sys.argv[1], load_denoiser=False)
    except Exception as e:
        proto.write(json.dumps({"blad": blad(e)}) + "\n")
        return
    sr = model.tts_model.sample_rate
    proto.write(json.dumps({"gotowy": True, "sr": sr}) + "\n")
    for linia in sys.stdin:
        z = json.loads(linia)
        try:
            torch.manual_seed(z["seed"])
            w = model.generate(text=z["text"], cfg_value=z["cfg"], inference_timesteps=z["kroki"], **z["probka"])
            sf.write(z["out"], np.asarray(w, dtype=np.float32).squeeze(), sr, subtype="FLOAT")
            odp = {"ok": True}
        except Exception as e:
            odp = {"ok": False, "blad": blad(e)}
        torch.cuda.empty_cache()
        proto.write(json.dumps(odp) + "\n")


main()
