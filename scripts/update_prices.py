import copy
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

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

COMPETITORS_ORDER = ["Portika", "Dveri Neva", "Veldoris", "Bravo", "ProfilDoors", "Albero"]

BRAND_URLS = {
    "Yurkas": "https://vfd-spb.ru",
    "Portika": "https://portika.ru",
    "Dveri Neva": "https://dverineva.ru",
    "Veldoris": "https://velldoris.net",
    "Bravo": "https://dveribravo.ru",
    "ProfilDoors": "https://profildoors.ru",
    "Albero": "https://albero-doors.ru",
}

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
    "порта": "Porta", "лайн": "LAIN", "лайм": "LAIN",
    "техно": "Techno", "блэк": "Black", "блек": "Black",
    "стайл": "Style", "стейл": "Style", "галант": "Galant",
    "дюплекс": "Duplex", "смарт": "Smart", "альто": "Alto",
    "милана": "Milana", "верона": "Verona", "модерн": "Modern",
    "мегаполис": "Megapolis", "сити": "City", "ария": "Aria",
    "альберо": "Albero", "классика": "Classic", "эмаль": "Emal",
    "глосс": "Gloss", "скинни": "Skinny", "нэо": "Neo", "нео": "Neo",
    "гладкое": "Gladkoe", "абс": "ABS", "ал": "AL", "ав": "AB",
    "кр": "KR", "бэйсик": "Basic",
}


def normalize_text(v) -> str:
    return re.sub(r"\s+", " ", str(v or "").strip().lower().replace("ё", "е"))


def canonical_brand(v) -> str:
    key = normalize_text(v)
    return BRAND_ALIASES.get(key, str(v or "").strip())


def pretty_model(raw: str) -> str:
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    s = re.split(r"\s+(?:цвет|покрытие|кромка|размер|купить)\b", s, flags=re.I)[0]
    s = re.split(r"[,;(]", s)[0]
    s = re.sub(r"^(?:Межкомнатн(?:ая|ые)\s+двер(?:ь|и)|Дверь|Серия)\s*", "", s, flags=re.I)

    words = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+(?:[.\-][A-Za-zА-Яа-яЁё0-9]+)*", s)
    out = []
    for w in words:
        low = w.lower().replace("ё", "е")
        if low in WORD_MAP:
            lat = WORD_MAP[low]
        elif any(ch in CYR2LAT for ch in low):
            lat = "".join(CYR2LAT.get(ch, ch) for ch in low)
            lat = lat[:1].upper() + lat[1:]
        else:
            lat = w
            if lat.isupper() and len(lat) <= 4:
                lat = lat.upper()
            elif lat.islower() and len(lat) > 3:
                lat = lat.capitalize()

        candidate = " ".join(out + [lat])
        if out and len(candidate) > 22:
            break
        out.append(lat)
        if len(out) >= 4:
            break

    res = " ".join(out).strip()
    return res[:24]


def parse_price(raw) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return v if v > 0 else None
    cleaned = re.sub(r"[^\d,.]", "", str(raw))
    if not cleaned:
        return None
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", cleaned):
        cleaned = re.sub(r"[.,]", "", cleaned)
    else:
        cleaned = cleaned.replace(" ", "").replace(",", ".")
    try:
        v = float(cleaned)
        return v if v > 0 else None
    except ValueError:
        return None


def compute_komplekt(item: dict) -> float:
    polotno = float(item.get("polotno") or 0)
    korobka = float(item.get("korobka") or 0)
    nalichnik = float(item.get("nalichnik") or 0)

    k = korobka if item.get("korobka_is_total") else 2.5 * korobka
    n = nalichnik if item.get("nalichnik_is_total") else 5 * nalichnik

    # dobor_100 отображается отдельно и в комплект НЕ входит
    return round(polotno + k + n, 2)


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


def is_root_url(url: str | None) -> bool:
    if not url:
        return True
    p = urlparse(normalize_url(url))
    return p.path.strip("/") == ""


def is_excluded_image(url: str | None) -> bool:
    if not url:
        return True
    return "/images/credit.jpg" in url.lower()


def load_json_safe(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def fetch_soup(url: str, timeout: int = 8) -> BeautifulSoup | None:
    try:
        r = requests.get(normalize_url(url), headers=HEADERS, timeout=timeout)
        if r.status_code == 200 and r.text:
            r.encoding = r.apparent_encoding or "utf-8"
            return BeautifulSoup(r.text, "html.parser")
    except requests.RequestException:
        pass
    return None


def extract_price_from_soup(soup: BeautifulSoup) -> float | None:
    if not soup:
        return None

    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                for k in ("price", "lowPrice"):
                    if k in cur:
                        v = parse_price(cur[k])
                        if v:
                            return v
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)

    for sel in (
        'meta[property="product:price:amount"]',
        'meta[itemprop="price"]',
        '[itemprop="price"]',
        'span.product-detail__prices-value[data-prop-bind-name="mainPrice"]',
        '.product-detail__prices-wrapper > .product-detail__prices-value:not(.product-detail__prices-value--old)',
        '.product-price:not(.old)',
        '.price:not(.old)',
        '.price-value',
        '.product__price',
        '.woocommerce-Price-amount',
        '[data-price]',
    ):
        for el in soup.select(sel):
            cls = " ".join(el.get("class") or []).lower()
            if any(x in cls for x in ("old", "strike", "through")):
                continue
            raw = el.get("content") or el.get("data-price") or el.get_text(" ", strip=True)
            v = parse_price(raw)
            if v:
                return v
    return None


