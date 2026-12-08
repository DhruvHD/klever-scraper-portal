"""
TireEx (tireex.com) shop scraper - Scrapy spider

Run:
    py -m scrapy runspider scan1.py
    py -m scrapy runspider scan1.py -a end=2          # test: first 2 pages only
    py -m scrapy runspider scan1.py -a lang=ar        # Arabic shop
    py -m scrapy runspider scan1.py -a category=https://tireex.com/en/product-category/kumho-tires/

    py -m scrapy runspider scan1.py -a details=0      # listing only (fast, no SKU)
    py -m scrapy runspider scan1.py -s JOBDIR=crawl_state   # pause with Ctrl+C, resume with same command

Output: tireex_products_YYYY-MM-DD_HH-MM-SS.csv  (new file every run, local time) (UTF-8 with BOM, opens correctly in Excel incl. Arabic)
"""

import json
import re
from datetime import datetime, timezone

import scrapy

BASE = "https://tireex.com"

# Output file gets today's local date + time, e.g. tireex_products_2026-12-08_11-46-05.csv
RUN_STAMP = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
OUTPUT_FILE = f"tireex_products_{RUN_STAMP}.csv"

# "Kumho 175/65 R14 86T", "Kumho 185 R14C", "Toyo 265/70 R17 121/118Q", "BFGoodrich 31x10.5 R15 109S"
SIZE_RE = re.compile(
    r"(?P<width>\d{2,3}(?:\.\d+)?)\s*(?:/\s*(?P<ratio>\d{2}(?:\.\d+)?))?\s*"
    r"(?:x\s*(?P<flot_w>\d+(?:\.\d+)?)\s*)?"
    r"Z?R\s*-?\s*(?P<rim>\d{2}(?:\.\d)?)(?P<c>C)?"
    r"(?:\s+(?P<li>\d{2,3}(?:/\d{2,3})?)\s*(?P<sr>[A-Z]{1,2}))?",
    re.I,
)
NUM_RE = re.compile(r"\d[\d.,]*")

FIELDS = [
    # from product page
    "sku", "product_id", "title", "brand", "brand_ar", "category",
    "width", "ratio", "rim", "load_index", "speed_rating",
    "year", "warranty", "origin", "pattern",
    "stock_status", "stock_qty_max",
    "regular_price", "sale_price", "discount", "set_of_4_price",
    "monthly_installment", "price_note", "currency", "price_valid_until",
    "tags", "short_description", "seo_title", "seo_description", "extra_specs",
    "image_url", "gallery_images", "url",
    # bookkeeping
    "page", "detail_scraped", "scraped_at",
]


def num(text):
    if not text:
        return None
    m = NUM_RE.search(text)
    if not m:
        return None
    s = m.group(0).rstrip(".,")
    if "," in s and "." in s and s.rfind(",") > s.rfind("."):   # 1.134,7
        s = s.replace(".", "").replace(",", ".")
    elif "," in s and "." not in s and len(s.split(",")[-1]) != 3:  # 134,7
        s = s.replace(",", ".")
    else:                                                          # 1,134.7
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def own_text(sel):
    """Direct text of an element, ignoring child tags (SAR icon, labels)."""
    return " ".join(t.strip() for t in sel.xpath("./text()").getall() if t.strip())


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


