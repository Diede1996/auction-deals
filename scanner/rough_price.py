"""A rough price for watchlist lots that got no Marktplaats price (Diede, 15 Dec 2026).

About half of the watchlist lots get no Marktplaats price: too few private sellers offer the same model (see the
funnel analysis of 24 Nov and the live test of 3 Dec 2026). Without a price they have no max bid and vanish from the
dashboard. Diede asked to see them anyway, apart from the list and clearly marked, with a rough estimate "based on
the age, wear and new price", so Diede decides.

How it works, once a day after Claude's buy advice (advice_ai.py):
- lots without a Marktplaats price and without a price from Claude's advice, closing within 7 days, not wine,
  spirits, mixed lots or clothing (Vinted is the channel there), not always shown (Dyson);
- Claude (Haiku) reads the title, the description and the lot's first photo, and names the product, its new
  price, the year it came out, the visible condition and a range of what private sellers ASK for it on Marktplaats
  (low-high, per piece), with how sure it is. Claude never sees the bid;
- when Claude isn't sure of the new price (a model it doesn't know, or one from 2025 on), it is asked again with one
  web search for the current Dutch new price, with the link (Diede: first own knowledge, search only when unsure;
  about $0.01 a search, at most rough_price.web_searches_per_run a day);
- the bot works out a careful max bid from the LOW end of that range, with Diede's usual rules (75% of the asking
  price, margin, EUR 25 per item / EUR 50 electronics, EUR 40 per lot, the drive);
- each lot title is asked about once (saved under a hash of title and count); identical lots share one question;
  bids and max bids are updated every run.

The result goes to the private repository (data/rough-prices.json), Troostwijk lots included. The dashboard shows
the ones Claude is fairly sure of and that still have room to bid, in a collapsed section marked as a rough
estimate. It is never a Marktplaats price: the new price is looked up, but the second-hand range is Claude's
judgment of how fast this kind of thing loses value.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from . import advice, claude_check

log = logging.getLogger(__name__)

MODEL = claude_check.MODEL
PATH = "data/rough-prices.json"
SKIP_ITEMS = advice.SKIP_ITEMS | {"Suit / formalwear", "Outdoor jacket"}  # clothing sells on Vinted, own price table
WINDOW_HOURS = advice.WINDOW_HOURS  # lots closing within a week, as Claude's buy advice
KEEP_HOURS = 48  # estimates of closed lots are kept this long, then dropped
MAX_ASK = 200  # new lots asked about per run (a normal day has 20-40)
MAX_IMAGE_BYTES = 1_500_000
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}

SYSTEM = """You help a Dutch part-time reseller (Diede) who buys lots at Dutch/Belgian online auctions and resells
them second hand on Marktplaats and 2dehands. For this lot the bot found too few comparable Marktplaats listings,
so it has no market price. Give a ROUGH estimate from what you know, and be honest about how sure you are.

From the lot text and photo, give:
- product: what it is, brand and type number as precisely as the lot says (Dutch, short).
- newPrice: the current new price in EUR in the Netherlands of ONE piece (street price at a normal shop, not the
  list price), or null when you don't know the model. If the model is no longer sold, use its last new price.
- newPriceSource: the shop or site (and its link) where you found the new price, or null when it's from memory.
- newPriceSure: true only when you know this exact model and its current Dutch new price well (within ~15%) from
  your own knowledge or a search. false when you are unsure, the model is new to you, or it may be a recent model
  (2025 or later) whose price you can't know. The bot looks the price up on the web when this is false.
- year: the year this model came on the market, or null.
- condition: "nieuw" (new, in box), "zo goed als nieuw", "gebruikerssporen" (normal wear, scratches, dirt),
  "veel gebruikt" (heavy wear, rust, damage) or "onbekend". Judge from the photo and the text.
- low / high: the range of asking prices in EUR that PRIVATE sellers on Marktplaats ask for ONE piece of this model
  in this condition (used unless the lot is new). Think: new price, minus how fast this kind of thing loses value
  with age and wear, and how much demand there is second hand. Be careful rather than optimistic: low is what a
  cheap but normal ad asks, high what a good ad asks.
