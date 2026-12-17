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
    "Portika": "https://portika.ru/mezhkomnatnye-dveri/polipropilen-(monochrome)/seriya-porta-z/",
    "Двери Нева": "https://dverineva-nauki.ru/dveri-mejkomnatnie-sklad/",
    "Velldoris": "https://velldoris.net/catalog/mezhkomnatnye-dveri/",
    "Bravo": "https://dveribravo.ru/catalog/mezhkomnatnye-dveri/ekoshpon/",
    "ProfilDoors": "https://doorexmoscow.ru/megkomnatnie-dveri/",
    "Albero": "https://двериальберо.рф/base_mdv_rudv_albero_styleline____0.html",
}

TARGETS = {
    "Dana DZ-50.1 B Alaska": {
        "Portika": ["porta 50", "50.1", "alaska", "бел"],
        "Двери Нева": ["line 2", "line 4", "слоновая кость", "бел", "кромк"],
        "Velldoris": ["техно", "блэк", "белый опал", "кромк"],
        "Bravo": ["bravo-0", "браво-0", "snow", "бел"],
        "ProfilDoors": ["1z", "2z", "эш вайт", "бел"],
        "Albero": ["line 2", "line 1", "эмаль белая"],
    },
    "Geometrica KM 1 Ice": {
        "Portika": ["porta 50", "porta", "alaska", "бел"],
        "Двери Нева": ["line 4", "молдинг", "кромк", "слоновая кость"],
        "Velldoris": ["техно", "молдинг", "белый опал", "эмалюкс"],
        "Bravo": ["bravo", "браво", "кромк", "бел"],
        "ProfilDoors": ["1z", "2z", "3z", "эш вайт"],
        "Albero": ["line 4", "line 3", "эмаль белая"],
    },
    "Atum 7 Black gloss Bianco": {
        "Portika": ["gloss", "стекло", "черн", "глян"],
        "Двери Нева": ["стекло", "черн", "бел", "эмаль"],
        "Velldoris": ["стекло", "лакобель", "черн", "бел"],
        "Bravo": ["gloss", "стекло", "черн", "глян", "бел"],
        "ProfilDoors": ["x", "z", "черн", "стекло", "аляска"],
        "Albero": ["status", "графит", "черн", "бел"],
    },
}


def fetch_html(url: str) -> str:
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


def extract_card_links(catalog_url: str, html: str):
    soup = BeautifulSoup(html, "html.parser")
    links = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full = urljoin(catalog_url, href)
        if full in seen:
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        if len(title) < 4:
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
    if any(p in url.lower() for p in ("item_", "tproduct", "/_", ".html", "dver-")):
        score += 1
    return score


def extract_details(url: str):
    try:
        html = fetch_html(url)
    except Exception as e:
        return {"url": url, "error": str(e)}

    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    title = h1.get_text(" ",
