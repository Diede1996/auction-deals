"""Trial (Diede, 15 Dec 2026): are NEW products on sale at webshops worth buying to resell?

Three times a day the bot reads Pepper.com's public RSS feeds "heet" (voted up) and "nieuw" (robots.txt allows
/rss for every user agent), keeps the deals whose title names a brand and a type number, and compares the deal
price with what private sellers ask on Marktplaats for the same model (same rules as for auction lots, but new
listings count too, because the deal is new). Every deal checked is kept for 30 days in the private repository
(data/webshop-deals.json), so after two weeks the numbers say whether this is worth it.

Since 15 Dec 2026 also (Diede): iBOOD's daily deal mail in the bot's mailbox (its site blocks the reader) and
VakantieVeilingen's new product auctions ("koop direct" price). No other shop pages, no Pepper deal pages, no
search pages. The feed's text is not sent to
Claude/Haiku (Pepper's robots.txt keeps AI crawlers out), the matching is the bot's own.
"""
from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

from .identify import Rule, SearchPlan, brand_in, plan_for
from .models import Lot, WatchItem
from .pricing import PriceFinder
from .util import normalize

log = logging.getLogger(__name__)

FEEDS = {"heet": "https://nl.pepper.com/rss/hot", "nieuw": "https://nl.pepper.com/rss/nieuw"}  # nieuw: ~30 deals per ~9 h
PEPPER_NS = "{http://www.pepper.com/rss}"
SELL_SHARE = 0.85  # what you get of the median asking price (Vinted/Marktplaats: 80-90%, selling-speed analysis Dec 2026)
MIN_PROFIT = 25.0  # a hit: at least this much left after buying (Diede's minimum per item)
MIN_PRICE = 20.0  # cheaper deals are not worth a sale's half hour
KEEP_DAYS = 30
# not a product you can resell: subscriptions, vouchers, food, game codes, travel ("na cashback", "2+1 gratis" and
# "met code" are fine: they only say how the price comes about)
VERSION = 5  # bump when the judging changes: saved deals are judged again
_SKIP = re.compile(r"(?<![a-z0-9])(?:abonnement|jaarabonnement|voucher|cadeaukaart|giftcard|tegoed"
                   r"|punten|sim only|simonly|ebook|e book|game pass|ps plus|spotify|netflix"
                   r"|disney|videoland|chips|koffie|cups|capsules|pods|chocolade|bier|wijn|whisky|sokken|tickets?"
                   r"|vakantie|hotel|vlucht|reis)(?![a-z0-9])")
_TEMP = re.compile(r"^\s*-?\d+°\s*-\s*")  # "121° - Knipex ...": Pepper's vote temperature
# shop and price talk in Pepper titles: "... voor €240,95 bij Amazon.nl", "@ Coolblue", "[Amazon BE]", "(grijs) - na cashback"
_TITLE_NOISE = [re.compile(p, re.I) for p in (
    r"\s+(?:voor|vanaf|nu|slechts|v\.a\.?)\s+€\s?[\d.,]+.*$", r"\s+€\s?[\d.,]+.*$", r"\s+@\s+.*$", r"\s+bij\s+[A-Z][\w.]*.*$",
    r"^\s*\[[^\]]*\]\s*", r"\s+-\s+na cashback.*$", r"\s*\((?:grijs|zwart|wit|blauw|rood|groen|roze|zilver)\)",
)]
# brands that are also ordinary Dutch words: "Anker" is an anchor ("Anker ketting 25 m")
_NOT_THE_BRAND = {"anker": ("ketting", "kg", "boot", "bootanker", "touw", "lijn", "dreg")}
_LEGO = re.compile(r"(?<![a-z0-9])lego(?![a-z0-9]).*?(?<![0-9])(\d{5})(?![0-9])")