- confidence: "hoog" only when the type number is clear and you know this model and its second-hand market well;
  "middel" when the model is clear but you are less sure of its price; "laag" when the lot doesn't say which model
  it is, holds several different things, or you are guessing.
- reason: one short Dutch sentence: the new price, age and condition that the range is based on.
Never invent a type number. Price ONE piece, even when the lot holds several."""

SCHEMA = {
    "type": "object",
    "properties": {
        "product": {"type": "string"},
        "newPrice": {"type": ["integer", "null"]},
        "newPriceSource": {"type": ["string", "null"]},
        "newPriceSure": {"type": "boolean"},
        "year": {"type": ["integer", "null"]},
        "condition": {"type": "string",
                      "enum": ["nieuw", "zo goed als nieuw", "gebruikerssporen", "veel gebruikt", "onbekend"]},
        "low": {"type": "integer"},
        "high": {"type": "integer"},
        "confidence": {"type": "string", "enum": ["hoog", "middel", "laag"]},
        "reason": {"type": "string"},
    },
    "required": ["product", "newPrice", "newPriceSource", "newPriceSure", "year", "condition", "low", "high", "confidence", "reason"],
    "additionalProperties": False,
}


def text_hash(lot: dict) -> str:
    raw = f"{lot.get('title')}|{lot.get('units')}"  # not the description: a day without it shouldn't ask again
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def candidates(lots: list[dict], adv: dict, now: datetime) -> list[dict]:
    """Lots that have no price from Marktplaats, the price table, your own values or Claude's advice."""
    out = []
    for lot in lots:
        if lot.get("item") in SKIP_ITEMS or lot.get("repairOf") in SKIP_ITEMS or lot.get("alwaysShow"):
            continue
        if lot.get("mp") or lot.get("marketSource") in ("manual", "table") or lot.get("market"):
            continue
        a = adv.get(lot.get("key")) or {}
        if a.get("price") is not None:
            continue  # Claude priced it from 2dehands or a lookup
        closes = advice._closes(lot)
        if not closes or closes < now or closes > now + timedelta(hours=WINDOW_HOURS):
            continue
        out.append(lot)
    return out


TYPE_NUMBER = re.compile(r"\b(?=[a-z0-9./-]*\d)(?=[a-z0-9./-]*[a-z])[a-z0-9][a-z0-9./-]{1,}\b|\b\d{2,}\b|\b\d+-\d+\b", re.I)
NOT_A_TYPE = re.compile(r"^\d+([.,]\d+)?(x|st|stuks|gb|tb|mm|cm|m|kg|w|kw|v|ah|l|inch|bar|pk|cc)$|^(19|20)\d\d$", re.I)


def has_type_number(text: str) -> bool:
    """A type number in the lot text ("HRX476", "GBH 2-26", "455 G9", "FAB28LB1"); counts, sizes, units and years
    ("10x", "18V", "5.5", "2021") don't count."""
    return any(not NOT_A_TYPE.match(m.group(0)) for m in TYPE_NUMBER.finditer(text or ""))


def lot_prompt(lot: dict) -> str:
    lines = [f"LOT: {lot.get('title')}", f"Category: {lot.get('item')}"]
    if lot.get("units") and int(lot["units"]) > 1:
        lines.append(f"Pieces in the lot: {lot['units']} (price one piece)")
    if lot.get("description"):
        lines.append(f"Description: {' '.join(str(lot['description']).split())[:600]}")
    if lot.get("auction"):
        lines.append(f"Auction: {lot['auction']}")
    return "\n".join(lines)


