from __future__ import annotations

import argparse
import io
import json
import sys
from datetime import datetime
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from lxml import html as lxml_html

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy.episodes import read_form, save_input, write_scrape

PHASE = "KS"


def _cfg() -> dict:
    return load_config().get("ads_scrape") or {}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fetch_requests(url: str, cfg: dict) -> tuple[str, str]:
    resp = requests.get(url, headers={"User-Agent": cfg.get("user_agent", ""),
                                      "Accept-Language": "en,pl;q=0.8"},
                        timeout=cfg.get("timeout_s", 30))
    resp.raise_for_status()
    resp.encoding = resp.encoding or resp.apparent_encoding
    return resp.text, resp.url


def fetch_playwright(url: str, cfg: dict) -> tuple[str, str]:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(user_agent=cfg.get("user_agent") or None)
            page.goto(url, wait_until="networkidle", timeout=int(cfg.get("timeout_s", 30)) * 1000)
            return page.content(), page.url
        finally:
            browser.close()


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _types(node: dict) -> set[str]:
    return {str(t).split("/")[-1] for t in _as_list(node.get("@type"))}


def parse_jsonld_product(doc) -> dict | None:
    for script in doc.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text_content())
        except (json.JSONDecodeError, TypeError):
            continue
        stack = _as_list(data)
        while stack:
            node = stack.pop(0)
            if not isinstance(node, dict):
                continue
            if "Product" in _types(node):
                return node
            stack.extend(_as_list(node.get("@graph")))
    return None


def _jsonld_fields(product: dict) -> tuple[dict, list[str], list[dict]]:
    fields: dict[str, str] = {}
    fields["name"] = str(product.get("name") or "").strip()
    brand = product.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name")
    fields["brand"] = str(brand or "").strip()
    fields["category"] = str(product.get("category") or "").strip()
    fields["description"] = str(product.get("description") or "").strip()

    offers = _as_list(product.get("offers"))
    if offers and isinstance(offers[0], dict):
        offer = offers[0]
        price = offer.get("price") or offer.get("lowPrice")
        currency = offer.get("priceCurrency") or ""
        if price:
            fields["price"] = f"{price} {currency}".strip()

    rating = product.get("aggregateRating")
    if isinstance(rating, dict) and rating.get("ratingValue"):
        count = rating.get("reviewCount") or rating.get("ratingCount") or "?"
        fields["rating"] = f"{rating['ratingValue']} ({count})"

    images = []
    for img in _as_list(product.get("image")):
        if isinstance(img, dict):
            img = img.get("url") or img.get("contentUrl")
        if img:
            images.append(str(img))

    reviews = []
    for rev in _as_list(product.get("review")):
        if isinstance(rev, dict) and rev.get("reviewBody"):
            author = rev.get("author")
            if isinstance(author, dict):
                author = author.get("name")
            reviews.append({"text": str(rev["reviewBody"]).strip(), "author": str(author or "")})
    return {k: v for k, v in fields.items() if v}, images, reviews


def parse_opengraph(doc) -> tuple[dict, list[str]]:
    def meta(prop: str) -> str:
        found = doc.xpath(f'//meta[@property="{prop}" or @name="{prop}"]/@content')
        return str(found[0]).strip() if found else ""
    fields = {"name": meta("og:title"), "description": meta("og:description")}
    amount, currency = meta("product:price:amount"), meta("product:price:currency")
    if amount:
        fields["price"] = f"{amount} {currency}".strip()
    image = meta("og:image")
    return {k: v for k, v in fields.items() if v}, [image] if image else []


