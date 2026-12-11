#!/usr/bin/env python3
import json
import os
import sys
import tempfile

proto = os.fdopen(os.dup(1), "w", buffering=1)
os.dup2(2, 1)


def blad(e):
    if type(e).__name__ == "OutOfMemoryError":
        return "za mało wolnej pamięci na wybranej karcie (film_sfx.device) — zwolnij ją albo wybierz inną"
    return f"{type(e).__name__}: {e}"


def main():
    import soundfile as sf
    import stable_audio_3.model as M
    import torch
    katalog = sys.argv[1].rstrip("/")
    nazwa = os.path.basename(katalog)

    class Lokalny:
        def resolve(self):
            c = json.load(open(f"{katalog}/model_config.json"))
            for k in c["model"]["conditioning"]["configs"]:
                if "repo_id" in k["config"]:
                    k["config"]["repo_id"] = katalog
            with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="sa3_", delete=False) as f:
                json.dump(c, f)
            self.tmp = f.name
            return f.name, f"{katalog}/model.safetensors"
    try:
        M.all_models[nazwa] = lok = Lokalny()
        m = M.StableAudioModel.from_pretrained(nazwa, device="cpu")
        m.model.to("cuda")
        m.device = "cuda"
        torch.cuda.empty_cache()
        os.unlink(lok.tmp)
    except Exception as e:
        proto.write(json.dumps({"blad": blad(e)}) + "\n")
        return
    sr = m.model_config["sample_rate"]
    proto.write(json.dumps({"gotowy": True, "sr": sr}) + "\n")
    for linia in sys.stdin:
        z = json.loads(linia)
        try:
            prompt = z["prompt"] if "tracktype" in z["prompt"].lower() else "TrackType: SFX, " + z["prompt"]
            a = m.generate(prompt=prompt, duration=z["sekundy"], steps=z["kroki"], seed=z["seed"])
            os.makedirs(os.path.dirname(z["out"]), exist_ok=True)
            sf.write(z["out"], a[0].float().cpu().numpy().T, sr, subtype="PCM_16")
            odp = {"ok": True}
        except Exception as e:
            odp = {"ok": False, "blad": blad(e)}
        torch.cuda.empty_cache()
        proto.write(json.dumps(odp) + "\n")


main()
