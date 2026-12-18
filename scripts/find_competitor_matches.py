import json
import re
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlparse
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SEED_FILE = DATA_DIR / "seed_items.json"
OUT_FILE = DATA_DIR / "competitors_found.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}

BRANDS = {
    "Портика": {
        "out": "Portika",
        "domains": ["portika.ru"],
        "searches": [
            "https://portika.ru/search/?q={q}",
            "https://portika.ru/?s={q}",
            "https://portika.ru/search/?query={q}",
        ],
        "sitemaps": ["https://portika.ru/sitemap.xml"],
    },
    "Двери Нева": {
        "out": "DveriNeva",
        "domains": ["dverineva.ru"],
        "searches": [
            "https://dverineva.ru/search/?q={q}",
            "https://dverineva.ru/?s={q}",
            "https://dverineva.ru/search/?query={q}",
        ],
        "sitemaps": ["https://dverineva.ru/sitemap.xml"],
    },
    "Велдорис": {
        "out": "Velldoris",
        "domains": ["veldoris.ru", "velldoris.net"],
        "searches": [
            "https://veldoris.ru/search/?q={q}",
            "https://velldoris.net/search/?q={q}",
            "https://veldoris.ru/?s={q}",
            "https://velldoris.net/?s={q}",
        ],
        "sitemaps": [
            "https://veldoris.ru/sitemap.xml",
            "https://velldoris.net/sitemap.xml",
        ],
    },
    "Браво": {
        "out": "Bravo",
        "domains": ["dveribravo.ru"],
        "searches": [
            "https://dveribravo.ru/search/?q={q}",
            "https://dveribravo.ru/?s={q}",
            "https://dveribravo.ru/search/?query={q}",
        ],
        "sitemaps": ["https://dveribravo.ru/sitemap.xml"],
    },
    "ProfilDoors": {
        "out": "ProfilDoors",
        "domains": ["profildoors.ru"],
        "searches": [
            "https://profildoors.ru/search/?q={q}",
            "https://profildoors.ru/?s={q}",
            "https://profildoors.ru/search/?query={q}",
        ],
        "sitemaps": ["https://profildoors.ru/sitemap.xml"],
    },
    "ALBERO": {
        "out": "Albero",
        "domains": ["albero-doors.ru", "двериальберо.рф"],
        "searches": [
            "https://albero-doors.ru/search/?q={q}",
            "https://двериальберо.рф/search/?q={q}",
            "https://двериальберо.рф/?s={q}",
        ],
        "sitemaps": [
            "https://albero-doors.ru/sitemap.xml",
            "https://двериальберо.рф/sitemap.xml",
        ],
    },
}

CYR2LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