def price_of(text: str | None) -> float | None:
    """ "€17,19" / "€1.305,62" / "17.19" -> 17.19"""
    if not text:
        return None
    m = re.search(r"\d[\d.]*(?:,\d{1,2})?", text.replace(" ", " "))
    if not m:
        return None
    s = m.group(0)
    s = s.replace(".", "").replace(",", ".") if "," in s else (s if re.fullmatch(r"\d+\.\d{1,2}", s) else s.replace(".", ""))
    try:
        return float(s)
    except ValueError:
        return None


def parse_feed(xml_text: str, feed: str = "heet") -> list[dict]:
    """The deals in one RSS feed: {id, title, price, shop, url, category, published, feed}."""
    out = []
    root = ET.fromstring(xml_text)
    for item in root.iter("item"):
        title = _TEMP.sub("", html.unescape((item.findtext("title") or "").strip()))
        merchant = item.find(f"{PEPPER_NS}merchant")
        shop = merchant.get("name") if merchant is not None else None
        price = price_of(merchant.get("price")) if merchant is not None else None
        guid = (item.findtext("guid") or item.findtext("link") or "").strip()
        when = item.findtext("pubDate")
        try:
            published = parsedate_to_datetime(when).isoformat() if when else None
        except (TypeError, ValueError):
            published = None
        if not guid or not title:
            continue
        out.append({"id": guid, "title": title, "price": price, "shop": shop, "url": guid,
                    "category": (item.findtext("category") or "").strip(), "published": published, "feed": feed})
    return out


def clean_title(title: str) -> str:
    for rx in _TITLE_NOISE:
        title = rx.sub("", title)
    return title.strip(" -|,") or title


def plan(title: str) -> SearchPlan | None:
    """How to compare the deal on Marktplaats: the exact model when the title names a type number, otherwise a
    rough comparison by brand and product words (kind "general"; Diede wants those too, 15 Dec 2026)."""
    title = clean_title(title)
    lego = _LEGO.search(normalize(title))
    if lego:
        code = lego.group(1)
        return SearchPlan("custom", [f"lego {code}"], [Rule([("lego",), (code,)], label=f"lego {code}", new_ok=True)],
                          model=code, brand="lego")
    brand = brand_in(title) or (normalize(title).split() or [""])[0]
    if not brand or not brand.isalpha() or len(brand) < 3:
        return None
    p = plan_for(WatchItem(name="Webshop deal", keywords=[brand]), Lot("pepper", "x", title, "", None, None))
    if not p or p.kind not in ("exact", "general") or not p.rules:
        return None
    if re.search(r"(?<![a-z])tab(?![a-z])", normalize(title)) and "tab" not in p.searches[0].split():
        return None  # "Galaxy Tab A11+" was looked up as the Galaxy A11 phone
    for rule in p.rules:
        rule.new_ok = True  # the deal is new: new listings by private sellers compare too
    return p


def judge(deal: dict, finder: PriceFinder) -> dict:
    """Adds status / resale / profit to the deal."""
    norm = normalize(deal["title"])
    if deal.get("price") is None or deal["price"] < MIN_PRICE:
        return {**deal, "status": "goedkoop"}
    if _SKIP.search(norm):
        return {**deal, "status": "geen product"}
    p = plan(deal["title"])
    if not p:
        return {**deal, "status": "geen typenummer"}
    item = WatchItem(name="Webshop deal", keywords=[p.brand or "x"], exclude=list(_NOT_THE_BRAND.get(p.brand or "", ())))
    est = finder.for_plan(item, p, prefix="webshop")
    out = {**deal, "model": p.model, "search": p.searches[0]}
    if not est:
        return {**out, "status": "te weinig op Marktplaats"}
    if est.kind != "exact":
        out["rough"] = True  # no type number: compared by brand and product words (est.search says which)
        out["search"] = est.search or out["search"]
    resale = round(est.median * SELL_SHARE, 2)
    profit = round(resale - deal["price"], 2)
    return {**out, "status": "hit" if profit >= MIN_PROFIT else "te weinig marge", "median": est.median,
            "count": est.count, "resale": resale, "profit": profit, "mp": est.url,
            "examples": [{"price": x["price"], "title": x["title"], "url": x.get("url")} for x in est.listings[:5]]}