def shopify_product(url: str, cfg: dict) -> tuple[dict, list[str]] | None:
    parts = urlparse(url)
    if "/products/" not in parts.path:
        return None
    json_url = urlunparse(parts._replace(path=parts.path.rstrip("/") + ".json", query="", fragment=""))
    try:
        resp = requests.get(json_url, headers={"User-Agent": cfg.get("user_agent", "")},
                            timeout=cfg.get("timeout_s", 30))
        if resp.status_code != 200:
            return None
        product = resp.json().get("product") or {}
    except (requests.RequestException, ValueError):
        return None
    if not product:
        return None
    fields = {"name": product.get("title", ""), "brand": product.get("vendor", ""),
              "category": product.get("product_type", "")}
    variants = product.get("variants") or []
    if variants and variants[0].get("price"):
        fields["price"] = str(variants[0]["price"])
    body = product.get("body_html") or ""
    if body:
        fields["description"] = lxml_html.fromstring(f"<div>{body}</div>").text_content().strip()
    images = [img.get("src") for img in product.get("images") or [] if img.get("src")]
    return {k: v for k, v in fields.items() if v}, images


def woocommerce_product(url: str, html_text: str, cfg: dict) -> tuple[dict, list[str]] | None:
    if "woocommerce" not in html_text.lower():
        return None
    parts = urlparse(url)
    slug = [s for s in parts.path.split("/") if s][-1:] or [""]
    api = f"{parts.scheme}://{parts.netloc}/wp-json/wc/store/v1/products"
    try:
        resp = requests.get(api, params={"slug": slug[0]},
                            headers={"User-Agent": cfg.get("user_agent", "")},
                            timeout=cfg.get("timeout_s", 30))
        items = resp.json() if resp.status_code == 200 else []
    except (requests.RequestException, ValueError):
        return None
    if not items:
        return None
    product = items[0]
    fields = {"name": product.get("name", "")}
    prices = product.get("prices") or {}
    if prices.get("price"):
        minor = int(prices.get("currency_minor_unit") or 0)
        value = int(prices["price"]) / (10 ** minor) if minor else prices["price"]
        fields["price"] = f"{value} {prices.get('currency_code', '')}".strip()
    cats = product.get("categories") or []
    if cats:
        fields["category"] = cats[0].get("name", "")
    desc = product.get("description") or ""
    if desc:
        fields["description"] = lxml_html.fromstring(f"<div>{desc}</div>").text_content().strip()
    images = [img.get("src") for img in product.get("images") or [] if img.get("src")]
    return {k: v for k, v in fields.items() if v}, images


def main_text(html_text: str) -> str:
    import trafilatura
    return (trafilatura.extract(html_text, include_comments=True, favor_recall=True) or "").strip()


def _largest_variant(url: str) -> str:
    import re
    return re.sub(r"_(\d+x\d*|\d*x\d+)(?=\.[a-zA-Z]{3,4}(\?|$))", "", url)


def download_images(episode_id: str, urls: list[str], base_url: str, cfg: dict) -> tuple[list, list]:
    from PIL import Image
    saved, errors = [], []
    seen = set()
    min_px = int(cfg.get("min_image_px", 500))
    for raw in urls:
        if len(saved) >= int(cfg.get("max_images", 8)):
            break
        url = _largest_variant(urljoin(base_url, raw.strip()))
        if url.startswith("//"):
            url = "https:" + url
        if url in seen or not url.startswith("http"):
            continue
        seen.add(url)
        try:
            resp = requests.get(url, headers={"User-Agent": cfg.get("user_agent", "")},
                                timeout=cfg.get("timeout_s", 30))
            resp.raise_for_status()
            img = Image.open(io.BytesIO(resp.content))
            width, height = img.size
            fmt = (img.format or "").lower()
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            continue
        if min(width, height) < min_px:
            errors.append(f"{url}: za małe ({width}x{height} < {min_px}px)")
            continue
        ext = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}.get(fmt)
        if not ext:
            errors.append(f"{url}: nieobsługiwany format {fmt!r}")
            continue
        name = urlparse(url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0] or "zdjecie"
        rel = save_input(episode_id, "photos", name + ext, resp.content, from_web=True)
        if any(s["file"] == rel for s in saved):
            continue
        saved.append({"url": url, "file": rel, "size": f"{width}x{height}"})
        print(f"[{PHASE}] zdjęcie: {rel} ({width}x{height})", flush=True)
    return saved, errors


