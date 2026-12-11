#!/usr/bin/env python3
import json
import os
import sys

proto = os.fdopen(os.dup(1), "w", buffering=1)
os.dup2(2, 1)


def blad(e):
    if type(e).__name__ == "OutOfMemoryError":
        return "za mało wolnej pamięci na wybranej karcie (film_flux.device) — zwolnij ją albo wybierz inną"
    return f"{type(e).__name__}: {e}"


def dopasuj(img, pole=1024 * 1024):
    from PIL import Image
    k = min(1.0, (pole / (img.width * img.height)) ** 0.5)
    w, h = max(16, round(img.width * k / 16) * 16), max(16, round(img.height * k / 16) * 16)
    return img if (w, h) == img.size else img.resize((w, h), Image.LANCZOS)


def main():
    import torch
    from diffusers import Flux2KleinPipeline
    from PIL import Image
    try:
        pipe = Flux2KleinPipeline.from_pretrained(sys.argv[1], torch_dtype=torch.bfloat16).to("cuda")
    except Exception as e:
        proto.write(json.dumps({"blad": blad(e)}) + "\n")
        return
    proto.write(json.dumps({"gotowy": True}) + "\n")
    for linia in sys.stdin:
        z = json.loads(linia)
        try:
            refs = [dopasuj(Image.open(p).convert("RGB")) for p in z.get("refs") or []]
            obraz = pipe(prompt=z["prompt"], image=refs or None, height=int(z["height"]), width=int(z["width"]),
                         num_inference_steps=int(z["steps"]), guidance_scale=float(z["guidance"]),
                         generator=torch.Generator("cuda").manual_seed(int(z["seed"]))).images[0]
            os.makedirs(os.path.dirname(z["out"]), exist_ok=True)
            obraz.save(z["out"])
            odp = {"ok": True}
        except Exception as e:
            odp = {"ok": False, "blad": blad(e)}
        torch.cuda.empty_cache()
        proto.write(json.dumps(odp) + "\n")


main()
