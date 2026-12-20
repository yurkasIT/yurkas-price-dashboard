import copy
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
MANUAL_URLS_FILE = DATA_DIR / "manual_urls.json"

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
    "Albero": "https://alberodveri.ru",
}

BRAND_ALIASES = {
    "юркас": "Yurkas", "yurkas": "Yurkas", "vfd": "Yurkas",
    "портика": "Portika", "portika": "Portika",
    "двери нева": "Dveri Neva", "dverineva": "Dveri Neva", "neva": "Dveri Neva",
    "велдорис": "Veldoris", "veldoris": "Veldoris", "velldoris": "Veldoris",
    "браво": "Bravo", "bravo": "Bravo",
    "profildoors": "ProfilDoors", "profiledoors": "ProfilDoors",
    "albero": "Albero", "альберо": "Albero",
}

MODEL_ALIASES = {
    "basic 1": "Бэйсик 1",
    "бэйсик 1": "Бэйсик 1",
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

PLAYWRIGHT_DOMAINS = (
    "portika.ru",
    "dverineva.ru",
    "profildoors.ru",
    "profiledoors.ru",
)

_PW = None
_PW_BROWSER = None


def normalize_text(v) -> str:
    return re.sub(r"\s+", " ", str(v or "").strip().lower().replace("ё", "е"))


def canonical_brand(v) -> str:
    key = normalize_text(v)
    return BRAND_ALIASES.get(key, str(v or "").strip())


def canonical_model_key(v) -> str:
    t = normalize_text(v)
    return MODEL_ALIASES.get(t, str(v or "").strip())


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

    return " ".join(out).strip()[:24]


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
    if item.get("komplekt_is_total") and item.get("komplekt_site"):
        return round(float(item["komplekt_site"]), 2)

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


def load_manual_urls() -> dict:
    raw = load_json_safe(MANUAL_URLS_FILE)
    if not isinstance(raw, dict):
        return {}
    res = {}
    for model_name, brands in raw.items():
        if not isinstance(brands, dict):
            continue
        mkey = canonical_model_key(model_name)
        res[mkey] = {}
        for brand_name, url in brands.items():
            if not url:
                continue
            res[mkey][canonical_brand(brand_name)] = str(url).strip()
    return res


def fetch_soup(url: str, timeout: int = 8) -> BeautifulSoup | None:
    try:
        r = requests.get(normalize_url(url), headers=HEADERS, timeout=timeout)
        if r.status_code == 200 and r.text:
            r.encoding = r.apparent_encoding or "utf-8"
            return BeautifulSoup(r.text, "html.parser")
    except requests.RequestException:
        pass
    return None


def init_playwright():
    global _PW, _PW_BROWSER
    if _PW_BROWSER is not None:
        return _PW_BROWSER
    try:
        from playwright.sync_api import sync_playwright
        _PW = sync_playwright().start()
        _PW_BROWSER = _PW.chromium.launch(headless=True)
        return _PW_BROWSER
    except Exception as exc:
        print(f"[WARN] Playwright недоступен: {exc}")
        return None


def close_playwright():
    global _PW, _PW_BROWSER
    try:
        if _PW_BROWSER is not None:
            _PW_BROWSER.close()
        if _PW is not None:
            _PW.stop()
    except Exception:
        pass
    _PW = None
    _PW_BROWSER = None


def fetch_with_playwright(url: str) -> BeautifulSoup | None:
    browser = init_playwright()
    if not browser:
        return None
    page = None
    try:
        page = browser.new_page(user_agent=HEADERS["User-Agent"])
        page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in ("image", "media", "font")
            else route.continue_(),
        )
        page.goto(normalize_url(url), timeout=15000, wait_until="domcontentloaded")
        page.wait_for_timeout(1800)

        # Для Dveri Neva пробуем выбрать 800*2000, если есть кнопка размера
        try:
            for sel in ("text=800*2000", "text=800×2000", "button:has-text('800')"):
                loc = page.locator(sel).first
                if loc.count() > 0:
                    loc.click(timeout=1500)
                    page.wait_for_timeout(800)
                    break
        except Exception:
            pass

        html = page.content()
        return BeautifulSoup(html, "html.parser")
    except Exception as exc:
        print(f"[WARN] Playwright ошибка {url}: {exc}")
        return None
    finally:
        try:
            if page:
                page.close()
        except Exception:
            pass


def get_soup_for_url(url: str) -> BeautifulSoup | None:
    soup = fetch_soup(url)
    domain = urlparse(normalize_url(url)).hostname or ""

    def needs_pw():
        return any(d in domain for d in PLAYWRIGHT_DOMAINS)

    if needs_pw():
        # для JS-сайтов сразу пробуем браузер, если статический HTML пуст или без цены
        static_price = extract_price_from_soup(soup) if soup else None
        if not soup or not static_price:
            pw_soup = fetch_with_playwright(url)
            if pw_soup:
                return pw_soup
    return soup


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
                for k in ("price", "lowPrice", "highPrice"):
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

    text = soup.get_text(" ", strip=True)
    for pat in (
        r"([\d\s]{4,10}(?:[.,]\d{2})?)\s*(?:₽|руб)",
    ):
        for m in re.finditer(pat, text, re.I):
            ctx = text[max(0, m.start() - 25):m.end() + 25].lower()
            if any(bad in ctx for bad in ("/мес", "в месяц", "кредит", "рассрочк", "доставка", "сплит")):
                continue
            v = parse_price(m.group(1))
            if v:
                return v
    return None


