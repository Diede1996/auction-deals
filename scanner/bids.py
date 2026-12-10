"""Bids on Marktplaats listings (Diede, 10 Dec 2026): "Kijk vooral ook naar de biedingen die gedaan zijn door mensen.
Dat is de allerbeste indicatie. Al zijn biedingen vaak wel wat lager dan waarvoor die daadwerkelijk verkocht wordt."

The search pages carry no bids; each listing page (/v/<category>/<sub>/m<id>-..., allowed by robots.txt, unlike
/bid/ and /lrp/api/search) has them as "bidsInfo": {"bids": [{"value": cents, "date": ...}]}. For the listings
Claude counted on a lot it would buy, the bot reads those pages (a few dozen a day, politely spaced) and works out
a bid price: the median of each listing's highest recent bid, plus a little because a sale usually ends somewhat
above the bids. The expected sale price then becomes the lower of that and the usual share of the asking prices,
so bids can only make a max bid more careful, never bolder.
"""
from __future__ import annotations

import json
import logging
import re
import statistics
from datetime import datetime, timedelta

log = logging.getLogger(__name__)

RECENT_DAYS = 30  # older bids say little about today's price
UPLIFT = 1.05  # a sale ends a bit above the highest bid (Diede)
PER_LOT = 8  # listing pages per lot, the cheapest Claude counted
PER_RUN = 80  # listing pages per day
REFRESH_DAYS = 2  # bids read this recently are reused

_BIDS_RE = re.compile(r'"bidsInfo":(\{.*?"bids":\[.*?\]\})')
_ALLOWED = re.compile(r"^https://www\.marktplaats\.nl/v/[^?#]+/m\d+[^?#]*$")


def bids_from_page(html: str) -> list[dict] | None:
    """[{"value": euros, "date": "2026-12-08T11:47:29Z"}] from a listing page; None when the page has no bid info."""
    m = _BIDS_RE.search(html or "")
    if not m:
        return None
    try:
        info = json.loads(m.group(1))
    except ValueError:
        return None
    return [{"value": round(b["value"] / 100, 2), "date": b.get("date")} for b in info.get("bids") or []
            if isinstance(b, dict) and b.get("value")]


def top_bid(bids: list[dict] | None, now: datetime) -> float | None:
    """The highest bid of the last RECENT_DAYS days."""
    since = now - timedelta(days=RECENT_DAYS)
    recent = [b["value"] for b in bids or [] if b.get("date") and datetime.fromisoformat(b["date"].replace("Z", "+00:00")) >= since]
    return max(recent) if recent else None


def bid_price(rows: list[dict]) -> float | None:
    """rows: [{"top": euros or None}] per listing. Median of the highest bids, plus UPLIFT; None without bids."""
    tops = [r["top"] for r in rows if r.get("top")]
    return round(statistics.median(tops) * UPLIFT, 2) if tops else None


def read(http, urls: list[str], now: datetime) -> list[dict]:
    """[{"url", "top", "n"}] for the listing pages that could be read (allowed listing pages only)."""
    from .http import BlockedError
    out = []
    for u in urls:
        if not u or not _ALLOWED.match(u):
            continue
        try:
            page = http.get(u).text
        except BlockedError:
            raise
        except Exception as e:  # gone (sold or removed) or a hiccup: skip it
            log.info("bids: %s: %s", u, e)
            continue
        bids = bids_from_page(page)
        if bids is None:
            continue
        out.append({"url": u, "top": top_bid(bids, now), "n": len(bids)})
    return out
