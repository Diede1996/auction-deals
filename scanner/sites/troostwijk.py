"""Troostwijk Auctions (troostwijkauctions.com).

What we may read (checked with Diede on 5 Nov 2026): Troostwijk's robots.txt allows everything except the search
page and the filter parameters (/search, categoryLevel=, totalSize=, countries=, brands=, auctions=, amounts=),
and their terms don't forbid reading the site; they forbid making it publicly accessible (deeplinks included),
so the scan keeps these lots off the public dashboard (see private_repo.py).

So this reader:
1. Reads the list of running auctions (/nl/auctions?page=N, no filters) and keeps the auctions in your countries
   (from their pickup places): all of them with `all_auctions: true`, else those that pass the same auction
   filter as the other sites.
2. Of the auctions that close within `window_days` (7: this week's), reads their own pages (/nl/a/<slug>?page=N,
   48 lots a page) once, and keeps the lots whose title contains a watchlist phrase; on their closing day the
   auctions with watchlist lots are read again for the current bids. At most `max_pages` pages a run (see
   fetch_lots for the order).
It identifies itself honestly as a bot, waits a few seconds between pages and stops at the first refusal.
Never the search page.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

import requests

from ..http import BlockedError, looks_blocked
from ..models import Auction, Lot
from ..util import from_epoch, normalize, phrase_in
from .base import SiteContext, next_data

log = logging.getLogger(__name__)

SITE = "troostwijk"
BASE = "https://www.troostwijkauctions.com"
USER_AGENT = "auction-deals personal bot (+https://github.com/diede1996/auction-deals)"


class Reader:
    """A plain, honest HTTP client for Troostwijk: our own bot name, a pause between pages, no retries after a
    refusal."""

    def __init__(self, ctx: SiteContext, delay: float, session=None):
        self.ctx, self.delay, self.last = ctx, delay, 0.0
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "nl-NL,nl;q=0.9"})
        self.pages = 0

    def props(self, path: str) -> dict:
        wait = self.last + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        r = self.session.get(BASE + path, timeout=45)
        self.last = time.monotonic()
        self.pages += 1
        if hasattr(self.ctx.http, "request_count"):
            self.ctx.http.request_count += 1
        if r.status_code in (403, 429) or looks_blocked(r.text):
            raise BlockedError(f"troostwijk refused the bot ({r.status_code})")
        r.raise_for_status()
        return next_data(r.text)["props"]["pageProps"]


def _auction_like(d) -> bool:
    return isinstance(d, dict) and bool(d.get("urlSlug")) and ("collectionDays" in d or "minEndDate" in d
                                                                or "endDate" in d)


def find_auction_list(props: dict) -> tuple[list[dict], int | None]:
    """The auctions on a /nl/auctions page and the total count. Old layout: listData + totalSize; since Nov 2026
    the page moved its data (like auction pages did to auctionListing.initialPage), so look for the largest list
    of auction-like objects anywhere in the page data, with a totalCount/totalSize next to it."""
    items = props.get("listData")
    if items:
        return items, props.get("totalSize")
    best: tuple[list[dict], int | None] = ([], None)

    def walk(node, depth=0):
        nonlocal best
        if depth > 8:
            return
        if isinstance(node, dict):
            for v in node.values():
                if isinstance(v, list) and v and sum(_auction_like(x) for x in v) >= max(1, len(v) // 2):
                    if len(v) > len(best[0]):
                        total = node.get("totalCount") or node.get("totalSize") or node.get("total")
                        best = ([x for x in v if _auction_like(x)], total if isinstance(total, int) else None)
                else:
                    walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node[:60]:
                walk(v, depth + 1)

    walk(props)
    return best


def shape(node, depth=0) -> str:
    """Only the structure (keys, list lengths) of page data, never its content: for the public log."""
    if depth > 3:
        return "…"
    if isinstance(node, dict):
        return "{" + ", ".join(f"{k}: {shape(v, depth + 1)}" for k, v in list(node.items())[:25]) + "}"
    if isinstance(node, list):
        return f"[{len(node)}× {shape(node[0], depth + 1) if node else ''}]"
    return type(node).__name__


def list_auctions(reader: Reader, max_pages: int) -> list[dict]:
    out: list[dict] = []
    for page in range(1, max_pages + 1):
        props = reader.props("/nl/auctions" + (f"?page={page}" if page > 1 else ""))
        items, total = find_auction_list(props)
        if page == 1 and not items:
            log.warning("troostwijk: no auctions found on the auction list page; page structure: %s", shape(props))
        out.extend(items)
        size = props.get("pageSize") or len(items) or 48
        if not items or page * size >= (total or 0):
            break
    return out


def countries_of(a: dict) -> set[str]:
    return {(d.get("countryCode") or "").lower() for d in a.get("collectionDays") or [] if isinstance(d, dict)}


def town_of(a: dict, countries: set[str]) -> str:
    for d in a.get("collectionDays") or []:
        if isinstance(d, dict) and (d.get("countryCode") or "").lower() in countries and d.get("city"):
            return d["city"].title()
    return ""


def parse_auction(a: dict) -> Auction:
    return Auction(
        site=SITE,
        auction_id=a.get("displayId") or a.get("id"),
        title=a.get("name") or "",
        url=f"{BASE}/nl/a/{a.get('urlSlug', '')}",
        description=a.get("description") or "",
        closes_at=from_epoch(a.get("minEndDate") or a.get("endDate")),
    )


def lot_record(d: dict) -> dict:
    """What we keep of a lot from an auction page."""
    bid = (d.get("currentBidAmount") or {}).get("cents")
    loc = d.get("location") or {}
    return {"id": d.get("displayId") or d.get("id"), "title": (d.get("title") or "").strip(),
            "slug": d.get("urlSlug") or "", "bid": (bid / 100) if isinstance(bid, (int, float)) else None,
            "bids": d.get("bidsCount"), "end": d.get("endDate"), "image": (d.get("image") or {}).get("url"),
            "city": (loc.get("city") or "").title() or None, "country": (loc.get("countryCode") or "").lower(),
            "open": d.get("biddingStatus") in (None, "BIDDING_OPEN")}


def to_lot(rec: dict, auction_title: str, regular: bool = False) -> Lot:
    return Lot(
        site=SITE, lot_id=rec["id"], title=rec["title"], url=f"{BASE}/nl/l/{rec['slug']}",
        current_bid=rec.get("bid"), closes_at=from_epoch(rec.get("end")), auction_title=auction_title,
        image=rec.get("image"), location=rec.get("city"), bids=rec.get("bids"), regular=regular,
    )


def read_auction(reader: Reader, slug: str, pages_left: int) -> tuple[list[dict], bool]:
    """(the lots of one auction, read completely?)"""
    out: list[dict] = []
    page = 1
    while pages_left > 0:
        props = reader.props(f"/nl/a/{slug}" + (f"?page={page}" if page > 1 else ""))
        pages_left -= 1
        lots = props.get("lots") or {}
        results = lots.get("results") if isinstance(lots, dict) else lots
        has_next = isinstance(lots, dict) and lots.get("hasNext")
        if not results:  # page layout since Nov 2026: auctionListing.initialPage {items, totalCount}
            first = ((props.get("auctionListing") or {}).get("initialPage") or {})
            results = first.get("items") or []
            total = first.get("totalCount")
            has_next = bool(results) and isinstance(total, int) and len(out) + len(results) < total
        out.extend(lot_record(d) for d in results or [] if isinstance(d, dict))
        if not results or not has_next:
            return out, True
        page += 1
    return out, False


def wanted(title: str, phrases: list[str]) -> bool:
    text = normalize(title)
    return any(phrase_in(p, text) for p in phrases)


def fetch_lots(ctx: SiteContext, session=None) -> list[Lot]:
    s = ctx.settings
    countries = {c.lower() for c in s.get("countries") or ["nl"]}
    reader = Reader(ctx, float(s.get("delay_seconds", 8)), session)
    max_pages = int(s.get("max_pages", 150))
    phrases = [normalize(t) for t in ctx.search_terms if normalize(t)]
    window = float(s.get("window_days", 7))
    reread = float(s.get("reread_hours", 20))
    refresh_within = float(s.get("refresh_hours_before_close", 24))
    refresh_pages = int(s.get("refresh_max_pages", 40))
    cache = ctx.cache.setdefault("auctions", {})  # displayId -> {read: iso, lots: [records of watchlist lots]}
    now = ctx.now

    auctions = []
    try:
        listed = list_auctions(reader, int(s.get("list_pages", 15)))
    except BlockedError:
        # refused on the auction list: show what earlier scans read (bids from then) instead of no Troostwijk at all
        lots = cached_lots(cache, countries, now)
        if not lots:
            raise
        ctx.cache["refused"] = {"at": now.isoformat(), "after_pages": reader.pages}
        log.warning("troostwijk refused the bot on the auction list: %d watchlist lots from earlier scans", len(lots))
        return lots
    ctx.auctions_seen = len(listed)  # for the scan health: 0 means the auction list couldn't be read
    if listed and not any(countries_of(a) & countries for a in listed):
        log.warning("troostwijk: %d auctions listed but none with a pickup in %s; auction structure: %s",
                    len(listed), "/".join(sorted(countries)), shape(listed[0]))
    for a in listed:
        if a.get("biddingStatus") not in (None, "BIDDING_OPEN") or not (countries_of(a) & countries):
            continue
        auction = parse_auction(a)
        if auction.closes_at and auction.closes_at > now + timedelta(days=window):
            continue  # not this week yet: read once it gets close (Diede: only the auctions of this week)
        special = ctx.is_bankruptcy(auction.title, auction.description)
        if s.get("all_auctions"):  # Diede (5 Nov 2026): every Troostwijk auction, others labelled "regular"
            if not special:
                ctx.regular.add(auction.title)
        elif not ctx.wants(auction, special):
            continue
        auctions.append((a, auction))
    ctx.auctions_read = len(auctions)
    running = {auction.auction_id for _, auction in auctions}
    for gone in [k for k in cache if k not in running]:
        del cache[gone]

    # Which auctions to read this scan (Diede, 11 Dec 2026). The page budget can't cover every auction of the week
    # each day (10 Dec: 164 auctions, 29 read), and reading the soonest-closing ones again every day meant the bot
    # only ever saw the auctions closing today. Now:
    #   1. auctions never read (or only partly) that close within `refresh_hours_before_close`: last chance;
    #   2. on their closing day, auctions with watchlist lots read again for the current bids (at most
    #      `refresh_max_pages` pages, so new auctions keep most of the budget);
    #   3. the other auctions never read, closing soonest first: their lots show days before they close.
    # Auctions read before and not closing yet keep their lots from that read (bids from then).
    later = now + timedelta(days=365)
    order = []
    for a, auction in auctions:
        entry = cache.get(auction.auction_id)
        closes = auction.closes_at or later
        soon = closes <= now + timedelta(hours=refresh_within)
        if not entry or not entry.get("complete"):
            order.append((0 if soon else 2, closes, a, auction))
        elif soon and entry.get("lots") and datetime.fromisoformat(entry["read"]) <= now - timedelta(hours=reread):
            order.append((1, closes, a, auction))
    order.sort(key=lambda t: (t[0], t[1]))

    read = refreshed = skipped = 0
    refresh_used = empty = empty_pages = 0
    refused = False
    for rank, _, a, auction in order:
        pages_left = max_pages - reader.pages
        if rank == 1:
            pages_left = min(pages_left, refresh_pages - refresh_used)
        if pages_left <= 0 or refused:
            skipped += 1
            continue
        before = reader.pages
        try:
            records, complete = read_auction(reader, a.get("urlSlug", ""), pages_left)
        except BlockedError:
            # Troostwijk said no for now: stop reading (never retry or work around it) and keep what this scan
            # read so far and the earlier reads of other auctions
            refused = True
            ctx.cache["refused"] = {"at": now.isoformat(), "after_pages": reader.pages}
            log.warning("troostwijk refused the bot after %d pages: no more pages this scan", reader.pages)
            skipped += 1
            continue
        if rank == 1:
            refresh_used += reader.pages - before
            if not complete:  # ran out of refresh pages halfway: keep the full earlier read
                skipped += 1
                continue
            refreshed += 1
        else:
            read += 1
        town = town_of(a, countries)
        regular = auction.title in ctx.regular
        cache[auction.auction_id] = {
            "read": now.isoformat(), "complete": complete, "title": auction.title, "town": town,
            "regular": regular, "pages": reader.pages - before,
            "lots": [r for r in records if r["open"] and r["title"] and wanted(r["title"], phrases)]}
        if not cache[auction.auction_id]["lots"]:
            empty_pages += reader.pages - before
            empty += 1
        # the other lots of this auction: only for the "outside your watchlist" screen, never cached
        for rec in records:
            if (rec["open"] and rec["title"] and not wanted(rec["title"], phrases)
                    and not (rec.get("country") and rec["country"] not in countries)):
                lot = to_lot(rec, auction.title, regular)
                lot.location = lot.location or town or None
                ctx.outside.append(lot)

    lots: list[Lot] = []
    for a, auction in auctions:
        entry = cache.get(auction.auction_id)
        if not entry:
            continue
        regular = auction.title in ctx.regular
        town = town_of(a, countries)
        for rec in entry["lots"]:
            if rec.get("country") and rec["country"] not in countries:
                continue
            lot = to_lot(rec, auction.title, regular)
            lot.location = lot.location or town or None
            lots.append(lot)
    known = sum(1 for _, auction in auctions if auction.auction_id in cache)
    log.info("troostwijk: %d auctions listed, %d in %s, %d new read now, %d read again for bids (%d pages), "
             "%d known, %d left for the next scan, %d watchlist lots",
             len(listed), len(auctions), "/".join(sorted(countries)), read, refreshed, reader.pages, known,
             len(auctions) - known, len(lots))
    # names stay out of this public log (Troostwijk's terms); per auction: auction_stats(), saved privately
    log.info("troostwijk: %d of the auctions read now had no watchlist lot (%d pages)", empty, empty_pages)
    return lots


def auction_stats(cache: dict) -> list[dict]:
    """Per auction read: name, pages and watchlist lots (Diede asked 15 Dec 2026 whether a filter on the auction
    name would save pages). Goes to the private repository with the lots, never to the public log."""
    return [{"title": e.get("title"), "read": e.get("read"), "pages": e.get("pages"),
             "watchlist": len(e.get("lots") or []), "complete": e.get("complete")}
            for e in (cache.get("auctions") or {}).values() if isinstance(e, dict) and e.get("title")]


def cached_lots(cache: dict, countries: set[str], now: datetime) -> list[Lot]:
    """The watchlist lots of earlier reads that are still open (when Troostwijk refuses the auction list)."""
    out = []
    for entry in cache.values():
        if not isinstance(entry, dict) or "title" not in entry:
            continue  # read before the auction name was remembered
        for rec in entry.get("lots") or []:
            if rec.get("country") and rec["country"] not in countries:
                continue
            closes = from_epoch(rec.get("end"))
            if closes and closes < now:
                continue
            lot = to_lot(rec, entry["title"], bool(entry.get("regular")))
            lot.location = lot.location or entry.get("town") or None
            out.append(lot)
    return out
