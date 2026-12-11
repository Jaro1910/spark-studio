from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from src.reklamy import store

EXT = (".png", ".jpg", ".jpeg", ".webp")


def _stamp() -> str:
    return f"{store.now().replace(':', '')}_{uuid.uuid4().hex[:6]}"


def _rel(episode_id: str, path: Path) -> str:
    return str(path.relative_to(store.episode_dir(episode_id))).replace("\\", "/")


def save_upload(episode_id: str, out_dir: str, name: str, fileobj) -> str:
    from PIL import Image

    ext = Path(name).suffix.lower()
    if ext not in EXT:
        raise ValueError(f"zdjęcie: tylko {', '.join(EXT)} (dostałem {ext or 'brak rozszerzenia'})")
    dest = store.episode_dir(episode_id) / out_dir / "own" / f"{_stamp()}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as out:
        shutil.copyfileobj(fileobj, out)
    try:
        with Image.open(dest) as im:
            im.verify()
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise ValueError(f"„{name}” nie jest poprawnym obrazem ({exc})") from exc
    return _rel(episode_id, dest)


def crop(episode_id: str, original: str, out_dir: str, x: float, y: float, size: tuple[int, int]) -> str:
    from PIL import Image, ImageOps

    w, h = size
    d = store.episode_dir(episode_id)
    with Image.open(d / original) as src:
        im = ImageOps.exif_transpose(src).convert("RGB")
    k = max(w / im.width, h / im.height)
    im = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))), Image.LANCZOS)
    left = round((im.width - w) * (1 + max(-1.0, min(1.0, float(x)))) / 2)
    top = round((im.height - h) * (1 + max(-1.0, min(1.0, float(y)))) / 2)
    dest = d / out_dir / f"{_stamp()}_wlasna.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.crop((left, top, left + w, top + h)).save(dest)
    return _rel(episode_id, dest)
