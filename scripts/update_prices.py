import copy
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
HISTORY_DIR = DATA_DIR / "history"
PRICES_FILE = DATA_DIR / "prices.json"
SEED_FILE = DATA_DIR / "seed_items.json"
COMPETITORS_FOUND_FILE = DATA_DIR / "competitors_found.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}

COMPETITORS_ORDER = [
    "Портика",
    "Двери Нева",
    "Велдорис",
    "Браво",
    "ProfilDoors",
    "ALBERO",
]

BRAND_URLS = {
    "Портика": "https://portika.ru",
    "Двери Нева": "https://dverineva.ru",
    "Велдорис": "https://veldoris.ru",
    "Браво": "https://dveribravo.ru",
    "ProfilDoors": "https://profildoors.ru",
    "ALBERO": "https://albero-doors.ru",
}

EXCLUDED_IMAGE_PARTS = ("/images/credit.jpg",)
_SOUP_CACHE: dict[str, BeautifulSoup | None] = {}


def parse_price(raw_text: str | None) -> float | None:
    if raw_text is None:
        return None
    if isinstance(raw_text, (int, float)):
        val = float(raw_text)
        return val if val > 0 else None
    cleaned = re.sub(r"[^\d,.]", "", str(raw_text)).replace(" ", "").replace(",", ".")
    parts = cleaned.split(".")
    if len(parts) > 2:
        cleaned = "".join(parts[:-1]) + "." + parts[-1]
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None


def compute_komplekt(item: dict) -> float:
    polotno = float(item.get("polotno") or 0)
    korobka = float(item.get("korobka") or 0)
    nalichnik = float(item.get("nalichnik") or 0)
    return round(polotno + korobka + nalichnik, 2)


def is_excluded_image(url: str | None) -> bool:
    if not url:
        return True
    low = url.lower()
    return any(part in low for part in EXCLUDED_IMAGE_PARTS)


def fetch_soup(url: str, timeout: int = 20) -> BeautifulSoup | None:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        return BeautifulSoup(resp.text, "html.parser")
    except requests.RequestException as exc:
        print(f"[WARN] Ошибка запроса {url}: {exc}")
        return None


def get_cached_soup(url: str, timeout: int = 20) -> BeautifulSoup | None:
    if url not in _SOUP_CACHE:
        _SOUP_CACHE[url] = fetch_soup(url, timeout=timeout)
    return _SOUP_CACHE[url]


def scrape_price_from_page(url: str, css_selector: str | None = None) -> float | None:
    if not url or not css_selector:
        return None
    soup = get_cached_soup(url)
    if not soup:
        return None
    el = soup.select_one(css_selector)
    if not el:
        return None
    return parse_price(el.get_text(" ", strip=True))


def scrape_image_from_page(
    soup: BeautifulSoup | None, base_url: str, css_selector: str | None = None
) -> str | None:
    if not soup:
        return None
    if css_selector:
        img = soup.select_one(css_selector)
        if img and img.get("src"):
            candidate = urljoin(base_url, img["src"])
            if not is_excluded_image(candidate):
                return candidate
    og = soup.select_one('meta[property="og:image"]')
    if og and og.get("content"):
        candidate = urljoin(base_url, og["content"])
        if not is_excluded_image(candidate):
            return candidate
    return None


def make_pair_brand_key(item: dict) -> tuple[str, str]:
    pair_id = str(item.get("pair_id") or "").strip()
    brand = str(item.get("brand") or "").strip().lower()
    return (pair_id, brand)


def make_row_key(item: dict) -> str:
    raw = f"{item.get('pair_id')}|{item.get('brand')}|{item.get('model')}".strip().lower()
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def is_sane_price_change(old_val: float | None, new_val: float | None) -> bool:
    if new_val is None or new_val <= 0:
        return False
    if old_val is None or old_val <= 0:
        return True
    ratio = new_val / old_val
    return 0.33 <= ratio <= 3.0


def load_json_safe(path: Path) -> dict | list | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[WARN] Не удалось прочитать {path}: {exc}")
        return None


