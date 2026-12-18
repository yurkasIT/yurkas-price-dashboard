import copy
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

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

COMPETITORS_ORDER = ["Yurkas", "Portika", "Dveri Neva", "Veldoris", "Bravo", "ProfilDoors", "Albero"]

BRAND_URLS = {
    "Yurkas": "https://vfd-spb.ru",
    "Portika": "https://portika.ru",
    "Dveri Neva": "https://dverineva.ru",
    "Veldoris": "https://velldoris.net",
    "Bravo": "https://dveribravo.ru",
    "ProfilDoors": "https://profildoors.ru",
    "Albero": "https://albero-doors.ru",
}

EXCLUDED_IMAGE_PARTS = ("/images/credit.jpg",)
_SOUP_CACHE: dict[str, BeautifulSoup | None] = {}

BRAND_ALIASES = {
    "юркас": "Yurkas", "yurkas": "Yurkas",
    "портика": "Portika", "portika": "Portika",
    "двери нева": "Dveri Neva", "dverineva": "Dveri Neva", "neva": "Dveri Neva",
    "велдорис": "Veldoris", "veldoris": "Veldoris", "velldoris": "Veldoris",
    "браво": "Bravo", "bravo": "Bravo",
    "profildoors": "ProfilDoors",
    "albero": "Albero", "альберо": "Albero",
}

CYR2LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

WORD_MAP = {
    "порта": "porta", "лайн": "lain", "лайм": "lain",
    "техно": "techno", "блэк": "black", "блек": "black",
    "стайл": "style", "стейл": "style", "галант": "galant",
    "дюплекс": "duplex", "смарт": "smart", "альто": "alto",
    "милана": "milana", "верона": "verona", "модерн": "modern",
    "мегаполис": "megapolis", "сити": "city", "ария": "aria",
    "альберо": "albero", "классика": "classic", "эмаль": "emal",
    "глосс": "gloss", "скинни": "skinny", "нэо": "neo", "нео": "neo",
    "гладкое": "gladkoe", "абс": "abs", "ал": "al", "ав": "ab",
    "кр": "kr", "бэйсик": "basic", "белая": "", "белый": "",
    "черная": "", "черный": "", "опал": "", "эмалюкс": "",
    "межкомнатная": "", "межкомнатные": "", "дверь": "", "двери": "",
    "серия": "",
}


def normalize_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower().replace("ё", "е"))


def normalize_brand(value) -> str:
    n = normalize_text(value)
    return BRAND_ALIASES.get(n, n)


def pretty_brand(brand: str) -> str:
    n = normalize_text(brand)
    return BRAND_ALIASES.get(n, str(brand or "").strip())


def _word_to_latin(word: str) -> str:
    low = word.lower().replace("ё", "е")
    if low in WORD_MAP:
        return WORD_MAP[low]
    return "".join(CYR2LAT.get(ch, ch) for ch in low)


def pretty_model(raw: str) -> str:
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    s = re.split(
        r"\s+(?:цвет|покрытие|кромка|размер|купить|с\s+\d|в\s+интернет|дверь\s+межкомнатная)\b",
        s, flags=re.I
    )[0]
    s = re.split(r"[,;(]", s)[0]
    s = re.sub(r"^(?:Межкомнатн(?:ая|ые)\s+двер(?:ь|и)|Дверь|Серия)\s*", "", s, flags=re.I)
    words = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+(?:[.\-][A-Za-zА-Яа-яЁё0-9]+)*", s)
    out = []
    for w in words:
        lat = _word_to_latin(w)
        if not lat:
            continue
        if w.isupper() and len(lat) <= 4 and w not in ("АЛ", "АВ", "АБС"):
            lat = lat.upper()
        elif lat in ("al", "ab", "abs", "kr"):
            lat = lat.upper()
        else:
            lat = lat[:1].upper() + lat[1:]
        cand = " ".join(out + [lat])
        if out and len(cand) > 22:
            break
        out.append(lat)
        if len(out) >= 4:
            break
    res = " ".join(out).strip()
    if len(res) > 24:
        res = res[:23].rstrip() + "…"
    return res


def parse_price(raw_text) -> float | None:
    if raw_text is None:
        return None
    if isinstance(raw_text, (int, float)):
        v = float(raw_text)
        return v if v > 0 else None
    s = str(raw_text).strip()
    if not s:
        return None
    cleaned = re.sub(r"[^\d,.]", "", s)
    if not cleaned:
        return None
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", cleaned):
        cleaned = re.sub(r"[.,]", "", cleaned)
    else:
        cleaned = cleaned.replace(" ", "").replace(",", ".")
        parts = cleaned.split(".")
        if len(parts) > 2:
            cleaned = "".join(parts[:-1]) + "." + parts[-1]
    try:
        v = float(cleaned)
        return v if v > 0 else None
    except ValueError:
        return None


