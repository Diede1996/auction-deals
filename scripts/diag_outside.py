"""One-off check (Diede, 3 Dec 2026): how often is there something really interesting among the lots that are NOT
on the watchlist, and what would a cheap Haiku screen of those titles find and cost?

Reads all sites like the daily scan (Troostwijk: every lot of the auctions it reads, not only watchlist lots), then
asks Haiku about the titles of the lots outside the watchlist. Writes everything to the PRIVATE repository folder
given as argument (Troostwijk lots may not be made public); the public log shows only counts.

Usage: python scripts/diag_outside.py ../auction-private
"""
from __future__ import annotations

import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner import claude_check, private_repo  # noqa: E402
from scanner.http import Http  # noqa: E402
from scanner.matching import match_lots  # noqa: E402
from scanner.models import WatchItem  # noqa: E402
from scanner.scan import scan_sites  # noqa: E402
from scanner.sites import troostwijk  # noqa: E402
from scanner.storage import load_json, load_yaml  # noqa: E402

log = logging.getLogger("diag")
MODEL = claude_check.MODEL
BATCH = 120

SYSTEM = """You screen auction lots for a Dutch part-time reseller (Diede). He buys lots at Dutch/Belgian online
auctions (bankruptcies, closures, regular auctions) and resells them second hand on Marktplaats, 2dehands, Vinted and
eBay.de. A bot already covers his watchlist (power tools, laptops, phones, monitors, Apple, cameras, audio, Dyson,
garden tools, HUGO/Suitsupply suits, Arc'teryx/Barbour jackets, wine, spirits); these lots are the ones it does NOT
cover. Your job: find the rare lot that is really worth a look anyway.

Flag a lot only when, from its title, it is likely to resell for clearly more than it will probably sell for at the
auction (final bids are often 3-10x the current bid shown; never trust a low early bid), with at least ~EUR 150
profit potential for the whole lot, and it is practical for one person:
- he picks up with a small car (VW Polo) and has little storage (a shed and a spare room): large furniture, pallets
  of bulky goods, machines needing a truck or forklift only when the value is very high;
- typical good finds: stock of a clothing/shoe shop with known brands (designer, premium: e.g. Hugo Boss, Ralph
  Lauren, Tommy Hilfiger, Scotch & Soda, Moncler, Stone Island, CP Company, Canada Goose, Filling Pieces), new-in-box
  branded goods in quantity, premium kitchen appliances (KitchenAid, Smeg, Thermomix, Moccamaster, espresso machines
  like Sage/La Marzocco/Rocket), luxury watches, jewellery with a brand, quality bikes/e-bikes, musical instruments
  of known brands, collectibles (LEGO sets, Pokemon), designer lamps/chairs (Vitra, Artemide, Louis Poulsen),
  professional equipment that private buyers want, anything clearly underpriced and easy to sell.
- NOT: TVs, electronics from before 2020, defect items, cars/trucks/boats/real estate, food, chemicals, generic
  office furniture, shop fittings, industrial machinery, scrap, mixed boxes without known brands, plants, things
  only a business can use, things that are on his watchlist anyway.
Be strict: most scans should give only a handful of lots. When unsure, leave it out.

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


def line(i: int, lot) -> str:
    bid = lot.current_bid if lot.current_bid is not None else lot.next_bid
    bid_s = f"EUR {bid:.0f}" if bid is not None else "no bid"
    return f"{i}. {' '.join(lot.title.split())[:160]} | auction: {' '.join((lot.auction_title or '').split())[:70]} | {bid_s}"


def ask(client, lots: list, offset: int) -> tuple[list, dict]:
    text = "\n".join(line(offset + i, lot) for i, lot in enumerate(lots))
    for attempt in range(3):
        try:
            r = client.messages.create(
                model=MODEL, max_tokens=4000, system=SYSTEM,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": text}])
            usage = {"in": r.usage.input_tokens, "out": r.usage.output_tokens}
            if r.stop_reason != "end_turn":
                return [], usage
            body = next((b.text for b in r.content if b.type == "text"), "")
            return json.loads(body).get("flagged") or [], usage
        except Exception as e:  # network trouble, rate limit after retries
            log.warning("haiku batch at %d failed: %s", offset, type(e).__name__)
            time.sleep(5 * (attempt + 1))
    return [], {"in": 0, "out": 0}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    out_dir = Path(sys.argv[1]) / "diag"
    out_dir.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[1]
    config = load_yaml(root / "config.yml")
    watchlist = load_yaml(root / "watchlist.yml")
    state = load_json(root / "data" / "state.json")
    private_repo.load_secret_state(state, root / "data" / "troostwijk.enc")
    items = [i for i in (WatchItem.from_dict(d) for d in watchlist.get("items") or []) if i.keywords]
    now = datetime.now(timezone.utc)

    # Troostwijk: keep every lot of the auctions it reads (normally only watchlist lots), so read them again
    troostwijk.wanted = lambda title, phrases: True
    (state.get("site_cache") or {}).get("troostwijk", {}).pop("auctions", None)
    delay = float((config.get("http") or {}).get("delay_seconds", 1.0))
    lots, report, _ = scan_sites(config, items, state, lambda: Http(delay=delay), now)
    horizon = now + timedelta(days=float((config.get("digest") or config.get("alerts") or {}).get(
        "ignore_closing_after_days", 30)))
    lots = [lot for lot in lots if lot.closes_at is None or now < lot.closes_at <= horizon]
    matched = {lot.key: item.name for item, lot in match_lots(items, lots)}
    outside = [lot for lot in lots if lot.key not in matched]
    log.info("%d lots read, %d on the watchlist, %d outside it", len(lots), len(matched), len(outside))
    for site, r in sorted(report.items()):
        log.info("  %s: %s lots", site, r.get("lots", r.get("error", "?")))

    flagged, usage = [], {"in": 0, "out": 0}
    client = claude_check.client_from_env()
    if client:
        batches = [(start, outside[start:start + BATCH]) for start in range(0, len(outside), BATCH)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda b: ask(client, b[1], b[0]), batches))
        for found, u in results:
            usage["in"] += u["in"]
            usage["out"] += u["out"]
            for f in found:
                if isinstance(f.get("i"), int) and 0 <= f["i"] < len(outside):
                    lot = outside[f["i"]]
                    flagged.append({**f, "key": lot.key, "title": lot.title, "auction": lot.auction_title,
                                    "site": lot.site, "bid": lot.current_bid, "nextBid": lot.next_bid,
                                    "closes": lot.closes_at.isoformat() if lot.closes_at else None,
                                    "location": lot.location, "url": lot.url})
    cost = usage["in"] / 1e6 * 0.10 + usage["out"] / 1e6 * 0.50
    log.info("haiku: %d batches, %d input + %d output tokens (~$%.3f), %d lots flagged",
             (len(outside) + BATCH - 1) // BATCH, usage["in"], usage["out"], cost, len(flagged))
    by_conf = {}
    for f in flagged:
        by_conf[f["confidence"]] = by_conf.get(f["confidence"], 0) + 1
    log.info("flagged by confidence: %s", by_conf)

    stamp = now.strftime("%Y-%m-%d")
    (out_dir / f"outside-flagged-{stamp}.json").write_text(json.dumps(
        {"at": now.isoformat(), "lots": len(lots), "watchlist": len(matched), "outside": len(outside),
         "usage": usage, "costUsd": round(cost, 4), "report": report, "flagged": flagged},
        ensure_ascii=False, indent=1) + "\n")
    (out_dir / f"all-lots-{stamp}.json").write_text(json.dumps(
        [{"k": lot.key, "s": lot.site, "t": lot.title, "a": lot.auction_title, "b": lot.current_bid,
          "n": lot.next_bid, "c": lot.closes_at.isoformat() if lot.closes_at else None, "l": lot.location,
          "w": matched.get(lot.key), "r": lot.regular} for lot in lots], ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
