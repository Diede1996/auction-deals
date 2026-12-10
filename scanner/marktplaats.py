"""Estimate resale value from current Marktplaats listings.

Marktplaats does not publish sold prices, so this uses asking prices of comparable
listings, removes outliers and takes the median. What counts as comparable is decided by a Rule
from identify.py: the same model number for an exact comparison, or the same words for a rough one.
"""
from __future__ import annotations

import html
import json
import logging
import re
import statistics
from dataclasses import dataclass, field
from urllib.parse import quote

from .matching import printed_matter
from .identify import (BRANDS, MULTI_BRANDS, Rule, is_part_listing, kit_compares, listing_kit, quantity, says_new,
                       specs_compare)
from .util import normalize, token_in

log = logging.getLogger(__name__)

# 2dehands.be is Marktplaats' Belgian sister site (same company, same search API and listing format). Its listings are
# added when Marktplaats alone has too few comparable ones (Diede, 2 Dec 2026); each one keeps a "_site" tag.
SITES = {"marktplaats": "https://www.marktplaats.nl", "2dehands": "https://www.2dehands.be"}
PRICED_TYPES = {"FIXED", "MIN_BID"}  # FAST_BID / SEE_DESCRIPTION / FREE carry no usable price
ALWAYS_EXCLUDE = ["gezocht", "gevraagd", "zoek", "defect", "kapot", "onderdelen", "reparatie", "repair",
                  "ruilen", "huur", "verhuur", "hoesje", "case", "cover", "sticker", "skin",
                  "veiling",  # "Online Veiling: ..." = auction houses advertising their own lots
                  # accessories and parts sold under the device's name ("Apple Smart Keyboard iPad Pro 10.5")
                  "hoes", "hoezen", "sleeve", "keyboard", "tempered", "screenprotector", "screen protector",
                  "protector", "beschermglas", "glasfolie", "pencil", "stylus", "folio", "bookcase", "book case",
                  "dock", "houder", "digitizer", "behuizing", "moederbord", "logic board",
                  "logicboard", "geschikt voor", "compatible", "compatibel", "converter",
                  # cases and keyboards for tablets
                  "incipio", "otterbox", "spigen", "zagg", "logitech", "tech21", "uag",
                  # not the original brand: "Makita BL1815N ... 18V accu, 123accu huismerk"
                  "huismerk", "vervangend", "vervangende", "vervangt", "replacement", "namaak", "imitatie",
                  # damaged ("Surface Pro 7+ (beschadigd)"); "geen schade" is read as nothing, see _WITHOUT
                  "beschadigd", "beschadigde", "beschadiging", "schade", "gebarsten", "barst", "barsten",
                  "gebroken", "kapotte", "defecte", "broken", "cracked", "for parts", "werkt niet", "niet werkend"]
# "€ 50 per stuk" for a photo of four: the price is for one
_EACH = re.compile(r"(?<![a-z0-9])(?:\d+ stuk(?!s)|per stuk|per stuks|p st|p stuk|pst|per st|stuksprijs|prijs per|per item|each|ps)"
                   r"(?![a-z0-9])")
# "zonder accu", "excl. lader": what a listing does NOT include says nothing about what it is
_WITHOUT = re.compile(r"(?<![a-z0-9])(?:zonder|excl|exclusief|geen|without|excluding)\s+[a-z0-9]+")
# "... voor Einhell", "... for Makita": something made for a product of that brand
_FOR_BRAND = "|".join(sorted({re.escape(b) for b in BRANDS + MULTI_BRANDS}, key=len, reverse=True))


MAX_LISTINGS = 30  # cheapest comparable listings kept for the dashboard


@dataclass
class PriceEstimate:
    median: float
    low: float  # 25th percentile
    high: float  # 75th percentile
    count: int
    query: str
    prices: list = field(default_factory=list)  # every comparable asking price (outliers removed), sorted
    outliers: list = field(default_factory=list)  # prices left out as outliers
    listings: list = field(default_factory=list)  # cheapest comparable listings: {price, title, url, kind}
    as_of: str | None = None  # when Marktplaats was checked (ISO time)
    kind: str = "general"  # "exact" (same model), "custom" (your own search) or "general" (rough)
    model: str | None = None  # the type number compared, e.g. "S27C366EAU"
    search: str | None = None  # what was typed into Marktplaats
    be: int = 0  # how many of the compared listings come from 2dehands.be

    @property
    def url(self) -> str:
        return search_url(self.search or self.query)