USER_AGENT = "auction-deals/1.0 (private deal reader)"


_LAST_HIT: dict[str, float] = {}


def fetch_feed(url: str) -> str:
    """The feed with plain requests and an honest user agent (not the browser-like client used elsewhere)."""
    import time

    import requests
    host = url.split("/")[2]
    wait = 2.0 - (time.monotonic() - _LAST_HIT.get(host, 0.0))
    if wait > 0:
        time.sleep(wait)  # one request per 2 s per site
    _LAST_HIT[host] = time.monotonic()
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    return r.text


# iBOOD (Diede, 15 Dec 2026): robots.txt allows everything except /en/ and /es/; its offers sitemap lists every
# Dutch deal page (/nl/s-nl/o/...). New ones (lastmod within IBOOD_DAYS) are read once, slowly, at most IBOOD_MAX
# pages a run. The price comes from the page's structured data (JSON-LD / meta tags).
IBOOD_SITEMAP = "https://www.ibood.com/sitemap/offers.xml"
IBOOD_DAYS = 2
IBOOD_MAX = 40
_SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def ibood_urls(xml_text: str, now: datetime, days: float = IBOOD_DAYS) -> list[str]:
    """Dutch iBOOD offer pages changed in the last `days`, newest first."""
    out = []
    for u in ET.fromstring(xml_text).iter(f"{_SITEMAP_NS}url"):
        loc = (u.findtext(f"{_SITEMAP_NS}loc") or "").strip()
        mod = (u.findtext(f"{_SITEMAP_NS}lastmod") or "").strip()
        if "/nl/s-nl/o/" not in loc or not mod:
            continue
        try:
            t = datetime.fromisoformat(mod.replace("Z", "+00:00"))
        except ValueError:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=now.tzinfo)
        if now - t <= timedelta(days=days):
            out.append((t, loc))
    return [loc for _, loc in sorted(out, reverse=True)]


def _ld_products(page: str):
    import json
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                if x.get("@type") in ("Product", ["Product"]):
                    yield x
                stack.extend(v for v in x.values() if isinstance(v, (dict, list)))
            elif isinstance(x, list):
                stack.extend(x)


def ibood_deal(url: str, page: str) -> dict | None:
    """Title and current price of one iBOOD offer page; None when the page doesn't say."""
    title, price = None, None
    for prod in _ld_products(page):
        title = title or prod.get("name")
        offers = prod.get("offers")
        for o in offers if isinstance(offers, list) else [offers]:
            if isinstance(o, dict) and price is None:
                price = price_of(str(o.get("price") or o.get("lowPrice") or "")) if (o.get("price") or o.get("lowPrice")) else None
    if not title:
        m = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', page)
        title = html.unescape(m.group(1)) if m else None
    if price is None:
        m = re.search(r'<meta[^>]+(?:property|itemprop)="(?:product:price:amount|price)"[^>]+content="([^"]+)"', page)
        price = price_of(m.group(1)) if m else None
    if not title:
        return None
    return {"id": url, "title": html.unescape(title).strip(), "price": price, "shop": "iBOOD", "url": url,
            "category": "", "published": None, "feed": "ibood"}


def ibood_deals(fetch, known: set, now: datetime) -> list[dict]:
    out = []
    try:
        urls = [u for u in ibood_urls(fetch(IBOOD_SITEMAP), now) if u not in known][:IBOOD_MAX]
    except Exception as e:
        log.warning("webshop deals: iBOOD sitemap: %s", e)
        return out
    for url in urls:
        try:
            d = ibood_deal(url, fetch(url))
        except Exception as e:
            log.warning("webshop deals: iBOOD %s: %s", url, e)
            continue
        if d:
            out.append(d)
    log.info("webshop deals: iBOOD %d new offer pages read, %d with a title", len(urls), len(out))
    return out


