"""Lots that are NOT on the watchlist, screened by Claude (Haiku) for the rare one worth a look (Diede, 3 Dec 2026:
"In de 19000 -> 1119, als daar iets tussen zit wat echt heel interessant is, zou ik het wel willen weten").

A test on 3 Dec 2026 (21,860 lots, 20,759 outside the watchlist): Haiku read all titles for $0.23 and, after the
filters below, picked ~50 open lots (QWIC e-bikes, Bambu 3D printers, Leica building lasers, Gubi/Muuto lamps,
Herman Miller chairs, a TIG welder, ...), about 4-5 new ones a day.

How it works, each scan:
- every lot outside the watchlist is asked about once: a hash of its key is remembered until it closes
  (state.json "outside_seen", no titles or lot numbers in the public state);
- Haiku sees only the title, the auction name and the current bid, in batches, and names the few that stand out,
  with a rough resale value of the whole lot, a short reason and how sure it is;
- the bot keeps picks that are sure enough (middel/hoog), worth at least min_resale, not jewellery/watches/bags,
  with the current bid at most max_bid and the pickup within max_minutes driving (when HOME_ADDRESS is set);
- the picks are kept encrypted (state "outside_picks") and saved to the private repository
  (data/outside-lots.json): the dashboard shows them in a collapsed section under the Lots list, the Sunday mail
  the top 5. Claude's resale value is a guess from the title, not a Marktplaats price: check before you bid.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from . import claude_check
from .condition import defect
from .marktplaats import search_url
from .sites import SITE_NAMES

log = logging.getLogger(__name__)

MODEL = claude_check.MODEL
ITEM = "Outside watchlist"

SYSTEM = """You screen auction lots for a Dutch part-time reseller (Diede). He buys lots at Dutch/Belgian online
auctions (bankruptcies, closures, regular auctions) and resells them second hand on Marktplaats, 2dehands, Vinted and
eBay.de. A bot already covers his watchlist (power tools, laptops, phones, monitors, Apple, cameras, audio, Dyson,
garden tools, clothing, wine, spirits); these lots are the ones it does NOT cover. Your job: find the rare lot that is
really worth a look anyway.

Flag a lot only when, from its title, it is likely to resell for clearly more than it will probably sell for at the
auction (final bids are often 3-10x the current bid shown; never trust a low early bid), with at least ~EUR 150
profit potential for the whole lot, and it is practical for one person:
- he picks up with a small car (VW Polo) and has little storage (a shed and a spare room): large furniture, pallets
  of bulky goods, machines needing a truck or forklift only when the value is very high;
- typical good finds: new-in-box branded goods in quantity, premium kitchen appliances (KitchenAid, Smeg, Thermomix,
  Moccamaster, espresso machines like Sage/La Marzocco/Rocket), quality bikes and e-bikes from 2020 on, musical
  instruments of known brands, collectibles (LEGO sets, Pokemon), designer lamps/chairs (Vitra, Artemide, Louis
  Poulsen, Gubi, Muuto, Herman Miller), 3D printers, professional equipment that private buyers want (measuring
  lasers, welders), anything clearly underpriced and easy to sell.
- NOT: jewellery, diamonds, gold, watches, designer bags (he can't check they're real), TVs, electronics from before
  2020, defect items, cars/trucks/boats/real estate, food, chemicals, generic office furniture, shop fittings,
  industrial machinery, scrap, mixed boxes without known brands, plants, things only a business can use.
Be strict: most batches have nothing. When unsure, leave it out.