WORD_MAP = {
    "порта": "porta", "лайн": "lain", "лайм": "lain", "линия": "line",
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

BRAND_DISPLAY = {
    "юркас": "Yurkas", "yurkas": "Yurkas",
    "портика": "Portika", "portika": "Portika",
    "двери нева": "Dveri Neva", "dverineva": "Dveri Neva",
    "велдорис": "Veldoris", "veldoris": "Veldoris", "velldoris": "Veldoris",
    "браво": "Bravo", "bravo": "Bravo",
    "profildoors": "ProfilDoors",
    "albero": "Albero", "альберо": "Albero",
}

_SITEMAP_CACHE: dict[str, list[str]] = {}
_SOUP_CACHE: dict[str, BeautifulSoup | None] = {}


def pretty_brand(brand: str) -> str:
    key = re.sub(r"\s+", " ", str(brand or "").strip().lower())
    return BRAND_DISPLAY.get(key, str(brand or "").strip())


def _word_to_latin(word: str) -> str:
    low = word.lower().replace("ё", "е")
    if low in WORD_MAP:
        mapped = WORD_MAP[low]
        return mapped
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
        elif lat in ("al", "ab", "abs", "kr", "neo", "gf"):
            lat = lat.upper() if lat in ("al", "ab", "abs", "kr") else lat.capitalize()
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


def parse_price(raw) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return v if v > 0 else None
    s = str(raw)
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
        return v if 500 <= v <= 500000 else None
    except ValueError:
        return None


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


def fetch_soup(url: str, timeout: int = 20) -> BeautifulSoup | None:
    req_url = normalize_url(url)
    if req_url in _SOUP_CACHE:
        return _SOUP_CACHE[req_url]
    try:
        r = requests.get(req_url, headers=HEADERS, timeout=timeout)
        if r.status_code == 200 and r.text:
            r.encoding = r.apparent_encoding or "utf-8"
            soup = BeautifulSoup(r.text, "html.parser")
            _SOUP_CACHE[req_url] = soup
            return soup
    except requests.RequestException:
        pass
    # Playwright fallback, если сайт блокирует requests или рендерит через JS
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(user_agent=HEADERS["User-Agent"])
            page.goto(req_url, timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            html = page.content()
            browser.close()
        soup = BeautifulSoup(html, "html.parser")
        _SOUP_CACHE[req_url] = soup
        return soup
    except Exception:
        _SOUP_CACHE[req_url] = None
        return None


def extract_price(soup: BeautifulSoup) -> float | None:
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
        '.product-price:not(.old)', '.price:not(.old)', '.price-value',
        '.product__price', '.detail-price', '.item-price', '.price__value',
        '.woocommerce-Price-amount', '[data-price]',
    ):
        for el in soup.select(sel):
            cls = " ".join(el.get("class") or []).lower()
            if any(x in cls for x in ("old", "strike", "through", "credit")):
                continue
            raw = el.get("content") or el.get("data-price") or el.get_text(" ", strip=True)
            v = parse_price(raw)
            if v:
                return v

    text = soup.get_text(" ", strip=True)
    for pat in (
        r"Итого[:\s]*([\d\s]{3,10}(?:[.,]\d{2})?)\s*(?:₽|руб)",
        r"(?:цена|стоимость)[^\d]{0,30}([\d\s]{3,10}(?:[.,]\d{2})?)\s*(?:₽|руб)",
        r"([\d\s]{4,10})\s*(?:₽|руб\.?)",
    ):
        for m in re.finditer(pat, text, re.I):
            ctx = text[max(0, m.start()-25):m.end()+25].lower()
            if any(bad in ctx for bad in ("/мес", "в месяц", "кредит", "рассрочк", "доставка")):
                continue
            v = parse_price(m.group(1))
            if v:
                return v
    return None


def extract_image(soup: BeautifulSoup, base_url: str) -> str:
    if not soup:
        return ""
    og = soup.select_one('meta[property="og:image"]')
    if og and og.get("content"):
        return urljoin(base_url, og["content"])
    for sel in ("main img", ".product img", ".product-detail img", "img"):
        img = soup.select_one(sel)
        if img and img.get("src"):
            cand = urljoin(base_url, img["src"])
            if "credit.jpg" not in cand.lower():
                return cand
    return ""


def tokenize_model(text: str) -> list[str]:
    lat = ""
    for ch in str(text or "").lower().replace("ё", "е"):
        if ch in CYR2LAT:
            lat += WORD_MAP.get(ch, "") if ch in WORD_MAP else CYR2LAT[ch]
        else:
            lat += ch
    # предварительно заменяем слова
    raw_words = re.findall(r"[a-zа-я0-9]+", str(text or "").lower().replace("ё", "е"))
    words = []
    for w in raw_words:
        if w in WORD_MAP:
            m = WORD_MAP[w]
            if m:
                words.append(m)
        else:
            wl = "".join(CYR2LAT.get(c, c) for c in w)
            words.append(wl)
    tokens = []
    for w in words:
        # дробим смешанные 4ab -> 4, ab; 100z -> 100, z; dz50 -> dz, 50
        parts = re.findall(r"\d+|[a-z]+", w)
        for p in parts:
            if p and p not in {"dver", "dveri", "mezhkomnatnaya", "seriya", "porta"}:
                tokens.append(p)
            elif p == "porta":
                tokens.append(p)
    # добавляем алиасы
    expanded = set(tokens)
    if "lain" in expanded:
        expanded.add("line")
    if "line" in expanded:
        expanded.add("lain")
    if "av" in expanded:
        expanded.add("ab")
    if "ab" in expanded:
        expanded.add("av")
    return list(expanded)


def model_matches(candidate: str, competitor_model: str) -> bool:
    cand_tokens = set(tokenize_model(candidate))
    if not cand_tokens:
        return False
    for variant in re.split(r"[/|]", competitor_model):
        twords = set(tokenize_model(variant))
        if not twords:
            continue
        if all(t in cand_tokens for t in twords):
            return True
    return False

def is_bad_url(url: str) -> bool:
    p = urlparse(normalize_url(url))
    path = p.path.lower().strip("/")
    if not path:
        return True
    bad_parts = (
        "/search", "filter", "/cart", "/basket", "/personal",
        "/about", "/contacts", "/oplata", "/dostavka", "/blog", "/news",
        "/articles", "/actions", "/sale", ".pdf", ".jpg", ".png", ".doc"
    )
    if any(b in path for b in bad_parts):
        return True
    # Отсекаем только страницу серии без товара
    if re.search(r"(^|/)seriya-[^/]+/?$", path):
        return True
    return False

def get_sitemap_urls(sitemap_url: str, depth: int = 0) -> list[str]:
    if sitemap_url in _SITEMAP_CACHE:
        return _SITEMAP_CACHE[sitemap_url]
    if depth > 2:
        return []
    urls: list[str] = []
    try:
        r = requests.get(normalize_url(sitemap_url), headers=HEADERS, timeout=25)
        if r.status_code != 200 or not r.text:
            _SITEMAP_CACHE[sitemap_url] = []
            return []
        text = r.text
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text, re.I)
        is_index = "<sitemapindex" in text.lower()
        if is_index:
            for loc in locs[:30]:
                urls.extend(get_sitemap_urls(loc, depth + 1))
        else:
            urls.extend(locs)
    except Exception:
        pass
    _SITEMAP_CACHE[sitemap_url] = urls
    return urls