def search_url(text: str) -> str:
    return page_url(text)


# a shop or company (Refurb Store B.V. and the like): a website link, paid placement or shop profile
BUSINESS_TRAITS = {"ADMARKT_CONSOLE", "PROFILE", "CONTACT_SALES_REPRESENTATIVES", "ETALAGE"}


# Refurbishers often post from an ordinary account that Marktplaats doesn't mark as a business (Diede, 8 Dec 2026:
# 8 of 18 Optiplex 3060 listings were dealers). Their seller name or sales text gives them away.
_DEALER_NAME = re.compile(
    r"(?<![a-z0-9])(?:computers?|computerwinkel|pc ?(?:shop|store|magazijn|magnaat|fee|service)|shop|store|webshop|"
    r"winkel|magazijn|groothandel|handel|handelsbedrijf|handelsonderneming|trading|vof|v ?o ?f|b ?v|bv|holding|"
    r"electronics?|elektronica|hardware|refurb\w*|resale|rebuy\w*|remarkt|used products|outlet|it en meer|"
    r"it ?(?:service|solutions|resale)|ict|services?|solutions|tech|techniek|deals?|dealstunter|kings?|macs|"
    r"[a-z]+handel|[a-z]{3,}pc)(?![a-z0-9])"
    r"| (?:nl|com|be|eu)$")  # "ReMarkt.nl" -> "remarkt nl"
_DEALER_TEXT = re.compile(
    r"staffelkorting|op voorraad|ruime voorraad|beperkte voorraad|direct leverbaar|welkom bij|wij bieden|bieden wij|"
    r"onze (?:web)?(?:winkel|shop|website|showroom|klanten)|openingstijden|incl(?:\.|usief)? btw|btw[- ]?factuur|"
    r"factuur met btw|\bbtw\b|a[- ]grade|b[- ]grade|refurbished|gereviseerd|zakelijke? (?:leasing|klanten)|"
    r"\d+ ?(?:maanden|mnd|jaar|j) garantie|garantie \d+ ?(?:maanden|mnd|jaar)|(?:met|incl|inclusief) (?:\d+ ?)?(?:maanden |mnd |jaar |j )?garantie|"
    r"(?<![a-z0-9])pc\d{3}[a-z]?(?![a-z0-9])|meerdere (?:stuks )?(?:beschikbaar|op voorraad|op lager)|\d+ (?:stuks )?(?:beschikbaar|op voorraad)|"
    r"\d+ van \d+ beschikbaar|black friday|eindejaar-?deal|wegens succes verlengd|retourkansje|"
    r"binnen \d+ werkdagen|kvk")  # text after normalize(): no punctuation, "[PC262]" -> "pc262" (a stock code)
# a private seller's own warranty: "nog 1 jaar garantie", "geen garantie", "3 jaar garantie geregistreerd, tot 2027"
_NOT_DEALER = re.compile(r"(?:geen|zonder|nog|fabrieks\w*) (?:\d+ ?)?(?:maanden |mnd |jaar |j )?(?:fabrieks)?garantie"
                         r"|(?:met |incl |inclusief )?(?:\d+ ?(?:maanden |mnd |jaar |j ))?garantie "
                         r"(?:tot|t m|geregistreerd|nog|loopt|via|bij|bewijs|aanwezig)")


def looks_like_dealer(li: dict) -> bool:
    """A shop that posts as a private seller: a shop-like seller name or shop sales text."""
    name = normalize((li.get("sellerInformation") or {}).get("sellerName") or "")
    if name and _DEALER_NAME.search(name):
        return True
    text = normalize(html.unescape(f"{li.get('title') or ''} {li.get('description') or ''}"))
    text = _NOT_DEALER.sub(" ", text)  # "nog 1 jaar garantie", "geen garantie": a private seller
    return bool(_DEALER_TEXT.search(text))


def is_business(li: dict) -> bool:
    seller = li.get("sellerInformation") or {}
    if seller.get("showWebsiteUrl"):
        return True
    if (li.get("priorityProduct") or "NONE") != "NONE":
        return True
    if str(li.get("itemId") or "").startswith("a"):
        return True  # "a1531206412": an Admarkt (business) ad; private ones are "m2455..."
    if BUSINESS_TRAITS & set(li.get("traits") or []):
        return True
    return looks_like_dealer(li)