def fetch_image(http, url: str | None) -> dict | None:
    """The lot's photo as an image block, or None (no photo, too big, not an image, or the site said no)."""
    if not url or not http:
        return None
    try:
        r = http.get(url, timeout=20)
        if r.status_code != 200:
            return None
        kind = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
        body = r.content
        if kind not in IMAGE_TYPES:  # some sites send images without a proper type: look at the first bytes
            kind = ("image/jpeg" if body[:3] == b"\xff\xd8\xff" else "image/png" if body[:8] == b"\x89PNG\r\n\x1a\n"
                    else "image/webp" if body[8:12] == b"WEBP" else "image/gif" if body[:4] == b"GIF8" else "")
        if not kind or not body or len(body) > MAX_IMAGE_BYTES:
            return None
        return {"type": "image", "source": {"type": "base64", "media_type": kind,
                                            "data": base64.b64encode(body).decode("ascii")}}
    except Exception:  # a photo is a nice-to-have: without it Claude judges from the text
        return None


WEB_SEARCH = {"type": "web_search_20260318", "name": "web_search", "max_uses": 1}
# on the first test run (15 Dec 2026) Claude answered all 24 lots from memory when web search was only offered
SEARCH_NOTE = ("\n\nFIRST use web search once: look up the current new price of this exact model in the Netherlands "
               "(a Dutch shop, the brand's dealer, or Tweakers Pricewatch / Kieskeurig), then answer with that price "
               "and its link in newPriceSource. Only skip the search when the lot doesn't say which model it is.")


def ask(client, lot: dict, image: dict | None, search: bool = False) -> dict | None:
    """Claude's estimate for one lot. search: Claude may look the new price up on the web (one search, $0.01).
    A photo the API refuses, or a search that goes wrong, is retried without it."""
    content = ([image] if image else []) + [{"type": "text", "text": lot_prompt(lot) + (SEARCH_NOTE if search else "")}]
    kw = {"tools": [WEB_SEARCH]} if search else {}
    try:
        r = client.messages.create(
            model=MODEL, max_tokens=6000, system=SYSTEM,
            output_config={"effort": "medium" if search else "low",
                           "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": content}], **kw)
    except Exception as e:  # anthropic.APIError, a photo the API refused, network trouble
        log.warning("rough price: Claude call failed%s%s: %s", " (with photo)" if image else "",
                    " (with web search)" if search else "", type(e).__name__)
        if image:
            return ask(client, lot, None, search)
        if search:
            return ask(client, lot, None, False)
        return None
    if r.stop_reason != "end_turn":
        log.info("rough price: Claude stopped (%s)%s", r.stop_reason, " with web search" if search else "")
        return ask(client, lot, image, False) if search else None
    texts = [b.text for b in r.content if getattr(b, "type", "") == "text" and getattr(b, "text", "").strip()]
    try:
        j = json.loads(texts[-1]) if texts else None
    except json.JSONDecodeError:
        j = None
    if not isinstance(j, dict):
        log.info("rough price: no readable answer%s", " with web search" if search else "")
        return ask(client, lot, image, False) if search else None
    try:
        low, high = int(j.get("low") or 0), int(j.get("high") or 0)
    except (TypeError, ValueError):
        return None
    if low <= 0 or high < low:
        log.info("rough price: no usable range (%s-%s)", low, high)
        return None
    j["low"], j["high"] = low, high
    if j.get("confidence") != "laag" and not has_type_number(f"{lot.get('title')} {lot.get('description') or ''}"):
        j["confidence"] = "laag"  # "Sloophamer HILTI": a brand and a kind of machine is no model (test 15 Dec 2026)
    j["photo"] = bool(image)
    j["searchTried"] = search
    used = getattr(getattr(getattr(r, "usage", None), "server_tool_use", None), "web_search_requests", None)
    j["searched"] = bool(used) if used is not None else any(
        getattr(b, "type", "") == "server_tool_use" for b in r.content)
    return j


def careful_max_bid(lot: dict, settings: dict, low: float) -> int:
    """The max bid when the lot sells at the LOW end of Claude's range, with the usual rules (75%, margin, floors,
    the drive). Without a Marktplaats max bid the whole drive counts for this lot: careful again."""
    units = max(1, int(lot.get("units") or 1))
    return advice.max_bid({**lot, "maxBid": None}, settings, low * units)


