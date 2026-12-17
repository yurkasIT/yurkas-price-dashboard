import json
import re
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except ImportError:
    HAS_CFFI = False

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
    "Portika": "https://portika.ru/mezhkomnatnyie-dveri/polipropilen-(monochrome)/seriya-porta-z/",
    "Двери Нева": "https://dverineva-nauki.ru/sitemap.xml",
    "Velldoris": "https://velldoris.net/catalog/mezhkomnatnye-dveri/",
    "Bravo": "https://dveribravo.ru/catalog/mezhkomnatnye-dveri/ekoshpon/",
    "ProfilDoors": "https://doorexmoscow.ru/megkomnatnie-dveri/",
    "Albero": "https://двериальберо.рф/base_mdv_rudv_albero_styleline____0.html",
}

BAD_IMG_PARTS = (
    "logo", "icon", "svg", "banner", "avatar",
    "mc.yandex", "social-cover", "pixel", "counter", "albero.gif",
)
BAD_LINK_PARTS = {
    "ProfilDoors": ("vxodnie", "geleznie", "massiv", "casaporte"),
}

REQUIRED_LINK_PARTS = {
    "ProfilDoors": ("profil-doors", "profildoors"),
}

TARGETS = {
    "Dana DZ-50.1 B Alaska": {
        "Portika": ["porta-50", "porta 50", "alaska", "бел"],
        "Двери Нева": ["line", "слоновая", "бел", "kромк", "dver"],
        "Velldoris": ["техно", "блэк", "белый опал", "кромк"],
        "Bravo": ["bravo-0", "браво-0", "snow", "бел"],
        "ProfilDoors": ["1z", "2z", "эш-вайт", "эш вайт", "white"],
        "Albero": ["line 2", "line 1", "эмаль белая"],
    },
    "Geometrica KM 1 Ice": {
        "Portika": ["porta-50", "porta", "alaska", "бел"],
        "Двери Нева": ["line-4", "line", "молдинг", "слоновая"],
        "Velldoris": ["техно", "молдинг", "белый опал", "эмалюкс"],
        "Bravo": ["bravo", "браво", "кромк", "бел"],
        "ProfilDoors": ["1z", "2z", "3z", "эш-вайт", "white"],
        "Albero": ["line 4", "line 3", "эмаль белая"],
    },
    "Atum 7 Black gloss Bianco": {
        "Portika": ["gloss", "стекло", "черн", "глян", "black"],
        "Двери Нева": ["стекло", "черн", "бел", "эмаль"],
        "Velldoris": ["галант", "стекло", "лакобель", "черн", "бел"],
        "Bravo": ["gloss", "стекло", "черн", "глян", "бел"],
        "ProfilDoors": ["1z", "2z", "3z", "x", "черн", "аляск"],
        "Albero": ["line 4", "line 3", "status", "графит", "черн"],
    },
}


def fetch_html(url: str, use_cffi: bool = False) -> str:
    if use_cffi and HAS_CFFI:
        resp = cffi_requests.get(url, impersonate="chrome", headers=HEADERS, timeout=25)
        resp.raise_for_status()
        return resp.text
    session = requests.Session()
    resp = session.get(url, headers=HEADERS, timeout=20, allow_redirects=True)
    resp.raise_for_status()
    return resp.text


def parse_price(text: str):
    if not text:
        return None
    m = re.search(r"(\d[\d\s\u00a0]{2,})\s*(?:₽|руб|р\.)", text, re.I)
    if not m:
        return None
    val = int(re.sub(r"[^\d]", "", m.group(1)))
    return val if 1500 <= val <= 100000 else None


def extract_sitemap_links(xml_text: str):
    links = []
    for loc in re.findall(r"<loc>(.*?)</loc>", xml_text):
        u = loc.strip()
        if u:
            slug = u.rstrip("/").split("/")[-1].replace("-", " ")
            links.append((slug, u))
    return links


def extract_card_links(comp_name: str, catalog_url: str, html: str):
    if catalog_url.endswith(".xml"):
        return extract_sitemap_links(html)

    soup = BeautifulSoup(html, "html.parser")
    links = []
    seen = set()
    bad_parts = BAD_LINK_PARTS.get(comp_name, ())
    req_parts = REQUIRED_LINK_PARTS.get(comp_name, ())
    root_match = re.match(r"^(https?://[^/]+/)", catalog_url)
    root_url = root_match.group(1) if root_match else catalog_url

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue

        if href.startswith("http"):
            full = href
        elif href.startswith("/"):
            full = urljoin(root_url, href.lstrip("/"))
        else:
            full = urljoin(root_url, href)

        full_low = full.lower()
        if full in seen:
            continue
        if any(b in full_low for b in bad_parts):
            continue
        if req_parts and not any(r in full_low for r in req_parts):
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

def is_good_img(src: str) -> bool:
    if not src:
        return False
    low = src.lower()
    return not any(bad in low for bad in BAD_IMG_PARTS)


def extract_details(url: str, use_cffi: bool = False):
    try:
        html = fetch_html(url, use_cffi=use_cffi)
    except Exception as e:
        return {"url": url, "error": str(e)}

    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    title = (
        h1.get_text(" ", strip=True)
        if h1
        else (soup.title.get_text(strip=True) if soup.title else None)
    )
    text = soup.get_text(" ", strip=True)
    polotno = parse_price(text)

    img_url = None
    og_img = soup.find("meta", property="og:image")
    if og_img and is_good_img(og_img.get("content", "")):
        img_url = urljoin(url, og_img["content"])
    else:
        for img in soup.find_all("img", src=True):
            src = img["src"]
            if not is_good_img(src):
                continue
            img_url = urljoin(url, src)
            break

    return {
        "title": title,
        "url": url,
        "polotno": polotno,
        "image_url": img_url,
    }

def main():
    catalog_cache = {}
    for comp_name, cat_url in CATALOGS.items():
        use_cffi = comp_name == "Bravo"
        try:
            html = fetch_html(cat_url, use_cffi=use_cffi)
            catalog_cache[comp_name] = extract_card_links(comp_name, cat_url, html)
        except Exception as e:
            catalog_cache[comp_name] = {"error": str(e)}

    results = {}
    for model_name, comp_keywords in TARGETS.items():
        results[model_name] = {}
        for comp_name, keywords in comp_keywords.items():
            cached = catalog_cache.get(comp_name)
            if isinstance(cached, dict) and "error" in cached:
                results[model_name][comp_name] = {"error": cached["error"]}
                continue
            if not cached:
                results[model_name][comp_name] = None
                continue

            ranked = sorted(
                ((score_link(t, u, keywords), t, u) for t, u in cached),
                key=lambda x: x[0],
                reverse=True,
            )
            best_score, _, best_url = ranked[0]
            if best_score <= 0:
                results[model_name][comp_name] = None
                continue

            use_cffi = comp_name == "Bravo"
            results[model_name][comp_name] = extract_details(best_url, use_cffi=use_cffi)

    out_path = Path("data/competitors_found.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
