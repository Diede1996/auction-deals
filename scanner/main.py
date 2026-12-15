"""Command line entry point.

python -m scanner scan       the daily scan: auction sites -> Marktplaats prices -> dashboard + Telegram digest
python -m scanner commands   read Telegram commands and reply (never contacts the auction sites)
python -m scanner deals      Marktplaats bargains: new listings by private sellers below their usual price -> Telegram
python -m scanner webshop    trial: webshop deals (Pepper RSS) compared with Marktplaats -> private repo + Sunday mail
python -m scanner dashboard  rebuild the dashboard page from the last scan's results (data/lots.json), so new page code
                             goes live without a scan; no auction sites, no Telegram
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

from . import dashboard
from .age import age_filter, age_skip, too_old
from .bot import run_commands
from .clothing import CLOTHES_ITEMS, wanted as clothing_wanted
from .evaluate import Settings
from .matching import matches
from .models import WatchItem
from .scan import REPAIR_LABEL, run_scan, settings_data
from .storage import load_json, load_yaml
from .util import utc_now


def run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dutch bankruptcy auction deal finder")
    ap.add_argument("mode", nargs="?", default="scan", choices=["scan", "commands", "dashboard", "deals", "reminders", "morning", "webshop"])
    ap.add_argument("--root", default=".", help="folder with config.yml and watchlist.yml")
    ap.add_argument("--dry-run", action="store_true", help="print Telegram messages instead of sending them")
    ap.add_argument("--sites", help="comma-separated subset of sites to scan")
    ap.add_argument("--minutes", type=float, default=345, help="reminders: how long to stay awake")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    root = Path(args.root)
    now = utc_now()
    if args.mode == "deals":
        from .deals import run_deals
        return run_deals(root, now, dry_run=args.dry_run)
    if args.mode == "webshop":
        from .webshop_deals import main as webshop_main
        return webshop_main(root, now, dry_run=args.dry_run)
    if args.mode == "reminders":
        from .reminders import main as reminders_main
        return reminders_main(root, args.minutes, args.dry_run)
    if args.mode == "morning":
        from .reminders import morning_now
        return morning_now(root, args.dry_run)
    if args.mode == "commands":
        return run_commands(root, now, dry_run=args.dry_run)
    if args.mode == "dashboard":
        data = load_json(root / "data" / "lots.json")
        if not data:
            logging.error("no data/lots.json yet: run a scan first")
            return 1
        # margins changed in watchlist.yml since the scan count right away: the page works out the max bids
        watchlist = load_yaml(root / "watchlist.yml")
        if watchlist.get("settings"):
            data.setdefault("settings", {}).update(settings_data(Settings.from_dict(watchlist["settings"])))
        # and so do keywords you removed: lots that no longer match their item go (favorites and followed lots stay)
        items = {i.name: i for i in (WatchItem.from_dict(d) for d in watchlist.get("items") or [])}
        favs = {f.get("key") for f in (data.get("favorites") or {}).get("items") or []}
        if items and data.get("lots"):
            # a renamed or split item ("Dyson / robot vacuum" -> "Dyson" + "Robot vacuum", 2026-12-15): its lots go
            # to the first item they match now, and always_show follows the item, so the page changes right away
            order = list(items.values())
            for lot in data["lots"]:
                if lot.get("item") == REPAIR_LABEL:
                    continue
                if lot.get("item") not in items:
                    new = next((i for i in order if matches(i, lot.get("title") or "")), None)
                    if new:
                        lot["item"] = new.name
                if lot.get("item") in items:
                    lot["alwaysShow"] = items[lot["item"]].always_show or None
            data["lots"] = [lot for lot in data["lots"] if lot.get("followed") or lot.get("key") in favs
                            or lot.get("item") == REPAIR_LABEL
                            or (lot.get("item") in items and matches(items[lot["item"]], lot.get("title") or ""))]
            # an item taken off the watchlist (Wine, 2026-12-05) goes with its lots; single clothing pieces outside
            # a bankruptcy/overstock auction too (scan.py 1b2)
            data["lots"] = [lot for lot in data["lots"] if lot.get("followed") or lot.get("key") in favs
                            or lot.get("item") not in CLOTHES_ITEMS
                            or clothing_wanted(lot.get("title") or "", lot.get("auction") or "")]
        # and a stricter age filter (by title; the next scan also reads descriptions)
        config = load_yaml(root / "config.yml")
        min_year, skip = age_filter(config), age_skip(config)
        if min_year and items and data.get("lots"):
            data["lots"] = [lot for lot in data["lots"] if lot.get("followed") or lot.get("key") in favs
                            or lot.get("item") not in items
                            or not too_old(items[lot["item"]], SimpleNamespace(title=lot.get("title") or "",
                                                                               description=""), min_year, skip)]
        # items that no longer get a Marktplaats price (price_check: false) lose the old one right away
        if items and data.get("lots"):
            for lot in data["lots"]:
                item = items.get(lot.get("item"))
                if item and not item.price_check and lot.get("marketSource") == "marktplaats":
                    lot.update(market=None, marketSource=None, mp=None, maxBid=None, isDeal=False)
        dashboard.write(root / "site", data)
        return 0
    only = [s.strip() for s in args.sites.split(",")] if args.sites else None
    return run_scan(root, now, dry_run=args.dry_run, only=only)


if __name__ == "__main__":
    sys.exit(run())