def entry_for(lot: dict, j: dict, now: datetime) -> dict:
    return {"hash": text_hash(lot), "at": now.isoformat(),
            "product": str(j.get("product") or "")[:120], "newPrice": j.get("newPrice"),
            "newPriceSource": str(j.get("newPriceSource") or "")[:200] or None, "searched": j.get("searched"),
            "searchTried": bool(j.get("searchTried")), "searchWanted": bool(j.get("searchWanted")),
            "newPriceSure": j.get("newPriceSure"), "v": VERSION, "year": j.get("year"),
            "condition": j.get("condition"), "low": j["low"], "high": j["high"],
            "confidence": j.get("confidence"), "reason": str(j.get("reason") or "")[:300], "photo": j.get("photo")}


def refresh(entry: dict, lot: dict, settings: dict) -> dict:
    """Today's bid, careful max bid and the lot's details for the dashboard (Troostwijk lots aren't in the public
    data, so their title and link are kept here, in the private repository)."""
    if entry.get("confidence") != "laag" and not has_type_number(f"{lot.get('title')} {lot.get('description') or ''}"):
        entry["confidence"] = "laag"  # also for estimates saved before this rule
    mx = careful_max_bid(lot, settings, float(entry["low"]))
    nb = advice.next_bid(lot)
    units = max(1, int(lot.get("units") or 1))
    entry.update({
        "title": lot.get("title"), "url": lot.get("url"), "site": lot.get("site"), "siteName": lot.get("siteName"),
        "item": lot.get("item"), "auction": lot.get("auction"), "image": lot.get("image"),
        "pickup": lot.get("pickup") or lot.get("location"), "closes": lot.get("closes") or (
            lot["closesDay"] + "T22:59:00+00:00" if lot.get("closesDay") else None),
        "units": units, "maxBid": mx, "nextBid": nb, "room": None if nb is None else nb <= mx,
        "mpSearch": lot.get("mpSearch"),
    })
    return entry


VERSION = 2  # 2 (15 Dec 2026): own knowledge first, web search only when Claude isn't sure of the new price


def needs_search(j: dict) -> bool:
    """Look the new price up on the web (Diede, 15 Dec 2026: "eerst eigen kennis, alleen opzoeken als hij het model
    niet kent of twijfelt"): Claude isn't sure of it, doesn't know it, or the model is from 2025 on (after what
    Claude learned). Not for lots that don't say which model they are: a search can't find their price either."""
    if j.get("confidence") == "laag" and not j.get("newPrice"):
        return False
    return not j.get("newPriceSure") or not j.get("newPrice") or (j.get("year") or 0) >= 2025