def extract_image_from_soup(soup: BeautifulSoup, base_url: str) -> str:
    if not soup:
        return ""
    candidates = []
    og = soup.select_one('meta[property="og:image"]')
    if og and og.get("content"):
        candidates.append(og["content"].strip())

    for img in soup.select(
        ".product-detail__gallery img, .product-gallery img, .gallery img, "
        ".product img, .product-card img, main img"
    ):
        if img and img.get("src"):
            candidates.append(img["src"].strip())

    for cand in candidates:
        if not cand or cand.startswith("data:"):
            continue
        low = cand.lower()
        if any(bad in low for bad in ("logo", "icon", "sprite", "banner", "credit.jpg", "placeholder")):
            continue
        if cand.startswith("//"):
            cand = "https:" + cand
        elif cand.startswith("/"):
            p = urlparse(base_url)
            cand = f"{p.scheme}://{p.netloc}{cand}"
        return cand
    return ""


def scrape_yurkas_page(url: str) -> dict:
    soup = get_soup_for_url(url)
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

    img = extract_image_from_soup(soup, url)
    if img:
        out["image_url"] = img
    return out


def update_item(seed_row: dict, manual_urls: dict, prev_item: dict) -> dict:
    row = copy.deepcopy(seed_row)

    # render_url (рендер сбоку) сохраняем из seed / предыдущего файла
    if not row.get("render_url") and prev_item.get("render_url"):
        row["render_url"] = prev_item["render_url"]

    row["brand"] = canonical_brand(row.get("brand"))
    row["model"] = pretty_model(row.get("model"))

    y_model_key = canonical_model_key(row.get("yurkas_model"))
    brand = row["brand"]

    manual_url = manual_urls.get(y_model_key, {}).get(brand, "")
    if manual_url:
        row["url"] = manual_url
    elif not row.get("url"):
        row["url"] = ""

    # рендер/картинка из предыдущего запуска
    if not row.get("image_url") and prev_item.get("image_url"):
        row["image_url"] = prev_item["image_url"]

    row.setdefault("korobka_is_total", False)
    row.setdefault("nalichnik_is_total", False)

    status = "seeded"

    # если аналога нет (Bravo) — оставляем данные Excel/seed
    if not manual_url:
        row["update_status"] = "no_analog"
        row["komplekt"] = compute_komplekt(row)
        row["updated_at"] = datetime.now(timezone.utc).isoformat()
        return row

    if brand == "Yurkas":
        scraped = scrape_yurkas_page(manual_url)
        if scraped.get("polotno"):
            row["polotno"] = scraped["polotno"]
            status = "parsed"
        if scraped.get("korobka"):
            row["korobka"] = scraped["korobka"]
            row["korobka_is_total"] = bool(scraped.get("korobka_is_total", True))
        if scraped.get("nalichnik"):
            row["nalichnik"] = scraped["nalichnik"]
            row["nalichnik_is_total"] = bool(scraped.get("nalichnik_is_total", True))
        if scraped.get("image_url"):
            row["image_url"] = scraped["image_url"]

    else:
        soup = get_soup_for_url(manual_url)
        live_price = extract_price_from_soup(soup) if soup else None
        page_text = soup.get_text(" ", strip=True).lower() if soup else ""

        if soup:
            img = extract_image_from_soup(soup, manual_url)
            if img:
                row["image_url"] = img

        is_set_price = any(
            x in page_text
            for x in (
                "цена комплекта",
                "готовый комплект",
                "комплект двери",
                "в набор входит",
                "итого",
            )
        )

        if live_price and is_set_price:
            row["komplekt_is_total"] = True
            row["komplekt_site"] = live_price
            row["polotno"] = live_price
            row["korobka"] = 0
            row["nalichnik"] = 0
            status = "parsed_set"
        elif live_price:
            row["polotno"] = live_price
            status = "parsed"
        else:
            # fallback: оставляем прошлые значения, если сайт не отдал цену
            for field in ("polotno", "korobka", "nalichnik", "dobor_100"):
                if prev_item.get(field) is not None:
                    row[field] = prev_item[field]
            status = "fallback"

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

    prev_raw = load_json_safe(PRICES_FILE)
    prev_items = prev_raw.get("items") if isinstance(prev_raw, dict) else []
    prev_by_key = {}
    for it in prev_items or []:
        if not isinstance(it, dict):
            continue
        k = (canonical_model_key(it.get("yurkas_model")), canonical_brand(it.get("brand")))
        prev_by_key[k] = it

    manual_urls = load_manual_urls()
    fresh = []
    for seed_row in seed_items:
        k = (
            canonical_model_key(seed_row.get("yurkas_model")),
            canonical_brand(seed_row.get("brand")),
        )
        fresh.append(update_item(seed_row, manual_urls, prev_by_key.get(k, {})))

    close_playwright()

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
            "set_formula_label": "Полотно + 2,5 × Коробка + 5 × Наличник (добор не входит)",
            "data_status": "Автообновление по ручным ссылкам",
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
