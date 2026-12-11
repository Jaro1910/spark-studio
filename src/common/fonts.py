from __future__ import annotations

from pathlib import Path, PureWindowsPath

FONTS_DIR = Path(__file__).resolve().parents[1] / "fonts"
_EXTS = {".ttf", ".otf", ".ttc"}

DEFAULT_CANDIDATES = (
    "C:/Windows/Fonts/arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

_usable_cache: dict[str, bool] = {}


def _usable(path: Path) -> bool:
    key = str(path)
    if key not in _usable_cache:
        from PIL import ImageFont
        try:
            ImageFont.truetype(key, 40)
            _usable_cache[key] = True
        except Exception:
            _usable_cache[key] = False
    return _usable_cache[key]


def font_files() -> list[Path]:
    if not FONTS_DIR.is_dir():
        return []
    files = [p for p in FONTS_DIR.rglob("*") if p.is_file() and p.suffix.lower() in _EXTS]
    return sorted((p for p in files if _usable(p)), key=lambda p: p.name.lower())


def list_fonts() -> list[dict]:
    return [{"name": p.stem, "path": p.name} for p in font_files()]


def default_font() -> str | None:
    files = font_files()
    if files:
        return str(files[0])
    for candidate in DEFAULT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def resolve_font(value: str | None) -> str | None:
    if value:
        name = PureWindowsPath(str(value)).name
        for p in font_files():
            if p.name.lower() == name.lower():
                return str(p)
    return default_font()


def pil_font(size: int, value: str | None = None):
    from PIL import ImageFont
    path = resolve_font(value)
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)
