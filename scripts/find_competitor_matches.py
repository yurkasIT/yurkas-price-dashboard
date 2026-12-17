import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT_DIR / "data" / "competitors_found.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}

# Настоящие названия конкурентов и шаблоны поиска по их сайтам
COMPETITORS = {
    "Portika": "https://portika.ru/search/?q={q}",
    "Двери Нева": "https://dverineva.ru/search/?q={q}",
    "Velldoris": "https://veldoris.ru/search/?q={q}",
    "Bravo": "https://dveribravo.ru/search/?q={q}",
    "ProfilDoors": "https://profildoors.ru/search/?q={q}",
    "Albero": "https://albero-doors.ru/search/?q={q}",
}

# Строгие поисковые запросы под каждую модель Юркас / VFD (только прямые аналоги по стилю и конструктиву)
SEARCH_MAP = {
    "Dana DZ-50.1 B Alaska": {
        "Portika": "Porta 50.1",
        "Двери Нева": "LINE 2 черный молдинг",
        "Velldoris": "черная кромка молдинг",
        "Bravo": "Браво 22",
        "ProfilDoors": "11 PE",
        "Albero": "Лайн 2",
    },
    "Geometrica KM 1 Ice": {
        "Portika": "Porta 50",
        "Двери Нева": "LINE 1",
        "Velldoris": "молдинг черный",
        "Bravo": "черная кромка",
        "ProfilDoors": "1.8P",
        "Albero": "Лайн 4",
    },
    "Urban 1 V Emalex Ice": {
        "Portika": "Porta 50",
        "Двери Нева": "ЛАЙН 4",
        "Velldoris": "Техно",
        "Bravo": "Porta Z",
        "ProfilDoors": "1Z",
        "Albero": "Сити",
    },
    "Atum 7 Black gloss Bianco": {
        "Portika": "царговая черный глянец",
        "Двери Нева": "царговая черное стекло",
        "Velldoris": "царговая лакобель",
        "Bravo": "царговая стекло черное",
        "ProfilDoors": "1U",
        "Albero": "Экошпон черное стекло",
    },
}


def parse_price(text: str | None) -> float | None:
    if not text:
        return None
    cleaned = re.sub(r"[^\d,.]", "", text).replace(",", ".")
    parts = cleaned.split(".")
    if len(parts) > 2:
        cleaned = "".join(parts[:-1]) + "." + parts[-1]
    try:
        val = float(cleaned)
        return val if val >= 2000 else None
    except ValueError:
        return None


def find_first_product(search_url: str, base_site: str) -> dict | None:
    try:
        r = requests.get(search_url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        r.encoding = r.apparent_encoding or "utf-8"
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception as exc:
        return {"error": str(exc)}

    for a in soup.select("a[href]"):
        href = a.get("href", "")
        title = a.get_text(" ", strip=True)
        if not title or len(title) < 4:
            continue
        if any(k in href.lower() for k in ("/catalog/", "/product/", "/door/", "/item/", "/dveri/")):
            full_url = urljoin(base_site, href)
            # Забираем цену и рендер с самой карточки товара
            try:
                pr = requests.get(full_url, headers=HEADERS, timeout=20)
                pr.raise_for_status()
                pr.encoding = pr.apparent_encoding or "utf-8"
                psoup = BeautifulSoup(pr.text, "html.parser")
                og_img = psoup.select_one('meta[property="og:image"]')
                image_url = urljoin(full_url, og_img["content"]) if og_img and og_img.get("content") else None
                price_el = psoup.select_one('[class*="price"], .product-price, [itemprop="price"]')
                price = parse_price(price_el.get_text(" ", strip=True) if price_el else None)
                return {
                    "title": title,
                    "url": full_url,
                    "polotno": price,
                    "image_url": image_url,
                }
            except Exception as exc:
                return {"title": title, "url": full_url, "error": str(exc)}
    return None


def main() -> None:
    results = {}
    for model_name, queries in SEARCH_MAP.items():
        results[model_name] = {}
        for brand, q in queries.items():
            url_tpl = COMPETITORS[brand]
            base_site = url_tpl.split("/search")[0]
            search_url = url_tpl.format(q=quote(q))
            print(f"[SEARCH] {model_name} | {brand} -> {q}")
            results[model_name][brand] = find_first_product(search_url, base_site)
            time.sleep(1.0)

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] Черновик сохранён в {OUT_FILE}")


if __name__ == "__main__":
    main()
