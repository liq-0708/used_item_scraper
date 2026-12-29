"""Second-hand search: type a product name and get every CeX, Mudah and Carousell result in one CSV file.

Usage:
    python3 search_all.py                      # asks for the product name
    python3 search_all.py "iphone 13"
    python3 search_all.py ps5 --max 100 --only cex,mudah   # only these two sites, at most 100 items from each
Setup: pip install requests DrissionPage, plus the Chrome browser

CeX and Carousell open in a separate Chrome window. It does not touch your normal Chrome and closes by itself.
If a human verification page appears there, complete it by hand and the program carries on. If it is not completed,
that platform is skipped and the others still finish.
Popular products take a few minutes. Press Ctrl+C to stop early: Chrome closes and what has been collected so far is saved.
"""
import argparse
import csv
import json
import os
import re
import signal
import threading
import time
import unicodedata
from collections import Counter
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from statistics import median, quantiles
from urllib.parse import quote

import psutil  # installed together with DrissionPage
import requests
from DrissionPage import Chromium, ChromiumOptions
from DrissionPage.common import Settings

PAUSE = 0.5  # seconds to wait between pages, to go easy on the sites
CHALLENGE_WAIT = 120  # seconds to wait for you to complete a human verification
STOP_WAIT = 3  # seconds the searches get to finish after Ctrl+C

# Each site's condition names → one shared scale
CONDITIONS = {
    "cex": {"A": "Like new", "B": "Good", "C": "Fair"},
    "mudah": {"New": "New", "Like New": "Like new"},
    "carousell": {1: "New", 3: "New", 4: "Like new", 7: "Good", 5: "Fair", 6: "Heavily used"},
}

CATEGORIES = ["Main product", "Low price", "Accessory/Game", "Wanted/Rental/Repair", "Other"]  # order used in the CSV
COLUMNS = ["Category", "Model", "Platform", "Price (RM)", "Title", "Condition", "Storage", "Location", "Posted/Updated", "Link", "Description", "Site category"]

Settings.set_language("en")  # otherwise DrissionPage may show its error messages in Chinese
stop = threading.Event()  # set by Ctrl+C; every search stops after its current page


def enough(items, limit):
    return len(items) >= limit or stop.is_set()


def retry(action, *args):
    """Loading a page sometimes fails on a bad connection: wait and try again, giving up after 3 failures in a row"""
    for seconds in (3, 10, 0):
        try:
            return action(*args)
        except Exception:
            if not seconds or stop.is_set():
                raise
            stop.wait(seconds)


def to_price(text):
    """'RM1,700' → 1700; an empty string when there is no number"""
    digits = re.sub(r"[^\d.]", "", str(text or ""))
    price = float(digits) if digits.strip(".") else ""
    return int(price) if price != "" and price == int(price) else price


def to_time(timestamp):
    return datetime.fromtimestamp(int(timestamp)).strftime("%Y-%m-%d %H:%M") if timestamp else ""


# ---------------------------------------------------------------- Mudah
# Each search_ function adds products to items and returns the site's total. If it fails midway, what is already in items is kept
def search_mudah(items, keyword, limit):
    def load(start):
        response = requests.get("https://search.mudah.my/v1/search", timeout=25,
                                params={"q": keyword, "include": "body", "limit": 200, "from": start})
        response.raise_for_status()
        return response.json()

    total = 1
    while len(items) < min(total, 10000) and not enough(items, limit):  # the site only shows the first 10,000
        data = retry(load, len(items))
        total = data["meta"]["total-results"]
        if not data["data"] and len(items) < total:
            raise RuntimeError(f"the site stopped returning data (it reports {total} items)")
        for ad in data["data"]:
            ad = ad["attributes"]
            items.append({
                "Title": ad["subject"],
                "Price (RM)": to_price(ad.get("price")),
                "Condition": CONDITIONS["mudah"].get(ad.get("condition_name"), "Used"),
                "Location": " ".join(filter(None, [ad.get("region_name"), ad.get("subarea_name")])),
                "Description": ad.get("body"),
                "Site category": " > ".join(filter(None, [ad.get("category_name"), ad.get("category_level_one_name")])),
                "Posted/Updated": (ad.get("modified_at") or "")[:16],
                "Link": ad["adview_url"],
            })
        time.sleep(PAUSE)
    return total