def scrape_yurkas_page(url: str) -> dict:
    soup = fetch_soup(url)
    if not soup:
        return {}
    out = {}

    pol = soup.select_one('span.product-detail__prices-value[data-prop-bind-name="mainPrice"]')
    if pol:
        v = parse_price(pol.get_text(" ", strip=True))
        if v:
            out["polotno"] = v

    kor = soup.select_one(
        '.product-detail__prices-complect-list-item:nth-child(2) .product-detail__prices-complect-list-item-value'
    )
    if kor:
        v = parse_price(kor.get_text(" ", strip=True))
        if v:
            out["korobka"] = v
            out["korobka_is_total"] = True

    nal = soup.select_one(
        '.product-detail__prices-complect-list-item:nth-child(3) .product-detail__prices-complect-list-item-value'
    )
    if nal:
        v = parse_price(nal.get_text(" ", strip=True))
        if v:
            out["nalichnik"] = v
            out["nalichnik_is_total"] = True

    return out


def load_found_map() -> dict:
    raw = load_json_safe(COMPETITORS_FOUND_FILE)
    if not isinstance(raw, dict):
        return {}
    res = {}
    for ym, brands in raw.items():
        if str(ym).startswith("_") or not isinstance(brands, dict):
            continue
        y_norm = normalize_text(ym)
        for bkey, data in brands.items():
            if not isinstance(data, dict):
                continue
            res[(y_norm, canonical_brand(bkey))] = data
    return res


def update_item(seed_row: dict, found_map: dict) -> dict:
    row = copy.deepcopy(seed_row)
    row["brand"] = canonical_brand(row.get("brand"))
    row["model"] = pretty_model(row.get("model"))

    ym = normalize_text(row.get("yurkas_model"))
    brand = row["brand"]
    found = found_map.get((ym, brand), {})

    # URL: если нашли прямую карточку — ставим её; если нет — не удаляем сайт, а оставляем основной домен
    found_url = str(found.get("url") or "").strip()
    if found_url:
        row["url"] = found_url
    elif not row.get("url"):
        row["url"] = BRAND_URLS.get(brand, "")

    if found.get("title"):
        row["model"] = pretty_model(found["title"])

    if found.get("image_url") and not is_excluded_image(found["image_url"]):
        row["image_url"] = found["image_url"]

    # По умолчанию цены из Excel считаются за 1 шт (умножаем на 2.5 и 5)
    row.setdefault("korobka_is_total", False)
    row.setdefault("nalichnik_is_total", False)

    status = "seeded"

    if brand == "Yurkas" and row.get("url"):
        scraped = scrape_yurkas_page(row["url"])
        if scraped.get("polotno"):
            row["polotno"] = scraped["polotno"]
            status = "parsed"
        if scraped.get("korobka"):
            row["korobka"] = scraped["korobka"]
            row["korobka_is_total"] = bool(scraped.get("korobka_is_total", True))
        if scraped.get("nalichnik"):
            row["nalichnik"] = scraped["nalichnik"]
            row["nalichnik_is_total"] = bool(scraped.get("nalichnik_is_total", True))

    elif brand != "Yurkas":
        live_price = None
        page_text = ""
        if row.get("url"):
            soup = fetch_soup(row["url"])
            if soup:
                page_text = soup.get_text(" ", strip=True).lower()
                live_price = extract_price_from_soup(soup)

        is_set_price = any(
            x in page_text
            for x in ("цена комплекта", "готовый комплект", "в набор входит")
        )

        if live_price and is_set_price:
            # Цена указана сразу за комплект — не умножаем коробку и наличник
            row["polotno"] = live_price
            row["korobka"] = 0
            row["nalichnik"] = 0
            row["korobka_is_total"] = True
            row["nalichnik_is_total"] = True
            status = "set_price"
        elif live_price:
            row["polotno"] = live_price
            status = "parsed"
        elif found.get("polotno"):
            row["polotno"] = float(found["polotno"])
            status = "partial_fallback"

    row["komplekt"] = compute_komplekt(row)
    row["updated_at"] = datetime.now(timezone.utc).isoformat()
    row["update_status"] = status
    return row


def write_json_atomic(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def run():
    seed_raw = load_json_safe(SEED_FILE)
    seed_items = seed_raw.get("items") if isinstance(seed_raw, dict) else []
    if not seed_items:
        raise RuntimeError("Нет data/seed_items.json")

    found_map = load_found_map()
    fresh = [update_item(r, found_map) for r in seed_items]

    now_utc = datetime.now(timezone.utc)
    msk_str = datetime.fromtimestamp(now_utc.timestamp() + 3 * 3600, tz=timezone.utc).strftime(
        "%d.%m.%Y %H:%M МСК"
    )

    payload = {
        "meta": {
            "title": "Аналитический дашборд: Сравнение розничных цен на двери (РФ)",
            "brand_reference": "Yurkas",
            "region": "Российская Федерация",
            "size": "800x2000",
            "currency": "RUB",
            "last_updated": msk_str,
            "last_updated_utc": now_utc.isoformat(),
            "update_schedule": "Ежедневно в 09:00 МСК (GitHub Actions)",
            "set_formula_label": "Полотно + 2,5 × Коробка + 5 × Наличник",
            "data_status": "Автообновление по расписанию",
        },
        "competitors": COMPETITORS_ORDER,
        "brand_urls": BRAND_URLS,
        "items": fresh,
    }

    write_json_atomic(PRICES_FILE, payload)
    write_json_atomic(HISTORY_DIR / f"{now_utc.strftime('%Y-%m-%d')}.json", payload)
    print(f"[DONE] Обновлено позиций: {len(fresh)} | {msk_str}")


if __name__ == "__main__":
    run()