def find_candidates_from_search(brand_cfg: dict, competitor_model: str) -> list[str]:
    q = quote_plus(competitor_model)
    found: list[str] = []
    seen = set()
    for tpl in brand_cfg["searches"]:
        url = tpl.format(q=q)
        soup = fetch_soup(url)
        if not soup:
            continue
        for a in soup.select("a[href]"):
            href = urljoin(url, a["href"])
            norm = normalize_url(href)
            if norm in seen or is_bad_url(norm):
                continue
            host = urlparse(norm).hostname or ""
            if not any(d in host for d in brand_cfg["domains"]):
                continue
            seen.add(norm)
            txt = a.get_text(" ", strip=True)
            if model_matches(f"{txt} {norm}", competitor_model):
                found.insert(0, norm)
            else:
                found.append(norm)
        if found:
            break
        time.sleep(0.3)
    return found


def find_candidates_from_sitemap(brand_cfg: dict, competitor_model: str) -> list[str]:
    all_urls: list[str] = []
    for sm in brand_cfg["sitemaps"]:
        all_urls.extend(get_sitemap_urls(sm))
    matches = []
    for u in all_urls:
        if is_bad_url(u):
            continue
        if model_matches(u, competitor_model):
            matches.append(normalize_url(u))
    return matches[:15]

def verify_and_build(href: str, competitor_model: str) -> dict | None:
    soup = fetch_soup(href)
    if not soup:
        return None

    page_text = soup.get_text(" ", strip=True).lower()
    bad_words = (
        "суперцен", "в набор входит", "акция", "распродажа",
        "новость", "скидка", "специальное предложение"
    )
    if any(w in page_text for w in bad_words):
        return None
    if re.search(r"\b\d{2}\.\d{2}\.\d{4}\b", page_text):
        return None

    h1 = soup.select_one("h1")
    h1_text = h1.get_text(" ", strip=True) if h1 else ""
    title_text = soup.title.get_text(" ", strip=True) if soup.title else ""
    check = f"{h1_text} {title_text} {href}"
    if title_text.lower().startswith("серия"):
        return None
    if not model_matches(check, competitor_model):
        return None
    price = extract_price(soup)
    if not price:
        return None
    short = pretty_model(h1_text or title_text or competitor_model)
    if not short:
        short = pretty_model(competitor_model)
    return {
        "title": short,
        "url": href,
        "polotno": price,
        "image_url": extract_image(soup, href)
    }



def search_product(brand: str, competitor_model: str, used_urls: set[str]) -> dict | None:
    cfg = BRANDS.get(brand)
    if not cfg:
        return None
    cands = find_candidates_from_search(cfg, competitor_model)
    if not cands:
        cands = find_candidates_from_sitemap(cfg, competitor_model)
    else:
        cands.extend(find_candidates_from_sitemap(cfg, competitor_model))

    seen = set()
    for href in cands:
        norm = normalize_url(href)
        if norm in seen or norm in used_urls or is_bad_url(norm):
            continue
        seen.add(norm)
        res = verify_and_build(norm, competitor_model)
        if res:
            return res
        time.sleep(0.3)
    return None

def main():
    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    items = seed.get("items", [])

    tasks: dict[str, list[dict]] = {}
    for row in items:
        if row.get("is_ref"):
            continue
        ym = str(row.get("yurkas_model") or "").strip()
        brand = str(row.get("brand") or "").strip()
        cm = str(row.get("model") or "").strip()
        if ym and brand and cm:
            tasks.setdefault(ym, []).append({"brand": brand, "model": cm})

    result = {"_updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    used_urls_by_brand: dict[str, set[str]] = {}

    for ym, entries in tasks.items():
        result[ym] = {}
        for entry in entries:
            brand = entry["brand"]
            cm = entry["model"]
            out_key = BRANDS.get(brand, {}).get("out", brand)
            used = used_urls_by_brand.setdefault(brand, set())

            found = search_product(brand, cm, used)
            if found:
                norm_url = normalize_url(found["url"])
                used.add(norm_url)
                result[ym][out_key] = found
                print(f"[OK] {ym} -> {brand} ({cm}) => {found['title']} = {found['polotno']}")
            else:
                print(f"[MISS] {ym} -> {brand} ({cm})")
            time.sleep(0.5)

    OUT_FILE.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[DONE] Уникальных моделей: {sum(len(v) for v in result.values() if isinstance(v, dict))}")

if __name__ == "__main__":
    main()