# ---------------------------------------------------------------- Browser: CeX and Carousell
def wait_for(tab, extract, timeout=25):
    """Wait for a reply to the page's own requests and return (data, that request); extract picks the data out of a reply.
    If a human verification appears, wait for the user to complete it"""
    deadline = time.time() + timeout
    warned = False
    while time.time() < deadline and not stop.is_set():
        packet = tab.listen.wait(timeout=1, raise_err=False)
        data = extract(packet.response.body) if packet and packet.response else None
        if data is not None:
            return data, packet.request
        if not warned and "_cf_chl_opt" in tab.html:  # only found on Cloudflare verification pages
            warned = True
            deadline = time.time() + CHALLENGE_WAIT
            print(f"\a⚠️ Human verification: please complete it in the Chrome window that just opened (waiting up to {CHALLENGE_WAIT} seconds)")
    raise RuntimeError("the human verification was not completed" if warned else "no search results arrived, because of a connection problem or a change to the website")


def search_cex(items, keyword, limit, tab):
    def load(category, page):
        def pick(body):
            results = body.get("results", []) if isinstance(body, dict) else []
            return next((r for r in results if r.get("page") == page), None)

        tab.listen.start("indexes/*/queries")
        number = f"&page={page * 10 + 1}" if page else ""  # one reply holds 170 items, which is 10 pages on the site
        tab.get(f"https://my.webuy.com/search?stext={quote(keyword)}{category}{number}")
        return wait_for(tab, pick)[0]

    total, todo = None, [("", 0)]  # still to fetch: (category, page)
    while todo and not enough(items, limit):
        category, page = todo.pop(0)
        result = load(category, page)
        if total is None:
            total = result["nbHits"]
            if total > 1000:  # one search shows at most 1,000 items, so fetch bigger ones category by category
                todo = [(f"&categoryIds={number}", 0) for number in result["facets"]["categoryId"]]
                continue
        if page == 0:
            todo = [(category, number) for number in range(1, result["nbPages"])] + todo
        for box in result["hits"]:
            grade = (box.get("Grade") or [""])[0]
            items.append({
                "Title": box["boxName"],
                "Price (RM)": to_price(box["sellPrice"]),
                "Condition": "New" if box.get("new") else CONDITIONS["cex"].get(grade, "Used"),
                "Location": "CeX online/store",
                "Description": f"Online stock: {box.get('ecomQuantity')}; CeX buys it for RM{box.get('cashPriceCalculated')} cash / RM{box.get('exchangePriceCalculated')} voucher",
                "Site category": f"{box.get('superCatFriendlyName')} > {box.get('categoryFriendlyName')}",
                "Posted/Updated": (box.get("priceLastChanged") or "")[:16],
                "Link": f"https://my.webuy.com/product-detail?id={quote(box['boxId'])}",
            })
    return total


# Makes the page repeat its own request to get the next page. Clicking "Show more results" every time would be very slow
# after a few thousand items, because the page redraws all of them on each click
FETCH = """const [url, headers, body] = arguments;
return fetch(url, {method: "POST", headers, body}).then(async reply => [reply.status, await reply.text()]);"""
CAROUSELL_PAGES = 104  # the last page of one search (4,992 items); the site returns an error after that