class TireexSpider(scrapy.Spider):
    name = "tireex"
    allowed_domains = ["tireex.com"]

    custom_settings = {
        "ROBOTSTXT_OBEY": True,
        "USER_AGENT": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
        # Speed: 6 parallel requests, short delay; AutoThrottle slows down
        # automatically if the server gets slow or returns 429.
        "DOWNLOAD_DELAY": 0.25,
        "RANDOMIZE_DOWNLOAD_DELAY": True,
        "CONCURRENT_REQUESTS": 16,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 6,
        "AUTOTHROTTLE_ENABLED": True,
        "AUTOTHROTTLE_START_DELAY": 0.5,
        "AUTOTHROTTLE_MAX_DELAY": 20,
        "AUTOTHROTTLE_TARGET_CONCURRENCY": 4.0,
        "DOWNLOAD_TIMEOUT": 30,
        "COOKIES_ENABLED": False,
        "TELNETCONSOLE_ENABLED": False,
        "DNSCACHE_ENABLED": True,
        "COMPRESSION_ENABLED": True,
        "RETRY_TIMES": 4,
        "RETRY_HTTP_CODES": [429, 500, 502, 503, 504, 522, 524],
        "HTTPCACHE_ENABLED": False,
        "LOG_LEVEL": "INFO",
        "FEEDS": {
            OUTPUT_FILE: {
                "format": "csv",
                "encoding": "utf-8-sig",
                "fields": FIELDS,
                "overwrite": True,
            },
        },
    }

    def __init__(self, lang="en", category=None, start=1, end=0, details=1, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.details = str(details) not in ("0", "false", "no")
        self.listing = (category or (f"{BASE}/en/shop/" if lang == "en" else f"{BASE}/shop/")).rstrip("/") + "/"
        self.start_page = int(start)
        self.end_page = int(end)
        self.now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.seen = set()

    def page_url(self, n):
        return self.listing if n == 1 else f"{self.listing}page/{n}/"

    async def start(self):  # Scrapy 2.13+
        yield scrapy.Request(self.page_url(self.start_page), cb_kwargs={"page": self.start_page})

    def start_requests(self):  # older Scrapy versions
        yield scrapy.Request(self.page_url(self.start_page), cb_kwargs={"page": self.start_page})

    def parse(self, response, page):
        cards = response.css("div.product-card[data-id]") or response.css("div.product-card")
        if not cards:
            self.logger.info("Page %s: 0 products - done.", page)
            return

        new = 0
        for card in cards:
            item = self.parse_card(card, response, page)
            key = item["product_id"] or item["url"]
            if key in self.seen:
                continue
            self.seen.add(key)
            new += 1
            if self.details and item["url"]:
                yield scrapy.Request(
                    item["url"], callback=self.parse_product,
                    cb_kwargs={"item": item}, errback=self.product_failed,
                    priority=1,
                )
            else:
                yield item

        self.logger.info("Page %s: %s cards, %s new (total %s)", page, len(cards), new, len(self.seen))

        if new == 0:
            return
        nxt = page + 1
        if self.end_page and nxt > self.end_page:
            return
        # high priority: next listing page loads in parallel with product pages
        yield scrapy.Request(self.page_url(nxt), cb_kwargs={"page": nxt}, priority=10)

    def parse_card(self, card, response, page):
        item = {k: None for k in FIELDS}
        item["page"] = page
        item["scraped_at"] = self.now
        item["product_id"] = card.attrib.get("data-id")

        title_a = card.css(".product-card-content-title")
        title = clean(" ".join(title_a.css("::text").getall()))
        href = title_a.attrib.get("href") if title_a else None
        item["title"] = title
        item["url"] = response.urljoin(href) if href else None

        # Brand + size from title
        m = SIZE_RE.search(title)
        item["brand"] = title[: m.start()].strip() if m else (title.split(" ")[0] if title else None)
        if m:
            item["width"] = m.group("width")
            item["ratio"] = m.group("ratio") or m.group("flot_w")
            item["rim"] = (m.group("rim") or "") + ("C" if m.group("c") else "")
            item["load_index"] = m.group("li")
            item["speed_rating"] = (m.group("sr") or "").upper() or None

        # Year / Warranty / Origin
        pending = None
        for sp in card.css(".product-card-year > span"):
            cls = (sp.attrib.get("class") or "").split()
            txt = clean(" ".join(sp.css("::text").getall()))
            if "title" in cls:
                pending = txt.rstrip(" :").lower()
            elif "content" in cls:
                if pending and "year" in pending:
                    item["year"] = txt
                elif (pending and "warranty" in pending) or "warranty-content" in cls:
                    item["warranty"] = txt
                else:
                    item["origin"] = txt
                pending = None

        pat = card.css(".product-card-pattern")
        if pat:
            item["pattern"] = own_text(pat[0]) or clean(" ".join(pat.css("::text").getall())).replace("Pattern:", "").strip()

        def price(css):
            el = card.css(css)
            return num(own_text(el[0])) if el else None

        item["sale_price"] = price(".product-sale-price")
        item["regular_price"] = price(".product-regular-price")
        item["set_of_4_price"] = price(".product-card-price-per")
        item["monthly_installment"] = price(".product-card-installments")

        item["discount"] = clean(card.css(".product-card-top-label::text").get()) or None
        tags = [clean(t) for t in card.css(".express-tag::text, .top-seller-tag::text").getall() if clean(t)]
        item["tags"] = ", ".join(tags) or None
        item["brand_ar"] = card.css(".product-card-top-image::attr(alt)").get()
        item["detail_scraped"] = False

        img = card.css("img.product-card-image")
        if img:
            src = img.attrib.get("data-src") or img.attrib.get("data-lazy-src") or img.attrib.get("src") or ""
            if src.startswith("data:") and img.attrib.get("srcset"):
                src = img.attrib["srcset"].split(",")[0].split()[0]
            item["image_url"] = response.urljoin(src.split("?")[0]) if src else None

        return item

    # ------------------------------------------------------------------ #
    #  Product detail page
    # ------------------------------------------------------------------ #
    def product_failed(self, failure):
        item = failure.request.cb_kwargs.get("item")
        self.logger.warning("Product page failed: %s", failure.request.url)
        if item:
            yield item  # keep the listing data at least

    def parse_product(self, response, item):
        item = dict(item)
        item["detail_scraped"] = True
        item["url"] = response.url
        box = response.css(".summary-inner") or response

        # JSON-LD Product node
        ld = {}
        for raw in response.css('script[type="application/ld+json"]::text').getall():
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            for node in (data.get("@graph", [data]) if isinstance(data, dict) else data):
                if isinstance(node, dict) and "Product" in ([node.get("@type")] if isinstance(node.get("@type"), str) else (node.get("@type") or [])):
                    ld = node
        offers = ld.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}

        title = clean(" ".join(box.css("h1.product_title ::text").getall()))
        if title:
            item["title"] = title

        # SKU / product id
        sku = own_text(box.css(".sku-label")[0]) if box.css(".sku-label") else None
        item["sku"] = sku or ld.get("sku")
        pid = response.css('form.cart [name="add-to-cart"]::attr(value)').get() \
            or response.css("button.single_add_to_cart_button::attr(value)").get()
        if pid:
            item["product_id"] = pid

        # Spec list: Origin / Year of Production / Pattern (+ anything else they add)
        extra = {}
        for li in box.css("ul.product-specifications-list > li"):
            label = clean(" ".join(li.css("p ::text").getall()))
            value = clean(" ".join(li.css("h6 ::text").getall()))
            if not label:
                continue
            low = label.lower()
            if "origin" in low or "بلد" in label or "المنشأ" in label:
                item["origin"] = value or item["origin"]
            elif "year" in low or "سنة" in label:
                item["year"] = value or item["year"]
            elif "pattern" in low or "النقشة" in label:
                item["pattern"] = value or item["pattern"]
            else:
                extra[label] = value
        item["extra_specs"] = json.dumps(extra, ensure_ascii=False) if extra else None

        if box.css(".warranty-label"):
            item["warranty"] = own_text(box.css(".warranty-label")[0]) or item["warranty"]

        # Stock
        stock = box.css("p.stock")
        if stock:
            item["stock_status"] = clean(" ".join(stock.css("::text").getall()))
        elif offers.get("availability"):
            item["stock_status"] = offers["availability"].rsplit("/", 1)[-1]
        item["stock_qty_max"] = response.css("form.cart input.qty::attr(max)").get() or None

        # Prices (page shows "263,35" style)
        reg = box.css("p.price del .woocommerce-Price-amount bdi::text").get()
        sale = box.css("p.price ins .woocommerce-Price-amount bdi::text").get()
        if not sale:
            sale = box.css("p.price .woocommerce-Price-amount bdi::text").get()
        if reg:
            item["regular_price"] = num(reg)
        if sale:
            item["sale_price"] = num(sale)
        if offers.get("price") and not sale:
            item["sale_price"] = num(str(offers["price"]))
        if item["regular_price"] and item["sale_price"] and item["regular_price"] > item["sale_price"]:
            item["discount"] = item["discount"] or f"-{round((1 - item['sale_price'] / item['regular_price']) * 100)}%"
        if box.css(".single-product-bundle-price"):
            item["set_of_4_price"] = num(own_text(box.css(".single-product-bundle-price")[0])) or item["set_of_4_price"]
        item["price_note"] = clean(" ".join(box.css(".woocommerce-price-suffix ::text").getall())).strip('"') or None
        item["currency"] = offers.get("priceCurrency") or "SAR"
        item["price_valid_until"] = offers.get("priceValidUntil")

        # Category / brand
        crumbs = [clean(t) for t in response.css(".woocommerce-breadcrumb a::text, nav.wd-breadcrumbs a::text").getall() if clean(t)]
        item["category"] = crumbs[-1] if len(crumbs) >= 3 else (ld.get("category") or None)
        brand = ld.get("brand")
        if isinstance(brand, dict) and brand.get("name"):
            item["brand_ar"] = brand["name"]

        # Text
        item["short_description"] = clean(" ".join(box.css(".brand-shortdesc ::text").getall())) or None
        item["seo_title"] = clean(response.css("title::text").get()) or None
        item["seo_description"] = response.css('meta[name="description"]::attr(content)').get() or ld.get("description")

        # Images
        imgs = []
        for im in (ld.get("image") or []):
            u = im.get("url") if isinstance(im, dict) else im
            if u:
                imgs.append(u.split("?")[0])
        for d in response.css(".woocommerce-product-gallery__image"):
            u = d.attrib.get("data-large_image") or d.css("a::attr(href)").get() or d.css("img::attr(data-large_image)").get()
            if u:
                imgs.append(response.urljoin(u.split("?")[0]))
        imgs = list(dict.fromkeys(imgs))
        if imgs:
            item["image_url"] = imgs[0]
        item["gallery_images"] = " | ".join(imgs) or None

        yield item