For each flagged lot give: i (its number), what (short Dutch description of what it is), resale (your rough total
resale value of the whole lot in EUR, second hand in NL), why (one short Dutch sentence), confidence (hoog/middel/laag).
Return an empty list when nothing stands out."""

SCHEMA = {
    "type": "object",
    "properties": {
        "flagged": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "what": {"type": "string"},
                    "resale": {"type": "integer"},
                    "why": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["hoog", "middel", "laag"]},
                },
                "required": ["i", "what", "resale", "why", "confidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["flagged"],
    "additionalProperties": False,
}

# never shown, whatever Claude says: you can't check these are real, and they tie up a lot of money (Diede, 3 Dec 2026)
EXCLUDE = re.compile(
    r"\b(horloges?|watch(es)?|rolex|omega|tudor|tag heuer|breitling|cartier|iwc|patek|audemars|rado|seiko|"
    r"sieraden|sieraad|juwelen|juweel|diamant\w*|karaat|crt|ring(en)?|ketting\w*|armband\w*|"
    r"oorbel\w*|hanger|collier|broche|(hand|schouder)?tas(sen)?|handbag|chanel|louis vuitton|herm[eè]s|dior|"
    r"prada|gucci)\b", re.I)


def lot_hash(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _line(i: int, lot) -> str:
    bid = lot.current_bid if lot.current_bid is not None else lot.next_bid
    bid_s = f"EUR {bid:.0f}" if bid is not None else "no bid"
    auction = " ".join((lot.auction_title or "").split())[:70]
    return f"{i}. {' '.join(lot.title.split())[:160]} | auction: {auction} | {bid_s}"


def ask(client, lots: list) -> list[dict] | None:
    """Claude's picks for one batch ({"i": index in the batch, ...}); None when the API couldn't answer."""
    try:
        r = client.messages.create(
            model=MODEL, max_tokens=4000, system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": "\n".join(_line(i, lot) for i, lot in enumerate(lots))}])
    except Exception as e:  # anthropic.APIError and network trouble: these lots are asked about next scan
        log.warning("outside screen: batch failed: %s", type(e).__name__)
        return None
    if r.stop_reason != "end_turn":
        log.warning("outside screen: batch stopped: %s", r.stop_reason)
        return None
    text = next((b.text for b in r.content if b.type == "text"), "")
    try:
        found = json.loads(text).get("flagged") or []
    except (json.JSONDecodeError, AttributeError):
        return None
    return [f for f in found if isinstance(f, dict) and isinstance(f.get("i"), int) and 0 <= f["i"] < len(lots)]


def _bid(lot) -> float | None:
    return lot.current_bid if lot.current_bid is not None else lot.next_bid


def record(lot, f: dict, now: datetime) -> dict:
    """A pick as the dashboard and the Sunday mail use it (shaped like a dashboard lot)."""
    return {"key": lot.key, "title": lot.title, "url": lot.url, "site": lot.site,
            "siteName": SITE_NAMES.get(lot.site, lot.site), "auction": lot.auction_title, "item": ITEM,
            "closes": lot.closes_at.isoformat() if lot.closes_at else None, "bid": _bid(lot),
            "pickup": lot.pickup or lot.location or None, "pickupWhen": lot.pickup_when, "image": lot.image,
            "what": str(f.get("what") or "")[:120], "resale": int(f.get("resale") or 0),
            "why": str(f.get("why") or "")[:240], "confidence": f.get("confidence"),
            "search": search_url(str(f.get("what") or lot.title)[:80]), "found": now.isoformat()}


def screen(lots: list, state: dict, now: datetime, client, batch: int = 120, workers: int = 4,
           max_lots: int = 30000) -> tuple[list[dict], dict]:
    """Ask Claude about the lots not asked about before. Returns (new picks, counts)."""
    seen = state.setdefault("outside_seen", {})
    today = now.date().isoformat()
    for k in [k for k, day in seen.items() if day < today]:  # closed: forget
        del seen[k]
    todo, have = [], set()
    for lot in lots:
        h = lot_hash(lot.key)
        if h in seen or h in have or defect(lot.title):
            continue
        have.add(h)
        todo.append(lot)
    todo = todo[:max_lots]
    stats = {"lots": len(lots), "asked": 0, "flagged": 0, "failed": 0}
    if not client or not todo:
        return [], stats
    batches = [todo[s:s + batch] for s in range(0, len(todo), batch)]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        answers = list(pool.map(lambda b: ask(client, b), batches))
    picks = []
    for part, found in zip(batches, answers):
        if found is None:
            stats["failed"] += len(part)
            continue  # asked again next scan
        stats["asked"] += len(part)
        for lot in part:
            closes = lot.closes_at.date() if lot.closes_at else (now + timedelta(days=30)).date()
            seen[lot_hash(lot.key)] = closes.isoformat()
        for f in found:
            picks.append(record(part[f["i"]], f, now))
    stats["flagged"] = len(picks)
    return picks, stats


def worth_keeping(pick: dict, cfg: dict) -> bool:
    """Sure enough, worth enough, not jewellery/watches/bags (doesn't change while the lot runs)."""
    if pick.get("confidence") not in (cfg.get("confidence") or ["middel", "hoog"]):
        return False
    if (pick.get("resale") or 0) < float(cfg.get("min_resale", 300)):
        return False
    return not EXCLUDE.search(f"{pick.get('title', '')} {pick.get('what', '')}")


def keep(pick: dict, cfg: dict) -> bool:
    """worth_keeping, the current bid not too high yet, and not too far to drive."""
    if not worth_keeping(pick, cfg):
        return False
    if pick.get("bid") is not None and pick["bid"] > float(cfg.get("max_bid", 1000)):
        return False
    minutes = (pick.get("trip") or {}).get("minutes")
    return not (minutes is not None and minutes > float(cfg.get("max_minutes", 120)))


def add_trips(picks: list[dict], http, home: str, home2: str, geo: dict, now: datetime) -> None:
    """Driving time to each new pick's pickup place (on a copy of the saved map lookups: these places stay private)."""
    from .geo import DrivingCosts, TripPlanner
    todo = {p["pickup"]: None for p in picks if p.get("pickup") and "trip" not in p}
    if not todo or not (home or home2):
        return
    planner = TripPlanner(http, dict(geo or {}), now, DrivingCosts(), home, second_address=home2)
    trips = planner.plan(todo)
    for p in picks:
        if "trip" in p or not p.get("pickup"):
            continue
        t = trips.get(p["pickup"])
        p["trip"] = {"km": round(t.km), "minutes": round(t.minutes)} if t else None  # None: not found, not asked again


def run(lots: list, state: dict, now: datetime, client, cfg: dict, geo_http=None, home: str = "", home2: str = "",
        items: list | None = None) -> list[dict]:
    """One scan: screen the new lots, update the kept picks (current bid, closed ones out) and return the ones to
    show, best first."""
    kept = {p["key"]: p for p in state.get("outside_picks") or [] if isinstance(p, dict) and p.get("key")}
    if items:  # a lot the watchlist has picked up since (a new category) is shown there instead
        from .matching import matches
        kept = {k: p for k, p in kept.items() if not any(matches(it, p.get("title") or "") for it in items)}
    new, stats = screen(lots, state, now, client, int(cfg.get("batch_size", 120)), int(cfg.get("workers", 4)),
                        int(cfg.get("max_lots_per_run", 30000)))
    for p in new:
        if worth_keeping(p, cfg):
            kept.setdefault(p["key"], p)
    by_key = {lot.key: lot for lot in lots}
    for k, p in list(kept.items()):
        lot = by_key.get(k)
        if lot is not None:
            p["bid"] = _bid(lot)
            if lot.closes_at:
                p["closes"] = lot.closes_at.isoformat()
        closes = p.get("closes")
        if closes and datetime.fromisoformat(closes) + timedelta(hours=2) < now:
            del kept[k]
    if geo_http is not None:
        add_trips(list(kept.values()), geo_http, home, home2, state.get("geo") or {}, now)
    state["outside_picks"] = list(kept.values())
    shown = sorted((p for p in kept.values() if keep(p, cfg)), key=lambda p: -(p.get("resale") or 0))
    log.info("outside the watchlist: %d lots, %d asked now (%d to retry), %d flagged, %d kept, %d shown",
             stats["lots"], stats["asked"], stats["failed"], stats["flagged"], len(kept), len(shown))
    return shown
