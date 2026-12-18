from datetime import datetime, timezone
import json
import re
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}

CATALOGS = {
    "Портика": "https://portika.ru/mezhkomnatnyie-dveri/polipropilen-(monochrome)/seriya-porta-z/",
    "Велдорис": "https://velldoris.net/catalog/mezhkomnatnye-dveri/",
    "ALBERO": "https://двериальберо.рф/base_mdv_rudv_albero_styleline____0.html",
}

BAD_IMG_PARTS = (
    "logo", "icon", "svg", "banner", "baneri", "avatar",
    "mc.yandex", "social-cover", "pixel", "counter",
    "albero.gif", "prazdniki", "elka", "ruchka", "colors",
    "/images/credit.jpg",
)

# Укажи сюда актуальные pair_id из data/seed_items.json для каждой эталонной модели
MODEL_PAIR_IDS = {
    "Dana DZ-50.1 B Alaska": 7,
    "Geometrica KM 1 Ice": 8,
    "Atum 7 Black gloss Bianco": 1,
}

TARGETS = {
    "Dana DZ-50.1 B Alaska": {
        "Портика": ["porta-50", "porta 50", "alaska", "бел"],
        "Велдорис": ["техно", "блэк", "белый опал", "кромк"],
        "ALBERO": ["line 2", "line 1", "эмаль белая"],
    },
    "Geometrica KM 1 Ice": {
        "Портика": ["porta-50", "porta", "alaska", "бел"],
        "Велдорис": ["техно", "молдинг", "белый опал", "эмалюкс"],
        "ALBERO": ["line 4", "line 3", "эмаль белая"],
    },
    "Atum 7 Black gloss Bianco": {
        "Портика": ["gloss", "стекло", "черн", "глян", "black"],
        "Велдорис": ["галант", "стекло", "лакобель", "черн", "бел"],
        "ALBERO": ["line 4", "line 3", "status", "графит", "черн"],
    },
}


def fetch_html(url: str) -> str:
    session = requests.Session()
    resp = session.get(url, headers=HEADERS, timeout=20, allow_redirects=True)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def parse_price(text: str | None):
    if not text:
        return None
    m = re.search(r"(\d[\d\s\u00a0]{2,})\s*(?:₽|руб|р\.)", text, re.I)
    if not m:
        return None
    val = int(re.sub(r"[^\d]", "", m.group(1)))
    return val if 1500 <= val <= 100000 else None


def extract_card_links(catalog_url: str, html: str):
    soup = BeautifulSoup(html, "html.parser")
    links = []
    seen = set()
    root_match = re.match(r"^(https?://[^/]+/)", catalog_url)
    root_url = root_match.group(1) if root_match else catalog_url

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full = href if href.startswith("http") else urljoin(root_url, href.lstrip("/"))
        if full in seen:
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        if len(title) < 3:
            continue
        seen.add(full)
        links.append((title, full))
    return links


def score_link(title: str, url: str, keywords: list[str]) -> int:
    hay = f"{title} {url}".lower()
    score = 0
    for kw in keywords:
        if kw.lower() in hay:
            score += 2
    if any(p in url.lower() for p in ("item_", "tproduct", "/_", ".html", "dver-", "porta-")):
        score += 1
    if any(bad in hay for bad in ("1x", "орех", "венге", "дуб-беленый")):
        score -= 4
    return score


def is_good_img(src: str | None) -> bool:
    if not src:
        return False
    low = src.lower()
    return not any(bad in low for bad in BAD_IMG_PARTS)


def extract_details(url: str):
    try:
        html = fetch_html(url)
    except Exception as e:
        return {"url": url, "error": str(e)}

    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    title = (
        h1.get_text(" ", strip=True)
        if h1
        else (soup.title.get_text(strip=True) if soup.title else None)
    )
    polotno = parse_price(soup.get_text(" ", strip=True))

    img_url = None
    og_img = soup.find("meta", property="og:image")
    if og_img and is_good_img(og_img.get("content", "")):
        img_url = urljoin(url, og_img["content"])
    else:
        for img in soup.find_all("img", src=True):
            if is_good_img(img["src"]):
                img_url = urljoin(url, img["src"])
                break

    return {
        "title": title,
        "url": url,
        "polotno": polotno,
        "image_url": img_url,
    }


def index_previous_items(prev_raw) -> dict[tuple[str, str], dict]:
    entries = []
    if isinstance(prev_raw, dict):
        if isinstance(prev_raw.get("items"), list):
            entries = prev_raw["items"]
        else:
            for model_name, brands in prev_raw.items():
                if model_name.startswith("_") or not isinstance(brands, dict):
                    continue
                pair_id = MODEL_PAIR_IDS.get(model_name)
                for brand, payload in brands.items():
                    if isinstance(payload, dict):
                        entries.append({
                            "pair_id": pair_id,
                            "brand": brand,
                            "model": payload.get("title") or payload.get("model"),
                            "url": payload.get("url"),
                            "polotno": payload.get("polotno"),
                            "image_url": payload.get("image_url"),
                        })
    elif isinstance(prev_raw, list):
        entries = prev_raw

    index = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        key = (
            str(item.get("pair_id") or "").strip(),
            str(item.get("brand") or "").strip().lower(),
        )
        if key[0] and key[1]:
            index[key] = item
    return index


def main():
    out_path = Path("data/competitors_found.json")
    prev_raw = {}
    if out_path.exists():
        try:
            prev_raw = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            prev_raw = {}

    prev_index = index_previous_items(prev_raw)

    catalog_cache = {}
    for comp_name, cat_url in CATALOGS.items():
        try:
            catalog_cache[comp_name] = extract_card_links(cat_url, fetch_html(cat_url))
        except Exception as e:
            catalog_cache[comp_name] = {"error": str(e)}

    items = []
    for model_name, comp_keywords in TARGETS.items():
        pair_id = MODEL_PAIR_IDS.get(model_name)
        for comp_name, keywords in comp_keywords.items():
            key = (str(pair_id or "").strip(), comp_name.strip().lower())
            prev_item = prev_index.get(key, {})
            cached = catalog_cache.get(comp_name)
            fresh = None

            if isinstance(cached, list) and cached:
                ranked = sorted(
                    ((score_link(t, u, keywords), t, u) for t, u in cached),
                    key=lambda x: x[0],
                    reverse=True,
                )
                best_score, _, best_url = ranked[0]
                if best_score > 0:
                    details = extract_details(best_url)
                    if "error" not in details:
                        fresh = details

            record = {
                "pair_id": pair_id,
                "reference_model": model_name,
                "brand": comp_name,
                "model": (fresh or {}).get("title") or prev_item.get("model") or model_name,
                "url": (fresh or {}).get("url") or prev_item.get("url") or "",
                "polotno": (fresh or {}).get("polotno") or prev_item.get("polotno"),
                "image_url": (fresh or {}).get("image_url") or prev_item.get("image_url") or "",
            }
            for extra in ("korobka", "nalichnik", "dobor_100", "scrape"):
                if prev_item.get(extra) is not None:
                    record[extra] = prev_item[extra]
            items.append(record)

    payload = {
        "_updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "items": items,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