def load_competitors_found() -> dict[tuple[str, str], dict]:
    raw = load_json_safe(COMPETITORS_FOUND_FILE)
    if raw is None:
        return {}
    entries = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return {}

    index: dict[tuple[str, str], dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = make_pair_brand_key(entry)
        if key[0] and key[1]:
            index[key] = entry
    return index


def load_previous_prices_index() -> tuple[dict[str, dict], dict[tuple[str, str], dict]]:
    raw = load_json_safe(PRICES_FILE)
    items = raw.get("items") if isinstance(raw, dict) else []
    if not isinstance(items, list):
        return {}, {}
    by_row = {make_row_key(row): row for row in items if isinstance(row, dict)}
    by_pair_brand = {
        make_pair_brand_key(row): row for row in items if isinstance(row, dict)
    }
    return by_row, by_pair_brand


def merge_found_entry(row: dict, found: dict) -> dict:
    for field in ("model", "url", "construct", "segment", "source"):
        val = found.get(field)
        if isinstance(val, str) and val.strip():
            row[field] = val.strip()

    image_url = found.get("image_url")
    if isinstance(image_url, str) and not is_excluded_image(image_url):
        row["image_url"] = image_url.strip()

    if isinstance(found.get("scrape"), dict) and found["scrape"]:
        row["scrape"] = copy.deepcopy(found["scrape"])

    for price_field in ("polotno", "korobka", "nalichnik", "dobor_100"):
        parsed = parse_price(found.get(price_field))
        if parsed is not None:
            row[price_field] = parsed

    return row


def load_base_items(
    prev_by_row: dict[str, dict], prev_by_pair_brand: dict[tuple[str, str], dict]
) -> list[dict]:
    seed_raw = load_json_safe(SEED_FILE)
    seed_items = seed_raw.get("items") if isinstance(seed_raw, dict) else []
    if not isinstance(seed_items, list) or not seed_items:
        return list(prev_by_row.values())

    found_by_pair_brand = load_competitors_found()
    merged: list[dict] = []

    for seed_row in seed_items:
        if not isinstance(seed_row, dict):
            continue
        row = copy.deepcopy(seed_row)
        pair_brand = make_pair_brand_key(row)

        found = found_by_pair_brand.get(pair_brand)
        if found:
            row = merge_found_entry(row, found)

        prev = prev_by_row.get(make_row_key(row)) or prev_by_pair_brand.get(pair_brand)
        if prev:
            for field in ("polotno", "korobka", "nalichnik", "dobor_100"):
                if parse_price(row.get(field)) is None and parse_price(prev.get(field)) is not None:
                    row[field] = parse_price(prev.get(field))
            if is_excluded_image(row.get("image_url")) and not is_excluded_image(
                prev.get("image_url")
            ):
                row["image_url"] = prev["image_url"]

        row["komplekt"] = compute_komplekt(row)
        merged.append(row)

    return merged


def update_item_prices(item: dict, prev_by_row: dict[str, dict]) -> dict:
    updated = copy.deepcopy(item)
    key = make_row_key(updated)
    prev = prev_by_row.get(key, {})
    now_iso = datetime.now(timezone.utc).isoformat()

    scrape_cfg = updated.get("scrape") if isinstance(updated.get("scrape"), dict) else {}
    any_scraped = False
    any_failed = False

    for field in ("polotno", "korobka", "nalichnik"):
        field_cfg = scrape_cfg.get(field)
        old_val = parse_price(updated.get(field))
        if old_val is None:
            old_val = parse_price(prev.get(field))

        if isinstance(field_cfg, dict) and field_cfg.get("url") and field_cfg.get("selector"):
            page_url = urljoin(updated.get("url") or "", field_cfg["url"])
            scraped_val = scrape_price_from_page(page_url, field_cfg["selector"])
            if is_sane_price_change(old_val, scraped_val):
                updated[field] = scraped_val
                any_scraped = True
            else:
                any_failed = True
                if old_val is not None:
                    updated[field] = old_val
                print(
                    f"[WARN] Не удалось распарсить '{field}' для {updated.get('brand')} {updated.get('model')} "
                    f"(scraped={scraped_val}, old={old_val}, selector={field_cfg.get('selector')})"
                )
            time.sleep(0.6)
        elif old_val is not None:
            updated[field] = old_val

    img_cfg = scrape_cfg.get("image")
    if isinstance(img_cfg, dict) and img_cfg.get("url"):
        img_url = urljoin(updated.get("url") or "", img_cfg["url"])
        soup = get_cached_soup(img_url)
        scraped_img = scrape_image_from_page(soup, img_url, img_cfg.get("selector"))
        if scraped_img:
            updated["image_url"] = scraped_img

    if is_excluded_image(updated.get("image_url")):
        updated["image_url"] = ""

    updated["komplekt"] = compute_komplekt(updated)
    updated["updated_at"] = now_iso

    if any_scraped and not any_failed:
        updated["update_status"] = "parsed"
    elif any_scraped and any_failed:
        updated["update_status"] = "partial_fallback"
    elif scrape_cfg:
        updated["update_status"] = "fallback"
    else:
        updated["update_status"] = updated.get("update_status") or "seeded"

    return updated


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, path)


def run() -> None:
    prev_by_row, prev_by_pair_brand = load_previous_prices_index()
    base_items = load_base_items(prev_by_row, prev_by_pair_brand)
    if not base_items:
        raise RuntimeError("Нет исходных позиций в data/seed_items.json или data/prices.json")

    fresh_items = [update_item_prices(row, prev_by_row) for row in base_items]

    now_utc = datetime.now(timezone.utc)
    msk_str = datetime.fromtimestamp(now_utc.timestamp() + 3 * 3600, tz=timezone.utc).strftime(
        "%d.%m.%Y %H:%M МСК"
    )

    seed_raw = load_json_safe(SEED_FILE)
    seed_meta = seed_raw.get("meta") if isinstance(seed_raw, dict) and isinstance(seed_raw.get("meta"), dict) else {}

    payload = {
        "meta": {
            "title": "Аналитический дашборд: Сравнение розничных цен на двери (РФ)",
            "brand_reference": "Юркас",
            "region": "Российская Федерация",
            "size": seed_meta.get("size", "800x2000"),
            "currency": seed_meta.get("currency", "RUB"),
            "last_updated": msk_str,
            "last_updated_utc": now_utc.isoformat(),
            "update_schedule": "Ежедневно в 09:00 МСК (GitHub Actions)",
            "set_formula_label": "Полотно + Коробка + Наличник",
            "data_status": "Автообновление по расписанию (с сохранением актуальных значений при недоступности источника)",
        },
        "competitors": COMPETITORS_ORDER,
        "brand_urls": BRAND_URLS,
        "items": fresh_items,
    }

    write_json_atomic(PRICES_FILE, payload)
    write_json_atomic(HISTORY_DIR / f"{now_utc.strftime('%Y-%m-%d')}.json", payload)
    print(f"[DONE] Обновлено позиций: {len(fresh_items)} | Метка: {msk_str}")


if __name__ == "__main__":
    run()