def run(lots: list[dict], adv: dict, old: dict, settings: dict, now: datetime, client, http=None,
        max_ask: int = MAX_ASK, workers: int = 4, texts: dict | None = None,
        max_search: int = 0) -> tuple[dict, dict]:
    """(estimates per lot key, counts). Lots asked about before on the same title keep their estimate.
    First Claude answers from its own knowledge; lots where it isn't sure of the new price get a second question
    with one web search, at most max_search a run (closing soonest first; the rest the next run).
    texts: lot descriptions saved by the scan (data/lot-texts.json in the private repository)."""
    if texts:
        lots = [{**lot, "description": texts[lot["key"]]} if texts.get(lot.get("key")) and not lot.get("description")
                else lot for lot in lots]
    todo, out, same, wait = [], {}, {}, []
    by_hash = {p["hash"]: p for p in old.values() if isinstance(p, dict) and p.get("hash")}
    found = sorted(candidates(lots, adv, now), key=lambda lot: advice._closes(lot))  # closing soonest first
    for lot in found:
        h = text_hash(lot)
        prev = old.get(lot["key"])
        if not (prev and prev.get("hash") == h) and h in by_hash:  # the same lot title as one asked before
            prev = by_hash[h]
        if h in same:  # ten identical lots in this run: one question
            same[h].append(lot)
        elif prev and prev.get("hash") == h and prev.get("v") == VERSION:
            out[lot["key"]] = refresh(dict(prev), lot, settings)
            if prev.get("searchWanted") and not prev.get("searchTried"):  # no search left last time
                same[h] = [lot]
                wait.append(lot)
        elif len(todo) < max_ask:
            same[h] = [lot]
            todo.append(lot)
    asked = searched = 0
    lock = threading.Lock()  # the photos one at a time (the bot's polite pace per site), Claude in parallel
    images: dict[str, dict | None] = {}

    def one(args):
        lot, search = args
        with lock:
            if lot["key"] not in images:
                images[lot["key"]] = fetch_image(http, lot.get("image"))
        return ask(client, lot, images[lot["key"]], search)

    def save(lot, j):
        entry = entry_for(lot, j, now)
        for twin in same[text_hash(lot)]:
            out[twin["key"]] = refresh(dict(entry), twin, settings)

    if client and todo:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            answers = list(pool.map(one, [(lot, False) for lot in todo]))
        for lot, j in zip(todo, answers):
            if j:
                asked += 1
                j["searchWanted"] = needs_search(j)
                save(lot, j)
                if j["searchWanted"]:
                    wait.append(lot)
    if client and wait and max_search > 0:
        wait.sort(key=lambda lot: advice._closes(lot))
        go = wait[:max_search]
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            answers = list(pool.map(one, [(lot, True) for lot in go]))
        for lot, j in zip(go, answers):
            if j and j.get("searched"):
                j["searchWanted"] = True
                save(lot, j)
                searched += 1
            for twin in same[text_hash(lot)]:  # tried: not again tomorrow, even when the search found nothing
                if twin["key"] in out:
                    out[twin["key"]]["searchTried"] = True
    # lots that got a price since, or closed: keep closed ones a little while (the extension window)
    for key, prev in old.items():
        if key in out or not isinstance(prev, dict):
            continue
        closes = prev.get("closes")
        if closes and now - timedelta(hours=KEEP_HOURS) < datetime.fromisoformat(closes) < now:
            out[key] = prev
    counts = {"candidates": len(found), "asked": asked, "searched": searched,
              "wanted": sum(1 for e in out.values() if e.get("searchWanted")),
              "failed": len(todo) - asked if client else 0,
              "shown": sum(1 for e in out.values() if e.get("room") and e.get("confidence") in ("hoog", "middel"))}
    return out, counts


def main_step(root, private, now: datetime, client, http=None, config: dict | None = None) -> dict | None:
    """The daily step (called by advice_ai.main after Claude's buy advice): returns the file to save, or None."""
    cfg = (config or {}).get("rough_price") or {}
    if cfg.get("enabled", True) is False:
        return None
    data, lots = advice.all_lots(root, private)
    adv = (advice._load(private / advice.ADVICE_PATH) or {}).get("lots") or {}
    old = (advice._load(private / PATH) or {}).get("lots") or {}
    texts = (advice._load(private / "data" / "lot-texts.json") or {}).get("lots") or {}
    if http is None and cfg.get("photo", True) is not False:
        from .http import Http
        http = Http(delay=0.5, timeout=20, retries=0)
    est, counts = run(lots, adv, old, data.get("settings") or {}, now, client,
                      http if cfg.get("photo", True) is not False else None,
                      max_ask=int(cfg.get("max_lots_per_run", MAX_ASK)), texts=texts,
                      max_search=int(cfg.get("web_searches_per_run", 0)))
    log.info("rough price: %d lots without a price, %d asked now (%d failed), %d searched on the web (%d unsure of "
             "the new price in all), %d fairly sure with room to bid", counts["candidates"], counts["asked"],
             counts["failed"], counts["searched"], counts["wanted"], counts["shown"])
    return {"generated": now.isoformat(), "confidence": cfg.get("confidence") or ["middel", "hoog"], "lots": est}