def compute_komplekt(item: dict) -> float:
    polotno = float(item.get("polotno") or 0)
    korobka = float(item.get("korobka") or 0)
    nalichnik = float(item.get("nalichnik") or 0)
    nabor = float(item.get("nabor") or 0)

    k = korobka if item.get("korobka_is_total") else 2.5 * korobka
    n = nalichnik if item.get("nalichnik_is_total") else 5 * nalichnik

    return round(polotno + k + n + nabor, 2)


def is_excluded_image(url: str | None) -> bool:
    if not url:
        return True
    low = url.lower()
    return any(part in low for part in EXCLUDED_IMAGE_PARTS)


def normalize_url(url: str) -> str:
    try:
        p = urlparse(url)
        host = p.hostname or ""
        if any(ord(ch) > 127 for ch in host):
            ascii_host = host.encode("idna").decode("ascii")
            netloc = p.netloc.replace(host, ascii_host)
            return p._replace(netloc=netloc).geturl()
    except Exception:
        pass
    return url

def is_product_url(url: str | None) -> bool:
    if not url:
        return False
    p = urlparse(normalize_url(url))
    if p.scheme not in ("http", "https"):
        return False
    path = p.path.strip("/")
    if not path:
        return False
    low = path.lower()
    if any(x in low for x in ("/search", "filter", "cart", "basket", "login")):
        return False
    if low in ("catalog", "mezhkomnatnyie-dveri", "katalog"):
        return False
    # Блокируем только саму страницу серии, если на ней нет конкретного товара
    if re.search(r"/seriya-[^/]+/?$", low):
        return False
    return True