def bulk_sellers(listings: list[dict], at_least: int = 3) -> set:
    """Sellers with several listings of the same search: a stock, not someone selling their own."""
    count: dict = {}
    for li in listings:
        sid = (li.get("sellerInformation") or {}).get("sellerId")
        if sid:
            count[sid] = count.get(sid, 0) + 1
    return {sid for sid, n in count.items() if n >= at_least}


def condition_of(li: dict) -> str:
    """The condition the seller picked on Marktplaats: "gebruikt", "zo goed als nieuw", "refurbished", "nieuw"..."""
    for a in (li.get("attributes") or []) + (li.get("extendedAttributes") or []):
        if isinstance(a, dict) and a.get("key") == "condition":
            return normalize(str(a.get("value") or ""))
    return ""


def comparable_listings(listings: list[dict], rule: Rule, exclude: list[str]) -> list[dict]:
    """Listings that meet the rule and contain none of the excluded words."""
    label = normalize(rule.label)
    excl = [x for x in (exclude or []) if x] + [w for w in ALWAYS_EXCLUDE if not token_in(w, label)]
    # "Hoes voor iPad 6", "Accu voor Makita", "Adapter voor Einhell": something for a product, not the product
    first = label.split()[0] if label else ""
    targets = (re.escape(first) + "|" if first else "") + _FOR_BRAND
    made_for = re.compile(rf"(?<![a-z0-9])(?:voor|for)(?: de| het| apple)? (?:{targets})(?![a-z0-9])")
    out, seen = [], set()
    bulk = bulk_sellers(listings)
    for li in listings:
        info = li.get("priceInfo") or {}
        if info.get("priceType") not in PRICED_TYPES or not info.get("priceCents"):
            continue
        title = html.unescape(li.get("title") or "")  # "iPad Pro 10.5&quot;" -> 'iPad Pro 10.5"'
        norm = _WITHOUT.sub(" ", normalize(title))
        if not rule.matches(norm) or any(token_in(x, norm) for x in excl) or (made_for and made_for.search(norm)):
            continue
        cond = condition_of(li)  # Diede compares with "Gebruikt" and "Zo goed als nieuw"
        if is_business(li) or (li.get("sellerInformation") or {}).get("sellerId") in bulk or cond == "refurbished" or (cond == "nieuw" and not rule.new_ok) \
                or (cond in ("niet werkend", "defect") and not rule.parts_ok):
            continue  # only private sellers count (Diede, 8 Nov 2026): a refurbisher's price is not what she gets
        if (not rule.parts_ok and is_part_listing(title, battery_ok=bool(rule.model))) or (not rule.new_ok and says_new(norm)):
            continue  # only a battery or keyboard for it, or new in a shop
        if printed_matter(title):
            continue  # a book or manual about it ("Fotograferen met de Nikon D7000")
        if rule.kit and not kit_compares(rule.kit, listing_kit(title, li.get("description") or "")):
            continue  # "zonder accu" lot vs a listing with batteries, or the other way round
        if rule.specs and not specs_compare(rule.specs, title, html.unescape(li.get("description") or "")):
            continue  # a 16 GB / 512 GB laptop vs a listing with 1 TB or 32 GB
        vip = li.get("vipUrl") or ""
        site = li.get("_site") or "marktplaats"
        key = (li.get("itemId") or vip, title, info.get("priceCents"))
        count = quantity(title)
        if count > 1 and _EACH.search(normalize(f"{title} {li.get('description') or ''}")):
            count = 1  # "4 x ... € 50 per stuk"
        # a shop listing the same thing three times counts once, and so does an ad placed on both Marktplaats and
        # 2dehands (same title and price; Marktplaats' "ook op 2dehands" keeps the same item number too)
        same = (normalize(title), info.get("priceCents"))
        if key in seen or same in seen:  # the same listing found by both searches
            continue
        seen.update((key, same))
        out.append({
            "price": round(info["priceCents"] / 100 / count, 2),  # "4 x FS 800/2 geleiderail" for € 50: € 12,50 each
            "title": title.strip()[:90],
            "url": (SITES.get(site, SITES["marktplaats"]) + vip) if vip.startswith("/") else (vip or None),
            "kind": "bid" if info.get("priceType") == "MIN_BID" else "fixed",  # "bieden vanaf" vs asking price
            **({"of": count, "total": round(info["priceCents"] / 100, 2)} if count > 1 else {}),
            **({"site": site} if site != "marktplaats" else {}),
        })
    return out


