from __future__ import annotations

from pathlib import Path

from src.common.config import load_config
from src.common.errors import hard_stop


def _need(module: str, pip_name: str):
    try:
        return __import__(module)
    except ImportError:
        hard_stop("ADS", "pakiet", pip_name,
                  f"brak pakietu {pip_name} — venv\\Scripts\\activate && pip install {pip_name}")


def _html_to_text(html: str) -> tuple[str, str]:
    trafilatura = _need("trafilatura", "trafilatura")
    text = trafilatura.extract(html, include_comments=False, include_tables=True, favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html)
    return text.strip(), (getattr(meta, "title", None) or "").strip()


def document_text(path: Path) -> dict:
    ext = path.suffix.lower()
    if ext == ".pdf":
        pypdf = _need("pypdf", "pypdf")
        reader = pypdf.PdfReader(str(path))
        text = "\n\n".join((page.extract_text() or "") for page in reader.pages)
        return {"text": text.strip(), "title": path.stem, "pages": len(reader.pages)}
    if ext == ".docx":
        docx = _need("docx", "python-docx")
        doc = docx.Document(str(path))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text for cell in row.cells))
        return {"text": "\n".join(parts).strip(), "title": path.stem}
    raw = path.read_text(encoding="utf-8", errors="replace")
    if ext in (".html", ".htm"):
        text, title = _html_to_text(raw)
        return {"text": text, "title": title or path.stem}
    return {"text": raw.strip(), "title": path.stem}


def page_text(url: str) -> dict:
    import requests
    cfg = load_config().get("ads_web") or {}
    headers = {"User-Agent": cfg.get("user_agent") or "Mozilla/5.0"}
    timeout = int(cfg.get("timeout_s", 30))
    text, title, method, error = "", "", "http", ""
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        text, title = _html_to_text(resp.text)
    except requests.RequestException as exc:
        error = str(exc)
    if len(text) < int(cfg.get("min_text_chars", 300)) and cfg.get("playwright_fallback", True):
        _need("playwright", "playwright")
        from playwright.sync_api import sync_playwright
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(user_agent=headers["User-Agent"])
                page.goto(url, timeout=timeout * 1000, wait_until="networkidle")
                html = page.content()
                browser.close()
            text2, title2 = _html_to_text(html)
            if len(text2) > len(text):
                text, title, method = text2, title2 or title, "playwright"
        except Exception as exc:
            error = f"{error}; playwright: {exc}".strip("; ")
    if not text:
        hard_stop("ADS", "strona", url, f"nie udało się pobrać treści strony ({error or 'pusta strona'})")
    return {"text": text, "title": title, "method": method}