# ---------------------------------------------------------------- iBOOD's newsletter (Diede, 15 Dec 2026)
# iBOOD's site answers 403 to the reader from GitHub, so its daily deal mail is read instead, from the bot's
# alerts mailbox (ALERTS_EMAIL, like the Troostwijk mails). Only mails from iBOOD are used; no link in them is
# opened (no clicks, no tracking): title and price come from the mail itself. Mails are never stored.
_PRICE = re.compile(r"€\s?(\d{1,5}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+),?-?")
_NOT_DEAL_PRICE = re.compile(r"(?:verzend|bezorg|shipping|levering|korting|bespaar|save|t\.w\.v|twv)[^€]{0,20}€", re.I)
_MAIL_JUNK = re.compile(r"^(?:bekijk|shop|koop|ontdek|bestel|naar|meer|lees|klik|bekijk deal|view|buy|afmelden|uitschrijven"
                        r"|voorkeuren|privacy|webversie|online bekijken|app)\b", re.I)


def ibood_mail_deals(html_text: str, sent: datetime | None) -> list[dict]:
    """Deals in one iBOOD newsletter: for each link with a product name (its text or its image's alt text), the
    lowest euro amount in the block around it ("van € 129,95 voor € 59,95": 59,95; shipping costs left out)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html_text, "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a"):
        img = a.find("img")
        title = " ".join(a.get_text(" ", strip=True).split()) or (img.get("alt", "").strip() if img else "")
        if len(title) < 8 or _MAIL_JUNK.match(title) or "€" in title or normalize(title) in seen:
            continue
        block = a
        price = None
        for _ in range(6):  # climb to the cell or table that also holds the price
            block = block.parent
            if block is None:
                break
            text = " ".join(block.get_text(" ", strip=True).split())
            text = _NOT_DEAL_PRICE.sub(" ", text)
            amounts = [price_of(m.group(0)) for m in _PRICE.finditer(text)]
            amounts = [x for x in amounts if x]
            if amounts:
                price = min(amounts)
                break
        if price is None:
            continue
        seen.add(normalize(title))
        key = "ibood-mail:" + normalize(title)
        out.append({"id": key, "title": title, "price": price, "shop": "iBOOD (mail)", "url": "https://www.ibood.com/nl/s-nl/",
                    "category": "", "published": sent.isoformat() if sent else None, "feed": "ibood-mail"})
    return out


def _diag_mail(body: str) -> None:
    """TEMPORARY (15 Dec 2026): an iBOOD mail gave no deals; save its link structure privately to fix the reader."""
    from bs4 import BeautifulSoup

    from . import private_repo
    soup = BeautifulSoup(body, "html.parser")
    rows = []
    for a in soup.find_all("a")[:120]:
        img = a.find("img")
        parent = a.parent.parent if a.parent is not None and a.parent.parent is not None else a.parent
        rows.append({"text": a.get_text(" ", strip=True)[:120], "alt": (img.get("alt") if img else None),
                     "host": (a.get("href") or "")[:40], "around": " ".join((parent.get_text(" ", strip=True) if parent else "").split())[:300]})
    text = " ".join(soup.get_text(" ", strip=True).split())
    euros = [m.start() for m in re.finditer("€", text)][:40]
    private_repo.put_json("diag/ibood-mail.json", {"links": rows, "euro_snippets": [text[max(0, i - 120):i + 30] for i in euros],
                                                     "length": len(body)}, "iBOOD mail structure (temporary) [skip ci]")


def ibood_mail(mailbox, now: datetime, days: int = 2) -> list[dict]:
    from .mail_alerts import html_of
    out = []
    try:
        messages = mailbox.messages(now - timedelta(days=days), limit=120)
    except Exception as e:
        log.warning("webshop deals: alerts mailbox: %s", e)
        return out
    mails = 0
    for msg in messages:
        sender = (msg.get("From") or "") + " " + (msg.get("Reply-To") or "")
        body = html_of(msg)
        # a mail forwarded by Diede comes from Diede: then the forwarded header ("Van: iBOOD ...") or the links say it
        forwarded = re.search(r"(?:van|from)\s*:\s*[^\n<]{0,80}ibood", re.sub(r"<[^>]+>", " ", body), re.I) \
            or body.lower().count("ibood.com") >= 5
        if "ibood" not in sender.lower() and not forwarded:
            continue
        mails += 1
        try:
            sent = parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else None
        except (TypeError, ValueError):
            sent = None
        found = ibood_mail_deals(body, sent)
        if not found:
            _diag_mail(body)
        out += found
    log.info("webshop deals: %d iBOOD mail%s, %d deals in them", mails, "" if mails == 1 else "s", len(out))
    return out


# ---------------------------------------------------------------- VakantieVeilingen (Diede, 15 Dec 2026)
# robots.txt allows everything but /boeken/ and /checkout/; the terms (Dec 2024) only ban bid robots. Its
# "auctions-new" sitemap lists new auctions; product ones (/producten/) are read once. The deal price is the
# "Koop hem direct" price (auction and shipping costs included): what you would pay without bidding. No bids.
VV_SITEMAP = "https://www.vakantieveilingen.nl/sitemaps/auctions-new.xml"
VV_MAX = 40
_VV_DIRECT = re.compile(r"direct[^€]{0,60}€\s?(\d{1,5}(?:\.\d{3})*(?:,\d{1,2})?)", re.I)


def vv_urls(xml_text: str) -> list[str]:
    return [loc for u in ET.fromstring(xml_text).iter(f"{_SITEMAP_NS}url")
            if "/producten/" in (loc := (u.findtext(f"{_SITEMAP_NS}loc") or "").strip())]


def vv_deal(url: str, page: str) -> dict | None:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(page, "html.parser")
    meta = soup.find("meta", attrs={"property": "og:title"})
    h1 = soup.find("h1")
    title = (h1.get_text(" ", strip=True) if h1 else "") or (meta.get("content", "") if meta else "")
    m = _VV_DIRECT.search(" ".join(soup.get_text(" ", strip=True).split()))
    if not title:
        return None
    return {"id": url, "title": html.unescape(title).strip(), "price": price_of(m.group(1)) if m else None,
            "shop": "VakantieVeilingen (koop direct)", "url": url, "category": "", "published": None, "feed": "vakantieveilingen"}


def vv_deals(fetch, known: set) -> list[dict]:
    out = []
    try:
        urls = [u for u in vv_urls(fetch(VV_SITEMAP)) if u not in known][:VV_MAX]
    except Exception as e:
        log.warning("webshop deals: VakantieVeilingen sitemap: %s", e)
        return out
    for url in urls:
        try:
            d = vv_deal(url, fetch(url))
        except Exception as e:
            log.warning("webshop deals: VakantieVeilingen %s: %s", url.rsplit("/", 1)[-1], e)
            continue
        if d:
            out.append(d)
    log.info("webshop deals: VakantieVeilingen %d new product auctions read, %d with a direct price", len(urls),
             sum(1 for d in out if d["price"]))
    return out


# iBOOD's site answers 403 to this honest reader from GitHub (15 Dec 2026): off; no tricks to get past a block
def run(fetch, saved: dict | None, now: datetime, finder: PriceFinder, ibood: bool = False, mailbox=None,
        vakantieveilingen: bool = True) -> dict:
    """Read the feeds (fetch(url) -> text), judge deals not seen before, and return the new saved state."""
    saved = saved or {}
    deals = {d["id"]: d for d in saved.get("deals") or [] if isinstance(d, dict) and d.get("id")}
    fetched = 0
    for feed, url in FEEDS.items():
        try:
            items = parse_feed(fetch(url), feed)
        except Exception as e:  # feed down or changed: try again next run
            log.warning("webshop deals: %s feed: %s", feed, e)
            continue
        fetched += len(items)
        for d in items:
            if d["id"] in deals and deals[d["id"]].get("v") == VERSION:
                continue
            old = deals.get(d["id"]) or {}
            deals[d["id"]] = {**judge(d, finder), "checked": old.get("checked") or now.isoformat(), "v": VERSION}
    items = (ibood_deals(fetch, set(deals), now) if ibood else []) + (ibood_mail(mailbox, now) if mailbox else []) \
        + (vv_deals(fetch, set(deals)) if vakantieveilingen else [])
    if items:
        fetched += len(items)
        for d in items:
            if d["id"] in deals and deals[d["id"]].get("v") == VERSION:
                continue
            old = deals.get(d["id"]) or {}
            deals[d["id"]] = {**judge(d, finder), "checked": old.get("checked") or now.isoformat(), "v": VERSION}
    for key, d in list(deals.items()):  # judged by older rules and no longer in the feeds: judge again
        if d.get("v") != VERSION:
            base = {k: d.get(k) for k in ("id", "title", "price", "shop", "url", "category", "published", "feed")}
            deals[key] = {**judge(base, finder), "checked": d.get("checked") or now.isoformat(), "v": VERSION}
    cutoff = now - timedelta(days=KEEP_DAYS)
    kept = [d for d in deals.values() if datetime.fromisoformat(d["checked"]) >= cutoff]
    kept.sort(key=lambda d: d["checked"], reverse=True)
    runs = (saved.get("runs") or [])[-60:] + [{"at": now.isoformat(), "feed_items": fetched,
                                               "lookups": finder.lookups}]
    started = saved.get("started") or now.isoformat()
    return {"generated": now.isoformat(), "started": started, "deals": kept, "runs": runs,
            "rules": {"sell_share": SELL_SHARE, "min_profit": MIN_PROFIT, "min_price": MIN_PRICE}}


def summary(state: dict, since: datetime | None = None) -> dict:
    """Counts per status (and the hits) since a moment, for the mail and the evaluation."""
    deals = [d for d in state.get("deals") or []
             if not since or datetime.fromisoformat(d["checked"]) >= since]
    counts: dict[str, int] = {}
    for d in deals:
        counts[d["status"]] = counts.get(d["status"], 0) + 1
    hits = sorted((d for d in deals if d["status"] == "hit"), key=lambda d: -d.get("profit", 0))
    compared = [d for d in deals if "profit" in d]
    return {"total": len(deals), "counts": counts, "hits": hits, "compared": len(compared),
            "best": sorted(compared, key=lambda d: -d["profit"])[:5]}


def main(root, now: datetime, dry_run: bool = False) -> int:
    import json
    from pathlib import Path

    from . import private_repo
    from .http import Http
    from .storage import load_yaml

    config = load_yaml(Path(root) / "config.yml")
    local = Path(root).resolve().parent / "auction-private" / "data" / "webshop-deals.json"  # cloned by the workflow
    saved = json.loads(local.read_text()) if local.exists() else {}
    http = Http(delay=float((config.get("http") or {}).get("delay_seconds") or 1.5))
    finder = PriceFinder(http, saved.get("prices") or {}, now, max_lookups=120)
    from .mail_alerts import Mailbox
    state = run(fetch_feed, saved, now, finder, mailbox=Mailbox.from_env())
    finder.prune()
    state["prices"] = finder.cache
    s = summary(state, now - timedelta(hours=1))
    log.info("webshop deals: %d new, %s", s["total"], s["counts"])
    for d in s["hits"]:
        log.info("HIT %s | €%.2f at %s | Marktplaats median €%.0f (%d) | profit €%.0f", d["title"][:70], d["price"],
                 d.get("shop"), d["median"], d["count"], d["profit"])
    for d in s["best"]:
        log.info("best %s | €%.2f | median €%.0f | profit €%.0f", d["title"][:70], d["price"], d["median"], d["profit"])
    if dry_run:
        return 0
    if not private_repo.put_json("data/webshop-deals.json", state, "Webshop deals trial [skip ci]", config):
        log.error("webshop deals: couldn't save to the private repository")
        return 1
    return 0
