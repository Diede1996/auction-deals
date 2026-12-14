"""Track what cars fetch at Troostwijk (workflow "Car prices", daily for a month; Diede's curiosity, 6 Dec 2026).

Each run:
1. Reads the running auction list (/nl/auctions, never /search) and the NL/BE vehicle auctions it hasn't read yet
   (an auction's lots don't change once it runs), and remembers every car lot whose title names a model from
   car_search (Arteon, A3/A4/A5, Superb, Octavia, Passat, Volvo, electric models...) with its bid and closing time.
2. Reads the lot page of each new car once for its specs (km, year, fuel, NAP, margin, BPM), max NEW_DETAILS a run.
3. Reads the lot page of each car that closed since the last run for its final bid (max CLOSED a run).
Everything goes to the PRIVATE repository (lookups/car-prices.json): Troostwijk's terms forbid making their lots
public, so this public log only shows counts.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import requests

from . import private_repo
from .auction_lots import lot_details
from .car_search import DEFAULT_MODELS, VEHICLE_AUCTION
from .http import BlockedError
from .sites.troostwijk import Reader, countries_of, list_auctions, read_auction, town_of

PATH = "lookups/car-prices.json"
BRANDS = re.compile(r"audi|volkswagen|\bvw\b|skoda|škoda|volvo|bmw|mercedes|tesla|kia|hyundai|polestar|cupra|"
                    r"renault|peugeot|citro[eë]n|opel|ford|toyota|nissan|mg\b|byd|lexus|mazda|seat|jaguar|"
                    r"land rover|mini\b|porsche|fiat|dacia|honda|suzuki|mitsubishi|smart", re.I)
NOT_CARS = re.compile(r"golf ?kar|golfcar|club car|ezgo|e-z-go|heftruck|aanhang|scooter|fiets|step\b|quad|"
                      r"onderdel|velg|band(en)?\b|motor(blok)?\b|kenteken|miniatuur|model ?auto|schaal", re.I)
MODELS = re.compile(DEFAULT_MODELS.replace("|elektrisch|electric|\\bbev\\b|kwh", ""), re.I)
NEW_DETAILS, CLOSED, MAX_PAGES = 70, 120, 160


def is_car(title: str) -> bool:
    return bool(BRANDS.search(title) and MODELS.search(title) and not NOT_CARS.search(title))


def load() -> dict:
    repo, tok = private_repo.repo_name(), private_repo.token()
    r = requests.get(f"{private_repo.API}/repos/{repo}/contents/{PATH}", timeout=30,
                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github.raw"})
    if r.status_code == 404:  # first run: start from the one-off car search of 6 Dec 2026
        state = {"started": datetime.now(timezone.utc).isoformat(), "auctions": {}, "lots": {}}
        seed = requests.get(f"{private_repo.API}/repos/{repo}/contents/lookups/cars-2026-12-06.json", timeout=30,
                            headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github.raw"})
        if seed.ok:
            for rec in seed.json().get("lots") or []:
                if rec.get("id") and is_car(rec.get("title") or ""):
                    rec.pop("error", None)
                    state["lots"][rec["id"]] = rec
        return state
    r.raise_for_status()
    return r.json()


def final_of(props: dict) -> dict:
    """Bid, bid count and status from a lot page; the page's field names when no bid is found (keys only)."""
    lot = props.get("lot") or {}
    bid = (lot.get("currentBidAmount") or lot.get("highestBidAmount") or lot.get("winningBidAmount") or {})
    cents = bid.get("cents") if isinstance(bid, dict) else None
    out = {"final_bid": cents / 100 if isinstance(cents, (int, float)) else None,
           "final_bids": lot.get("bidsCount"), "status": lot.get("biddingStatus") or lot.get("status"),
           "checked": datetime.now(timezone.utc).isoformat()}
    if out["final_bid"] is None:
        out["page_keys"] = sorted(lot)[:60]
    return out


def main() -> int:
    state = load()
    lots, done = state.setdefault("lots", {}), state.setdefault("auctions", {})
    reader = Reader(SimpleNamespace(http=None), 8.0)
    now = time.time()
    new = closed = details = 0
    try:
        auctions = list_auctions(reader, 25)
        vehicle = [a for a in auctions if countries_of(a) & {"nl", "be"} and VEHICLE_AUCTION.search(a.get("name") or "")]
        pages = MAX_PAGES
        for a in vehicle:
            slug = a.get("urlSlug")
            if not slug or slug in done or pages <= 0:
                continue
            recs, complete = read_auction(reader, slug, min(pages, 15))
            pages -= max(1, (len(recs) + 47) // 48)
            if complete:
                done[slug] = datetime.now(timezone.utc).isoformat()
            for rec in recs:
                if rec.get("id") and rec.get("title") and is_car(rec["title"]) and rec["id"] not in lots:
                    rec.update(auction=a.get("name"), town=town_of(a, {"nl", "be"}), seen_bid=rec.get("bid"))
                    lots[rec["id"]] = rec
                    new += 1
        for rec in lots.values():
            if details >= NEW_DETAILS:
                break
            if "attributes" not in rec and (rec.get("end") or 0) > now:
                rec.update(lot_details(reader.props(f"/nl/l/{rec['slug']}")))
                details += 1
        for rec in sorted(lots.values(), key=lambda r: r.get("end") or 0):
            if closed >= CLOSED:
                break
            if rec.get("end") and rec["end"] < now - 600 and "final_bid" not in rec:
                props = reader.props(f"/nl/l/{rec['slug']}")
                if "attributes" not in rec:
                    rec.update(lot_details(props))
                rec.update(final_of(props))
                closed += 1
    except BlockedError as e:
        print(f"stopped: {e}")
    except requests.RequestException as e:  # a slow or failed Troostwijk page: keep what was read, next run goes on
        print(f"stopped after a network error: {type(e).__name__}")
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    ok = private_repo.put_json(PATH, state, "Car prices")
    with_final = sum(1 for r in lots.values() if r.get("final_bid") is not None)
    print(f"{new} new car lots, {details} spec pages, {closed} closed lots read; {len(lots)} cars tracked, "
          f"{with_final} with a final bid; saved: {ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