def fetch_soup(url: str, timeout: int = 20) -> BeautifulSoup | None:
    req_url = normalize_url(url)
    try:
        r = requests.get(req_url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        r.encoding = r.apparent_encoding or "utf-8"
        return BeautifulSoup(r.text, "html.parser")
    except requests.RequestException:
        pass
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(user_agent=HEADERS["User-Agent"])
            page.goto(req_url, timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            html = page.content()
            browser.close()
        return BeautifulSoup(html, "html.parser")
    except Exception:
        return None


def get_cached_soup(url: str) -> BeautifulSoup | None:
    req_url = normalize_url(url)
    if req_url not in _SOUP_CACHE:
        _SOUP_CACHE[req_url] = fetch_soup(req_url)
    return _SOUP_CACHE[req_url]


def _iter_json_ld_prices(obj):
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for key in ("price", "lowPrice", "highPrice"):
                if key in cur:
                    v = parse_price(cur[key])
                    if v:
                        yield v
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def extract_price_from_soup(soup: BeautifulSoup) -> float | None:
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        for v in _iter_json_ld_prices(data):
            return v
    for sel in (
        'meta[property="product:price:amount"]', 'meta[itemprop="price"]',
        '[itemprop="price"]',
        'span.product-detail__prices-value[data-prop-bind-name="mainPrice"]',
        '.product-detail__prices-wrapper > .product-detail__prices-value:not(.product-detail__prices-value--old)',
        '.product-price:not(.old)', '.price:not(.old)', '.price-value',
        '.product__price', '.detail-price', '.item-price', '.price__value',
        '.woocommerce-Price-amount', '[data-price]',
    ):
        for el in soup.select(sel):
            cls = " ".join(el.get("class") or []).lower()
            if "old" in cls or "strike" in cls or "through" in cls:
                continue
            raw = el.get("content") or el.get("data-price") or el.get_text(" ", strip=True)
            v = parse_price(raw)
            if v:
                return v
    text = soup.get_text(" ", strip=True)
    for pat in (
        r"Итого[:\s]*([\d\s]{3,10}(?:[.,]\d{2})?)\s*(?:₽|руб)",
        r"за\s*([\d\s]{3,10})\s*руб",
        r"(?:цена|стоимость)[^\d]{0,40}([\d\s]{3,10}(?:[.,]\d{2})?)\s*(?:₽|руб)",
        r"([\d\s]{4,10})\s*(?:₽|руб\.?)",
    ):
        for m in re.finditer(pat, text, re.I):
            ctx = text[max(0, m.start()-25):m.end()+25].lower()
            if any(bad in ctx for bad in ("/мес", "в месяц", "кредит", "рассрочк")):
                continue
            v = parse_price(m.group(1))
            if v:
                return v
    return None


def scrape_price_from_page(url: str, css_selector: str | None = None) -> float | None:
    if not url:
        return None
    if not css_selector and not is_product_url(url):
        return None
    soup = get_cached_soup(url)
    if not soup:
        return None
    if css_selector:
        el = soup.select_one(css_selector)
        if el:
            raw = el.get("content") or el.get_text(" ", strip=True)
            v = parse_price(raw)
            if v:
                return v
    return extract_price_from_soup(soup)


def scrape_image_from_page(soup: BeautifulSoup | None, base_url: str, css_selector: str | None = None) -> str | None:
    if not soup:
        return None
    if css_selector:
        img = soup.select_one(css_selector)
        if img and img.get("src"):
            cand = urljoin(base_url, img["src"])
            if not is_excluded_image(cand):
                return cand
    og = soup.select_one('meta[property="og:image"]')
    if og and og.get("content"):
        cand = urljoin(base_url, og["content"])
        if not is_excluded_image(cand):
            return cand
    return None


def make_pair_brand_key(item: dict) -> tuple[str, str]:
    return (str(item.get("pair_id") or "").strip(), normalize_brand(item.get("brand")))


def make_row_key(item: dict) -> str:
    raw = f"{item.get('pair_id')}|{normalize_brand(item.get('brand'))}|{normalize_text(item.get('model'))}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def is_sane_price_change(old_val: float | None, new_val: float | None) -> bool:
    if new_val is None or new_val <= 0:
        return False
    if old_val is None or old_val <= 0:
        return True
    ratio = new_val / old_val
    return 0.33 <= ratio <= 3.0


def load_json_safe(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def load_competitors_found_model_map() -> dict[tuple[str, str], dict]:
    raw = load_json_safe(COMPETITORS_FOUND_FILE)
    if not isinstance(raw, dict):
        return {}
    result: dict[tuple[str, str], dict] = {}
    for yurkas_model, brands in raw.items():
        if str(yurkas_model).startswith("_") or not isinstance(brands, dict):
            continue
        ym = normalize_text(yurkas_model)
        for brand_key, data in brands.items():
            if not isinstance(data, dict):
                continue
            bn = normalize_brand(brand_key)
            result[(ym, bn)] = data
    return result


def load_previous_prices_index():
    raw = load_json_safe(PRICES_FILE)
    items = raw.get("items") if isinstance(raw, dict) else []
    if not isinstance(items, list):
        return {}, {}
    by_row = {make_row_key(r): r for r in items if isinstance(r, dict)}
    by_pair_brand = {make_pair_brand_key(r): r for r in items if isinstance(r, dict)}
    return by_row, by_pair_brand


def load_base_items(prev_by_row, prev_by_pair_brand) -> list[dict]:
    seed_raw = load_json_safe(SEED_FILE)
    seed_items = seed_raw.get("items") if isinstance(seed_raw, dict) else []
    if not isinstance(seed_items, list) or not seed_items:
        return list(prev_by_row.values())

    found_model_map = load_competitors_found_model_map()
    merged: list[dict] = []

    for seed_row in seed_items:
        if not isinstance(seed_row, dict):
            continue
        row = copy.deepcopy(seed_row)
        row["brand"] = pretty_brand(row.get("brand"))
        row["model"] = pretty_model(row.get("model"))

        prev = prev_by_row.get(make_row_key(row)) or prev_by_pair_brand.get(make_pair_brand_key(row))
        if prev:
            for field in ("polotno", "korobka", "nalichnik", "dobor_100"):
                if parse_price(row.get(field)) is None and parse_price(prev.get(field)) is not None:
                    row[field] = parse_price(prev.get(field))
            if is_excluded_image(row.get("image_url")) and not is_excluded_image(prev.get("image_url")):
                row["image_url"] = prev["image_url"]

        if not row.get("is_ref"):
            model_key = (normalize_text(row.get("yurkas_model")), normalize_brand(row.get("brand")))
            found_data = found_model_map.get(model_key)
            if found_data:
                row["_found_data"] = found_data
                found_url = str(found_data.get("url") or "").strip()
                if found_url and is_product_url(found_url):
                    row["url"] = found_url
                img = str(found_data.get("image_url") or "").strip()
                if img and not is_excluded_image(img):
                    row["image_url"] = img
                # если хотим короткое название из найденного, но аккуратное:
                ftitle = str(found_data.get("title") or "").strip()
                if ftitle:
                    row["model"] = pretty_model(ftitle)

        row["komplekt"] = compute_komplekt(row)
        merged.append(row)
    return merged


def update_item_prices(item: dict, prev_by_row: dict) -> dict:
    updated = copy.deepcopy(item)
    found_data = updated.pop("_found_data", None) or {}
    prev = prev_by_row.get(make_row_key(updated), {})
    now_iso = datetime.now(timezone.utc).isoformat()
    scrape_cfg = updated.get("scrape") if isinstance(updated.get("scrape"), dict) else {}

    any_scraped = False
    any_failed = False
    attempted_any = False

    found_url = str(found_data.get("url") or "").strip()
    found_url_ok = bool(found_url and is_product_url(found_url))
    found_polotno = parse_price(found_data.get("polotno")) if found_url_ok else None

    for field in ("polotno", "korobka", "nalichnik"):
        field_cfg = scrape_cfg.get(field)
        old_val = parse_price(prev.get(field)) or parse_price(updated.get(field))
        scraped_val = None
        attempted = False

        if isinstance(field_cfg, dict) and field_cfg.get("url"):
            page_url = urljoin(updated.get("url") or "", field_cfg["url"])
            scraped_val = scrape_price_from_page(page_url, field_cfg.get("selector"))
            attempted = True
            time.sleep(0.3)
        elif field == "polotno" and is_product_url(updated.get("url")):
            scraped_val = scrape_price_from_page(updated["url"], None)
            attempted = True
            time.sleep(0.3)

        if attempted:
            attempted_any = True

        if is_sane_price_change(old_val, scraped_val):
            updated[field] = scraped_val
            any_scraped = True
            continue

        if field == "polotno" and found_polotno is not None and is_sane_price_change(old_val, found_polotno):
            updated[field] = found_polotno
            any_scraped = True
            if attempted:
                any_failed = True
            continue

        if attempted:
            any_failed = True
            if old_val is not None:
                updated[field] = old_val
            print(f"[WARN] {updated.get('brand')} {updated.get('model')} поле {field}: scraped={scraped_val}, found={found_polotno}, old={old_val}")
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

    updated["brand"] = pretty_brand(updated.get("brand"))
    updated["model"] = pretty_model(updated.get("model"))
    updated["komplekt"] = compute_komplekt(updated)
    updated["updated_at"] = now_iso

    if any_scraped and not any_failed:
        updated["update_status"] = "parsed"
    elif any_scraped and any_failed:
        updated["update_status"] = "partial_fallback"
    elif attempted_any:
        updated["update_status"] = "fallback"
    else:
        updated["update_status"] = updated.get("update_status") or "seeded"
    return updated


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def run() -> None:
    prev_by_row, prev_by_pair_brand = load_previous_prices_index()
    base_items = load_base_items(prev_by_row, prev_by_pair_brand)
    if not base_items:
        raise RuntimeError("Нет данных в seed_items.json / prices.json")

    fresh_items = [update_item_prices(row, prev_by_row) for row in base_items]
    now_utc = datetime.now(timezone.utc)
    msk_str = datetime.fromtimestamp(now_utc.timestamp() + 3 * 3600, tz=timezone.utc).strftime("%d.%m.%Y %H:%M МСК")

    seed_raw = load_json_safe(SEED_FILE)
    seed_meta = seed_raw.get("meta") if isinstance(seed_raw, dict) and isinstance(seed_raw.get("meta"), dict) else {}

    payload = {
        "meta": {
            "title": "Аналитический дашборд: Сравнение розничных цен на двери (РФ)",
            "brand_reference": "Yurkas",
            "region": "Российская Федерация",
            "size": seed_meta.get("size", "800x2000"),
            "currency": seed_meta.get("currency", "RUB"),
            "last_updated": msk_str,
            "last_updated_utc": now_utc.isoformat(),
            "update_schedule": "Ежедневно в 09:00 МСК (GitHub Actions)",
            "set_formula_label": "Полотно + Коробка + Наличник",
            "data_status": "Автообновление по расписанию",
        },
        "competitors": COMPETITORS_ORDER,
        "brand_urls": BRAND_URLS,
        "items": fresh_items,
    }

    write_json_atomic(PRICES_FILE, payload)
    write_json_atomic(HISTORY_DIR / f"{now_utc.strftime('%Y-%m-%d')}.json", payload)
    print(f"[DONE] Обновлено позиций: {len(fresh_items)} | {msk_str}")


if __name__ == "__main__":
    run()