def search_carousell(items, keyword, limit, tab):
    def first_page(body):  # the data of the first page is inside the HTML
        for text in re.findall(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', body if isinstance(body, str) else "", re.S):
            if '"searchCache"' in text:
                return json.loads(text)

    def next_page(body):
        data = body.get("data") if isinstance(body, dict) else None
        return data if data and "results" in data else None

    def click_more():
        """Second page: click the button on the page and return (data, the request the page sent)"""
        for attempt in range(4):  # the button does nothing until the page's scripts have loaded, so try a few times
            button = tab.ele("tag:button@text():Show more results", timeout=5)
            if button:
                button.click(by_js=True)
            try:
                return wait_for(tab, next_page, timeout=5)
            except RuntimeError:
                if attempt == 3:
                    raise

    def fetch_more(url, headers, form):
        """Later pages: send the same request again with a new session value, which tells the site where to continue"""
        status, text = tab.run_js(FETCH, url, headers, json.dumps(form))
        if status != 200:
            raise RuntimeError(f"the site refused to load more results (HTTP {status})")
        return json.loads(text)["data"]

    def category(ccid):
        node = nodes.get(str(ids.get(str(ccid))))
        return " > ".join(nodes[str(i)]["name"] for i in node["ancestorIDs"] + [node["id"]] if str(i) in nodes) if node else ""

    seen, total, missed = set(), None, ""
    bands = [("", "")]  # price ranges still to fetch (lowest, highest); no price limit at first
    while bands and not enough(items, limit):
        low, high = bands.pop()
        tab.listen.start(["carousell.com.my/search/", "cf/4.0/search"])
        tab.get(f"https://www.carousell.com.my/search/{quote(keyword.replace('/', ' '))}/?tab=marketplace&price_start={low}&price_end={high}")
        state, _ = wait_for(tab, first_page)
        ids, nodes = state["Collection"]["default"]["ccIDToID"], state["Collection"]["default"]["collections"]
        data = next(iter(state["SearchListing"]["searchCache"].values()), {})
        shown = data.get("formattedTotal") or "0"  # e.g. "590"; big searches only say "1,000+" or "10,000+"
        total = total or shown
        # 5,000 or more never fit in one search: read 20 pages to see the prices, then split (not needed when --max is small)
        too_many = int(re.sub(r"\D", "", shown)) >= 5000 and limit > CAROUSELL_PAGES * 48
        last_page = 20 if too_many else CAROUSELL_PAGES

        page, prices = 1, []
        while True:
            for result in data.get("results") or []:
                card = result.get("listingCard")
                if not card:  # advertising banner
                    continue
                price = to_price(card["price"])
                prices.append(price or 0)
                if card["id"] in seen:
                    continue
                seen.add(card["id"])
                texts = [part.get("stringContent", "") for part in card["belowFold"] if part["component"] == "paragraph"]
                posted = next((part["timestampContent"]["seconds"]["low"] for part in card["aboveFold"] if "timestampContent" in part), None)
                items.append({
                    "Title": card["title"],
                    "Price (RM)": price,
                    "Condition": CONDITIONS["carousell"].get(card.get("condition"), "Used"),
                    "Location": (card.get("marketPlace") or {}).get("name"),
                    "Description": texts[0] if texts else "",
                    "Site category": category(card.get("countryCollectionId")),
                    "Posted/Updated": to_time(posted),
                    "Link": f"https://www.carousell.com.my/p/{card['id']}/",
                })
            if not data.get("hasMore") or enough(items, limit):
                break
            if page == last_page:  # split into eight price ranges of similar size and fetch each again, most expensive first
                cuts = sorted({int(price) for price in quantiles(prices, n=8)} - {low, high})
                if cuts:
                    bands += zip([low, *cuts], [*cuts, high])
                else:
                    missed = f"the site only shows some of the items from RM{low or 0} {'and up' if high == '' else f'to RM{high}'}"
                break
            time.sleep(PAUSE)
            if page == 1:
                data, request = click_more()
                url, form = request.url, request.postData
                headers = {name: request.headers[name] for name in ("content-type", "csrf-token")}
                tab.listen.stop()
            else:
                data = retry(fetch_more, url, headers, {**form, "session": data["session"]})
            page += 1
    if missed:
        raise RuntimeError(missed)
    return int(total) if total.isdigit() else total


# ---------------------------------------------------------------- Categories
# Many listings are written in Malay, so the rules below include Malay words (beli = buy, sewa = rent, baiki = repair, untuk = for)
LOW_PRICE = 0.3  # under 30% of the median main product price goes to "Low price": placeholder prices (RM1), games, accessories or possible scams

ALIASES = [  # bring common spellings into one form so they can be compared
    (r"play\s*station\s*(?=\d)", "ps"),
    (r"\bi\s+(?=phone|pad)", "i"),
    (r"\bip\s*(?=1\d(?!\d))", "iphone "),
    (r"\bmac\s+book", "macbook"),
    (r"\bair\s+pod", "airpod"),
    (r"pro\s*max", "pro max"),
    (r"\b(s\d\d|note ?\d\d?)\+(?!\w)", r"\1 plus"),
    (r"\bdisk\b", "disc"),
    (r"\bcd\s+(?=version|edition)", "disc "),
    (r"\b(?:apple|sony|nintendo)\s+(?=iphone|ipad|macbook|airpod|ps|switch)", ""),
]
SERVICE = re.compile(
    r"^\W*(beli|buy(ing)?)\b(?! \d)|harga (lebih )?tinggi"  # ads from buyers: "Beli iPhone Telco", "Harga Tinggi" (high price paid)
    r"|\b(wtb|want(ed)? to buy|looking (for|to buy)|we buy|sell (me |us )?your|mencari|cari|nak beli|membeli|(kami|kita|saya) beli|sewa(?! beli)|rent|rental|(?<!no )(?<!never )(?<!pernah )repair|baiki|(?<!battery )(?<!full )service)\b")
ACCESSORY = re.compile(
    r"\b(case|casing|cover|housing|bumper|sleeve|pouch|strap|skin|sticker|faceplate|protector|tempered glass|charger|charging (dock|station|stand|cable)"
    r"|dock|cable|adapter|stand|mount|holder|headset|controller|dual\W?sense|dual\W?shock|joy\W?con|joy\W?pad|gamepad|remote|steering|portal"
    r"|spare\W?part|motherboard|logic board|lcd|power supply|disc drive|accessor(y|ie)|memory card|bag|box only|empty box|kotak|account"
    r"|game|cd|cartridge|game card)s?\b")
ACCESSORY_CATEGORY = re.compile(r"(?<!& )\baccessor|\bcases?\b|\bcovers?\b|\bparts\b|\bcontrollers?\b|\bgames\b(?!\W+(&\W+)?consoles)", re.I)
CHEAP = re.compile(  # very cheap items with one of these words also count as accessories; R3 and Rall are region codes of games
    r"\b(box|batter(y|ies)|bateri|plate|screen|skrin|part|camera|glass|bagpack|backpack|steelbook|sealed|r ?[1-6]|rall)s?\b")
EXTRAS = re.compile(  # gifts and side notes in a title, ignored when looking for accessories, e.g. "PS5 + 2 controllers"
    r"[(\[【].*?[)\]】]|(\+|&|\b[wc]/|\b(with|and|without|combo|bundle|free|incl\w*|dengan|dan|tanpa|siap)\b).*")
QUANTITY = re.compile(r"(?<![a-z\d])\d{1,2}\s*x?\s*(controller|cd|(digital )?game)s?\b.*")  # extras counted after the model, e.g. "PS5 Slim 2 controller 3 game"
VARIANTS = "pro max plus mini ultra air lite slim fat oled fe se digital disc ti super xl xt".split()  # model suffixes, shown in this order


def clean(text):
    text = unicodedata.normalize("NFKC", text or "").lower()  # turns decorative and full-width characters into plain ones
    for pattern, word in ALIASES:
        text = re.sub(pattern, word, text)
    return text


def word_patterns(keyword):
    """Turn the search words into patterns and return (one pattern per word, a pattern for the whole phrase)

    Spaces between letters and digits are fine, singular and plural both match, and '13' does not match '130'.
    The phrase also matches words written together ('airpodspro') and one extra word in between,
    such as 'Samsung Galaxy S23' for the search 'samsung s23'.
    """
    patterns = []
    for word in clean(keyword).split():
        parts = re.findall(r"[a-z]+|\d+|[^a-z\d-]+", word)
        if not parts:
            continue
        letters = [part.isascii() and part.isalpha() for part in parts]
        body = r"[\s-]*".join("(?:gb?)?" if part == "gb" else re.sub(r"(?<=...)s$", "", part) + "s?" if is_word else re.escape(part)
                              for part, is_word in zip(parts, letters))
        start = r"(?<![a-z])" if letters[0] else r"(?<!\d)" if parts[0].isdigit() else ""
        end = r"(?![a-z])" if letters[-1] else r"(?!\d)" if parts[-1].isdigit() else ""
        patterns.append((start, body, end))
    phrase = patterns[0][0] + r"[\s-]*(?:[a-z]+\s+)?".join(body for _, body, _ in patterns) + patterns[-1][2] if patterns else ""
    return ["".join(pattern) for pattern in patterns], phrase


def capacity(*texts):
    """Find the storage size in the title or else the description; no guess when a description mentions several sizes"""
    for i, text in enumerate(texts):
        found = {int(n) * (1024 if unit == "tb" else 1) for n, unit in re.findall(r"(?<![\d.])(\d{1,4})\s*(tb|gb)", clean(text))}
        found |= {int(n) for n in re.findall(r"(?<![\d.,])(64|128|256|512)(?![\d.,])", clean(text))}
        storage = {n for n in found if n >= 32}  # 16GB or less is usually memory
        if storage and (i == 0 or len(storage) == 1):
            size = max(storage)
            return f"{size // 1024}TB" if size >= 1024 else f"{size}GB"
    return ""


def classify(rows, keyword):
    """Add Category, Model and Storage to every product"""
    words, _ = word_patterns(keyword)
    base = re.sub(r"\s*\b\d+\s*[gt]b\b", "", keyword, flags=re.I).strip() or keyword  # without the storage size: "iphone 13 128gb" → "iphone 13"
    _, phrase = word_patterns(base)
    suffix = rf"(?:\s*-?(?:{'|'.join(VARIANTS)})(?![a-z]))"
    number = "" if base[-1].isdigit() else r'(?:\s*\d{1,2}(?!\d|\s*(?:gb|tb|inch|"|”)))?'  # Switch 2, AirPods 3
    model = re.compile(rf"{phrase}(?:[\s-]*\d+\s*[gt]b)?({number}{suffix}*)")
    made_for = re.compile(rf"\b(for|untuk)\s+(the\s+)?{phrase}")
    leading = re.compile(rf"\W*((\d{{4}}|wts|jual|used|new|pre-?owned|original|ori)\W+)*{phrase}")  # the title starts with the product name

    def mentioned(text):
        return all(re.search(word, text) for word in words) or bool(re.search(phrase, text))

    def in_accessory_category(row):
        path = (row["Site category"] or "").split(" > ")
        return bool(ACCESSORY_CATEGORY.search(" > ".join(path[1:] or path)))

    for row in rows:
        text = "" if row["Platform"] == "CeX" else row["Description"]  # CeX has no seller's text, only the note about stock and prices
        title, intro = clean(row["Title"]), clean(text)[:60]
        # The title has every search word, or the description starts with the model (e.g. title "Macbook M1", description "MacBook Air M1")
        matched = mentioned(title) or re.search(phrase, intro)
        found = model.search(title) or model.search(intro)
        variant = re.findall(r"[a-z]+|\d+", found.group(1)) if found else []
        if found:  # a suffix in the middle counts too, such as "AirPods Pro 3" for the search "airpods 3"
            middle = found.group()[:found.start(1) - found.start()]
            variant += [word for word in re.findall(r"[a-z]+", middle) if word in VARIANTS and word not in clean(base).split()]
        variant.sort(key=lambda word: VARIANTS.index(word) if word in VARIANTS else -1)
        row["Model"] = " ".join([base] + [w.upper() if len(w) <= 2 or w == "oled" else w.title() for w in variant]) if matched else ""
        row["Storage"] = capacity(row["Title"], text)

    # If the search names an accessory or a game, or most of the first results are in accessory categories, then accessories
    # are what the user wants, so they are not separated. Only the first 100 count because accessories become more common
    # further down, and CeX is left out because it lists so many accessories and games
    top = [row for name in ("Mudah", "Carousell") for row in [row for row in rows if row["Platform"] == name][:100] if row["Model"]]
    wants_accessory = ACCESSORY.search(clean(keyword)) or sum(map(in_accessory_category, top)) > len(top) / 2

    heads = {}  # every title without its notes about extras
    misfiled = []  # titles that look like the main product and only count as accessories because of the site's category
    for row in rows:
        title = clean(row["Title"])
        found = model.search(title)
        end = found.end() if found else 0  # only look for quantities after the model, so "Switch 2 Game" is not read as two games
        head = EXTRAS.sub(" ", title[:end] + QUANTITY.sub(" ", title[end:]))
        if not mentioned(head):
            head = title
        heads[row["Link"]] = head
        if SERVICE.search(title) or "Looking For" in (row["Site category"] or "") and not leading.match(title):
            row["Category"] = "Wanted/Rental/Repair"
        elif not wants_accessory and (made_for.search(title) or (
                ACCESSORY.search(head) and not re.search(r"\bconsole|\bfull\s?set|\d+\s*[gt]b\b|\b(disc|digital) (edition|ver)", head))):
            row["Category"] = "Accessory/Game"
        elif not wants_accessory and in_accessory_category(row) and (row["Model"] or row["Platform"] == "CeX"):
            row["Category"] = "Accessory/Game"
            if row["Platform"] != "CeX" and leading.match(title) and "collector" not in title:
                misfiled.append(row)
        else:
            row["Category"] = "Main product" if row["Model"] else "Other"

    # Items in a different top-level category than most results of that platform are probably something else,
    # such as Michelin PS5 tyres in a search for ps5
    for platform in {row["Platform"] for row in rows}:
        mains = [row for row in rows if row["Platform"] == platform and row["Category"] == "Main product" and row["Site category"]]
        groups = Counter(row["Site category"].split(" > ")[0] for row in mains)
        for row in mains:
            if len(mains) >= 20 and groups[row["Site category"].split(" > ")[0]] < len(mains) / 2 and not leading.match(clean(row["Title"])):
                row["Category"], row["Model"] = "Other", ""

    mains = [row for row in rows if row["Category"] == "Main product"]
    prices = [row["Price (RM)"] for row in mains if row["Price (RM)"]]
    if len(prices) >= 3:
        middle = median(prices)
        for row in misfiled:  # sellers often pick the wrong category: something listed under cases but priced like a phone is a phone
            if (row["Price (RM)"] or 0) >= middle / 2:
                row["Category"] = "Main product"
        for row in mains:
            if (row["Price (RM)"] or 0) < middle * LOW_PRICE:
                head = heads[row["Link"]]
                # Mudah has one category for consoles and games; at this price, other words in the title usually mean it is a game
                game = "Games & Consoles" in (row["Site category"] or "") and re.search(r"[a-z]{3}", model.sub("", head))
                row["Category"] = "Accessory/Game" if not wants_accessory and (game or ACCESSORY.search(head) or CHEAP.search(head)) else "Low price"
    return rows


# ---------------------------------------------------------------- Main program
def run(name, search, items, keyword, limit, *args):
    """Search one platform and put the products in items; if it fails, the other platforms carry on"""
    try:
        total = search(items, keyword, limit, *args)
        if enough(items, limit):
            note = f" (the site has {total})"
        elif isinstance(total, int) and len(items) < total:
            note = f" (the site has {total} but does not show the rest)"
        else:
            note = ", complete" if items else ""
        print(f"✅ {name}: {len(items[:limit])} found{note}")
    except Exception as error:
        reason = "stopped" if stop.is_set() else " ".join(str(error).split())
        print(f"❌ {name}: {reason}" + (f" (keeping the {len(items[:limit])} found so far)" if items else ""))
    del items[limit:]


def run_in_browser(platforms, collected, keyword, limit):
    if not platforms:
        return
    try:
        browser = Chromium(ChromiumOptions(read_file=False).auto_port().no_imgs(True))  # no eager mode: it interrupts script downloads and breaks the Carousell page
        tab = browser.latest_tab
    except Exception as error:
        reason = "stopped" if stop.is_set() else f"could not open Chrome ({' '.join(str(error).split())})"
        print(f"❌ {', '.join(platforms)}: {reason}")
        return
    try:
        for name, search in platforms.items():
            if not stop.is_set():
                run(name, search, collected[name], keyword, limit, tab)
    finally:
        with suppress(Exception):  # Ctrl+C may already have closed it
            browser.quit()


def ctrl_c(*_):
    """End the searches early. The program then closes Chrome and saves the results; pressing the keys again changes nothing"""
    if not stop.is_set():
        stop.set()
        print("\nStopping and saving what was found, please wait...")


def ctrl_z(*_):
    """Ctrl+Z would only freeze the program and Chrome, and leave both open. Wake them up and do the same as Ctrl+C"""
    os.killpg(0, signal.SIGCONT)
    os.killpg(0, signal.SIGINT)


def tidy(value):
    """Remove line breaks, and put a single quote before text starting with = + - @ so that Excel does not run a seller's text as a formula"""
    if not isinstance(value, str):
        return "" if value is None else value
    value = " ".join(value.split())
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def save(rows, keyword):
    """Write the CSV file into the folder this program is in"""
    rows.sort(key=lambda row: (CATEGORIES.index(row["Category"]), row["Model"].lower(), row["Platform"], row["Price (RM)"] or float("inf")))
    name = re.sub(r"[^\w-]+", "_", keyword).strip("_")
    path = Path(__file__).parent / f"{name}_{datetime.now():%Y-%m-%d_%H%M%S}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as file:  # utf-8-sig: Excel shows Chinese and emoji in titles correctly
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        writer.writerows([tidy(row.get(column)) for column in COLUMNS] for row in rows)
    return path


def main():
    platforms = {"cex": "CeX", "mudah": "Mudah", "carousell": "Carousell"}
    parser = argparse.ArgumentParser(description="Search CeX, Mudah and Carousell for second-hand products and save the results as a CSV file")
    parser.add_argument("keyword", nargs="?", help="product name, e.g. \"iphone 13\"")
    parser.add_argument("--max", type=int, default=10**9, help="most items to collect from each platform (default: no limit)")
    parser.add_argument("--only", default=",".join(platforms), help="platforms to search, separated by commas (default: all)")
    args = parser.parse_args()
    if hasattr(signal, "SIGTSTP"):  # the signal of Ctrl+Z, which Windows does not have
        signal.signal(signal.SIGTSTP, ctrl_z)
    keyword = " ".join((args.keyword or input("Product name: ")).split())
    only = [name.strip().lower() for name in args.only.split(",")]
    if not keyword or args.max < 1 or not set(only) <= set(platforms):
        parser.error(f"the product name cannot be empty, --max must be at least 1, and --only can only contain {','.join(platforms)}")

    print(f'Searching for "{keyword}". Popular products take a few minutes (press Ctrl+C to stop early and save what was found)')
    collected = {platforms[name]: [] for name in only}  # the products of each platform, filled in while searching
    in_browser = {platforms[name]: search for name, search in {"cex": search_cex, "carousell": search_carousell}.items() if name in only}
    threads = [threading.Thread(target=run_in_browser, args=(in_browser, collected, keyword, args.max), daemon=True)]
    if "mudah" in only:
        threads.append(threading.Thread(target=run, args=("Mudah", search_mudah, collected["Mudah"], keyword, args.max), daemon=True))
    signal.signal(signal.SIGINT, ctrl_c)
    for thread in threads:
        thread.start()
    next_report, give_up = time.time() + 15, float("inf")
    while any(thread.is_alive() for thread in threads) and time.time() < give_up:
        time.sleep(.1)
        if stop.is_set():
            give_up = min(give_up, time.time() + STOP_WAIT)
        elif time.time() > next_report:
            next_report += 15
            print("   Found so far: " + ", ".join(f"{name} {len(items)}" for name, items in collected.items()))
    for chrome in psutil.wait_procs(psutil.Process().children(), timeout=3)[1]:  # still open, although it was told to close
        with suppress(psutil.NoSuchProcess):
            chrome.kill()

    rows = list({item["Link"]: {"Platform": name, **item} for name, items in collected.items() for item in items}.values())
    if not rows:
        print("Nothing found, so no CSV file was created")
        return
    path = save(classify(rows, keyword), keyword)

    print("\nMain product prices:")
    for name in (platforms[name] for name in only):
        found = [row for row in rows if row["Platform"] == name]
        prices = [row["Price (RM)"] for row in found if row["Category"] == "Main product" and row["Price (RM)"]]
        print(f"  {name}: " + (f"{len(prices)} found, lowest RM{min(prices):,}, median RM{median(prices):,.0f}" if prices else "no main products" if found else "⚠️ no data"))
    print("Categories: " + ", ".join(f"{name} {count}" for name in CATEGORIES if (count := sum(row["Category"] == name for row in rows))))
    print(f"\nSaved {len(rows)} rows to {path}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:  # Ctrl+C at the question for the product name
        print()