def run(episode_id: str) -> dict:
    cfg = _cfg()
    form = read_form(episode_id)
    url = (form.get("product_url") or "").strip()
    if not url.startswith(("http://", "https://")):
        hard_stop(PHASE, "product_url", url, "brak poprawnego URL produktu w formularzu (http/https)")

    fetched_at = _now()
    methods, errors = [], []
    print(f"[{PHASE}] pobieram: {url}", flush=True)
    html_text, final_url = "", url
    try:
        html_text, final_url = fetch_requests(url, cfg)
        methods.append("requests")
    except requests.RequestException as exc:
        errors.append(f"requests: {exc}")

    def analyse(html_src: str, page_url: str):
        doc = lxml_html.fromstring(html_src) if html_src.strip() else None
        product = parse_jsonld_product(doc) if doc is not None else None
        return doc, product, main_text(html_src) if html_src.strip() else ""

    doc, product, text = analyse(html_text, final_url)
    min_chars = int(cfg.get("min_text_chars", 300))
    if product is None and len(text) < min_chars and cfg.get("playwright_fallback", True):
        print(f"[{PHASE}] mało treści ({len(text)} znaków, brak JSON-LD) — renderuję przez Playwright", flush=True)
        try:
            html_text, final_url = fetch_playwright(url, cfg)
            methods.append("playwright")
            doc, product, text = analyse(html_text, final_url)
        except Exception as exc:
            errors.append(f"playwright: {exc}")

    if doc is None:
        hard_stop(PHASE, "product_url", url,
                  "nie udało się pobrać strony ani przez requests, ani przez Playwright: "
                  + "; ".join(errors))

    fields: dict[str, dict] = {}
    images: list[str] = []
    reviews: list[dict] = []

    def put(values: dict, method: str) -> None:
        for key, value in values.items():
            if key not in fields and value:
                fields[key] = {"value": value, "method": method, "url": final_url,
                               "fetched_at": fetched_at}

    if product is not None:
        f_ld, img_ld, reviews = _jsonld_fields(product)
        put(f_ld, "jsonld")
        images += img_ld
        methods.append("jsonld")
    for name, result in (("shopify_api", shopify_product(final_url, cfg)),
                         ("woocommerce_api", woocommerce_product(final_url, html_text, cfg))):
        if result:
            put(result[0], name)
            images += result[1]
            methods.append(name)
    f_og, img_og = parse_opengraph(doc)
    if f_og:
        put(f_og, "opengraph")
        images += img_og
        methods.append("opengraph")
    if text:
        methods.append("trafilatura")

    saved, img_errors = download_images(episode_id, images, final_url, cfg)
    errors += img_errors

    data = {
        "url": url,
        "final_url": final_url,
        "fetched_at": fetched_at,
        "methods": methods,
        "fields": fields,
        "reviews": [dict(r, method="jsonld", url=final_url, fetched_at=fetched_at) for r in reviews],
        "page_text": text[: int(cfg.get("max_text_chars", 20000))],
        "images": saved,
        "errors": errors,
    }
    write_scrape(episode_id, data)
    print(f"[{PHASE}] OK — pola: {', '.join(sorted(fields)) or 'brak'}; "
          f"zdjęcia: {len(saved)}; opinie: {len(reviews)}; tekst: {len(text)} znaków; "
          f"metody: {', '.join(methods)}", flush=True)
    for err in errors:
        print(f"[{PHASE}] uwaga: {err}", flush=True)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description="KS — dane o produkcie ze strony (tryb Reklamy)")
    parser.add_argument("episode_id")
    args = parser.parse_args()
    try:
        run(args.episode_id)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
