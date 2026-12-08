import csv
import re
import time
from urllib.parse import urljoin, urlparse, parse_qs, unquote

import requests
from bs4 import BeautifulSoup

BASE = "https://kafaratplus.com"
LIST_URL = BASE + "/en/Tyre/PCR-SUV-Tires"
LIMIT = 100          # site accepts 100 per page (default 15)
OUTPUT_CSV = "kafaratplus_all_pcr_suv_tires.csv"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

NUM_RE = re.compile(r"^\d[\d,]*(?:\.\d{1,2})?$")


def parse_title_details(title: str) -> dict:
    clean = " ".join((title or "").split()).strip()

    m = re.match(r"^([A-Za-z0-9\-]+)\s+(.*)", clean)
    brand = m.group(1) if m else ""
    rest = m.group(2) if m else clean

    size_m = re.search(r"\b(\d{3}/\d{2}Z?R\d{2}(?:\.\d)?C?)\b", rest)
    size = size_m.group(1) if size_m else ""

    year_m = re.search(r"-?\s*\b(20\d{2})\b\s*$", rest)
    year = year_m.group(1) if year_m else ""

    ls_m = re.search(r"\b(\d{2,3}(?:/\d{2,3})?[A-Z](?:\s*XL)?(?:\s*r-f)?)\b", rest.replace(size, " ") if size else rest)
    load_speed = ls_m.group(1).strip() if ls_m else ""

    pattern = rest
    if size:
        pattern = pattern.replace(size, " ")
    if load_speed:
        pattern = pattern.replace(load_speed, " ", 1)
    if year:
        pattern = re.sub(r"-?\s*\b" + re.escape(year) + r"\b\s*$", " ", pattern)
    pattern = re.sub(r"\s+", " ", pattern).strip(" -/")

    return {"Brand": brand, "Size": size, "Load_Speed": load_speed,
            "Year_DOT": year, "Pattern": pattern}


def real_image_url(src: str) -> str:
    """Next.js images look like /_next/image?url=<real>&w=..; return the real URL."""
    if not src:
        return ""
    full = urljoin(BASE, src)
    if "/_next/image" in full:
        q = parse_qs(urlparse(full).query)
        if q.get("url"):
            return urljoin(BASE, unquote(q["url"][0]))
    return full


def parse_offer_badge(card):
    """
    Offer badge is an <img alt="offer logo" src=".../2-2-u-<uuid>.webp">.
    Filename prefix "<buy>-<get>-" => "Buy X Get Y Free".
    Returns (badge_text, badge_image_url, free_qty, buy_qty).
    """
    img = card.select_one('img[alt="offer logo"]')
    if not img:
        return "", "", 0, 0

    url = real_image_url(img.get("src", ""))
    fname = unquote(urlparse(url).path.split("/")[-1]) if url else ""
    m = re.match(r"^(\d+)-(\d+)-", fname)
    if m:
        buy, free = int(m.group(1)), int(m.group(2))
        return f"Buy {buy} Get {free} Free", url, free, buy
    # badge exists but filename pattern unknown -> keep the URL so it can be checked manually
    return "Offer badge (unknown)", url, 0, 0


def parse_card(card) -> dict:
    title_a = card.select_one("a.line-clamp-2") or card.select_one('a[href*="/product/"]')
    title = " ".join(title_a.get_text(" ", strip=True).split()) if title_a else ""
    url = urljoin(BASE, title_a["href"]) if title_a and title_a.has_attr("href") else ""
    slug = urlparse(url).path.rstrip("/").split("/")[-1] if url else ""

    lines = [ln.strip() for ln in card.get_text("\n").splitlines() if ln.strip()]

    # numbers in order: sale price, old price, (monthly instalment)
    nums = [ln.replace(",", "") for ln in lines if NUM_RE.match(ln)]
    price = nums[0] if nums else ""
    old_price = nums[1] if len(nums) > 2 else ""   # 3rd number = monthly; if only 2, 2nd is monthly
    discount = next((ln for ln in lines if re.match(r"^-\d+%$", ln)), "")

    warranty = next((ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("warranty")), "")
    origin = next((ln.rstrip(" /") for ln in lines if ln.endswith("/")), "")
    dot = next((ln.replace("DOT", "").strip() for ln in lines if ln.startswith("DOT")), "")

    # offers from visible text
    offers = list(dict.fromkeys(
        ln for ln in lines
        if re.search(r"(HOT SALE|OFF\b|GET\s*\d+\s*FREE|BUNDLE\s*OF\s*4)", ln, re.I)
    ))

    # offers from badge image (e.g. BUY 2 GET 2 FREE)
    badge_text, badge_url, badge_free, badge_buy = parse_offer_badge(card)
    if badge_text and badge_text not in offers:
        offers.insert(0, badge_text)

    text = " ".join(lines)
    offer_blob = text + " " + " ".join(offers)

    set_of_4 = ""
    b = re.search(r"bundle\s*of\s*4\s*[:\-]?\s*(\d[\d,]*(?:\.\d{1,2})?)", text, re.I)
    if b:
        set_of_4 = b.group(1).replace(",", "")
    elif price:
        p = float(price)
        # Buy 2 Get 2 Free => pay for 2 tyres to get 4
        if badge_free == 2 or re.search(r"get\s*2\s*free", offer_blob, re.I):
            set_of_4 = f"{p * 2:.2f}"
        else:
            set_of_4 = f"{p * 4:.2f}"

    # main product image: skip brand / offer / vehicle logos
    imgs = [i for i in card.select("img") if "logo" not in (i.get("alt") or "").lower()]
    main_img = real_image_url(imgs[0].get("src", "")) if imgs else ""

    parsed = parse_title_details(title)
    return {
        "Title": title, "URL": url, "Product_Slug": slug,
        **parsed,
        "Origin": origin, "DOT": dot or parsed["Year_DOT"], "Warranty": warranty,
        "Price_SAR": price, "Old_Price_SAR": old_price, "Discount": discount,
        "Set_of_4_Price": set_of_4,
        "Offer_Badge": badge_text,
        "Offer_Logo_URL": badge_url,
        "Offer_Text": " | ".join(offers),
        "Image_URL": main_img,
        "Image_Alt": imgs[0].get("alt", "").strip() if imgs else "",
    }


def run():
    s = requests.Session()
    s.headers.update(HEADERS)

    rows, seen = [], set()
    page, total_pages = 1, None

    while True:
        params = {"limit": LIMIT, "page": page}
        print(f"Fetching page {page}" + (f"/{total_pages}" if total_pages else ""))
        r = s.get(LIST_URL, params=params, timeout=60)
        if r.status_code != 200:
            print(f"HTTP {r.status_code} - stopping")
            break

        soup = BeautifulSoup(r.text, "html.parser")
        cards = soup.select("div.product-item")

        if total_pages is None:
            # pagination links carry ?total=3335
            for a in soup.select('a[href*="total="]'):
                t = parse_qs(urlparse(a["href"]).query).get("total")
                if t:
                    total_pages = -(-int(t[0]) // LIMIT)
                    break

        new = 0
        for c in cards:
            row = parse_card(c)
            if row["URL"] and row["URL"] not in seen:
                seen.add(row["URL"])
                rows.append(row)
                new += 1

        print(f"  {len(cards)} cards, {new} new (total {len(rows)})")
        if new == 0 or (total_pages and page >= total_pages):
            break
        page += 1
        time.sleep(1)   # be polite

    if rows:
        with open(OUTPUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print(f"Saved {len(rows)} rows to {OUTPUT_CSV}")


if __name__ == "__main__":
    run()