def summarize(found: list, query: str, min_count: int = 4) -> PriceEstimate | None:
    """found: comparable listings (dicts with a "price") or plain prices."""
    items = [x if isinstance(x, dict) else {"price": float(x)} for x in found]
    if len(items) < min_count:
        return None
    # "€ 1" or "€ 5" for a whole speaker is a placeholder ("bieden"), not a price: below a quarter of the median
    floor = statistics.median(x["price"] for x in items) / 4
    placeholders = [x["price"] for x in items if x["price"] < floor]
    items = [x for x in items if x["price"] >= floor]
    if len(items) < min_count:
        return None
    prices = sorted(x["price"] for x in items)
    q1, _, q3 = statistics.quantiles(prices, n=4)
    iqr = q3 - q1
    lo_fence, hi_fence = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    kept = [p for p in prices if lo_fence <= p <= hi_fence]
    if not kept:
        kept, lo_fence, hi_fence = prices, float("-inf"), float("inf")
    if len(kept) < min_count:
        return None
    outliers = sorted(placeholders + [p for p in prices if not lo_fence <= p <= hi_fence])
    lo, _, hi = statistics.quantiles(kept, n=4)
    shown = sorted((x for x in items if lo_fence <= x["price"] <= hi_fence and x.get("title")),
                   key=lambda x: x["price"])[:MAX_LISTINGS]
    be = sum(1 for x in items if x.get("site") == "2dehands" and lo_fence <= x["price"] <= hi_fence)
    return PriceEstimate(median=round(statistics.median(kept), 2), low=round(lo, 2), high=round(hi, 2),
                         count=len(kept), query=query, prices=[round(p, 2) for p in kept],
                         outliers=[round(p, 2) for p in outliers], listings=shown, be=be)


def cache_key(query: str, exclude: list[str]) -> str:
    return normalize(query) + "|" + ",".join(sorted(normalize(x) for x in exclude or []))


# robots.txt of Marktplaats and 2dehands asks bots not to use /lrp/api/search; the normal search page /q/<words>/ is
# allowed and carries the same listings (30 per page) in its __NEXT_DATA__ script (Diede, 2 Dec 2026)
PER_PAGE = 30
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def page_url(query: str, site: str = "marktplaats", page: int = 1) -> str:
    path = quote(normalize(query).replace(" ", "+"), safe="+")
    return f"{SITES[site]}/q/{path}/" + (f"p/{page}/" if page > 1 else "")


def listings_from_page(text: str) -> tuple[list[dict], int | None]:
    """The listings and total hit count on a search page."""
    m = _NEXT_DATA.search(text or "")
    if m:
        data = json.loads(m.group(1))
        res = ((data.get("props") or {}).get("pageProps") or {}).get("searchRequestAndResponse") or {}
    elif (text or "").lstrip().startswith("{"):
        res = json.loads(text)  # a bare JSON answer (tests)
    else:
        raise ValueError("no listings on the search page (the page layout may have changed)")
    return res.get("listings") or [], res.get("totalResultCount")


def search(http, query: str, site: str = "marktplaats", pages: int = 1) -> list[dict]:
    """One Marktplaats (or 2dehands) search, as typed on the website: 30 results per page."""
    found: list[dict] = []
    for page in range(1, pages + 1):
        rows, total = listings_from_page(http.text(page_url(query, site, page)))
        found += rows
        if len(rows) < PER_PAGE or (total is not None and page * PER_PAGE >= total):
            break
    if site != "marktplaats":
        found = [{**li, "_site": site} for li in found]
    return found


def best_estimate(listings: list[dict], rules: list[Rule], exclude: list[str],
                  min_count: int = 4) -> tuple[PriceEstimate, Rule] | None:
    """Try the rules from most to least specific on the same search results."""
    for rule in rules:
        est = summarize(comparable_listings(listings, rule, exclude), rule.label, min_count)
        if est:
            return est, rule
    return None
