"""One-off search for cars Diede might buy for OWN use (workflow "Car search"), on Troostwijk only.

Reads the running auction list (/nl/auctions, never /search), keeps the NL/BE vehicle auctions (by auction name),
reads their pages, keeps lots whose title names a wanted model (MODELS, a regular expression), and reads those lot
pages for their specs (km, NAP, APK, BPM, margin...), and for Dutch plates RDW's open data (odometer judgement,
first registration in NL, APK, open recalls). Saved to the PRIVATE repository as lookups/cars-<date>.json:
Troostwijk's terms forbid making their lots public, so this public log only shows counts.
"""
from __future__ import annotations

import os
import re
import sys

import requests
from datetime import datetime, timezone
from types import SimpleNamespace

from . import private_repo
from .auction_lots import lot_details
from .http import BlockedError
from .sites.troostwijk import Reader, countries_of, list_auctions, read_auction, town_of

VEHICLE_AUCTION = re.compile(r"auto|car|voertuig|vehicle|daily driver|lease|occasion|bedrijfswagen|mobility|"
                             r"personenwagen|wagens", re.I)
DEFAULT_MODELS = (r"\barteon\b|superb|octavia|passat|\b[sv]60\b|\b[sv]90\b|\bxc40\b|\ba3\b|\ba4\b|\ba5\b|e-?tron|\bq4\b|\bid\.? ?([3457]|polo)\b|enyaq|elroq|ioniq|"
                  r"kona electric|e-?niro|niro ev|\bev[369]\b|model [3ysx]\b|polestar|\bmg ?4\b|zs ev|\bzoe\b|"
                  r"e-tech|cupra born|e-?208|e-?2008|e-?308|e-?c4|\bleaf\b|ex30|recharge|\bc40\b|bz4x|ariya|mach-e|"
                  r"\bi[34]\b|\bix[13]?\b|\beq[abce]\b|e-golf|e-up|elektrisch|electric|\bbev\b|kwh")


RDW = "https://opendata.rdw.nl/resource/m9d7-ebf2.json"
RDW_FIELDS = ("tellerstandoordeel", "jaar_laatste_registratie_tellerstand", "datum_eerste_toelating",
              "datum_eerste_tenaamstelling_in_nederland", "datum_tenaamstelling", "vervaldatum_apk",
              "export_indicator", "openstaande_terugroepactie_indicator", "taxi_indicator", "wam_verzekerd",
              "catalogusprijs", "massa_rijklaar", "handelsbenaming", "inrichting")
PLATE = re.compile(r"\b([A-Z0-9]{1,3}-[A-Z0-9]{1,3}-[A-Z0-9]{1,3})\b")


def plate_of(rec: dict) -> str | None:
    """The Dutch plate from the lot's attributes ("Kenteken") or its title, without dashes."""
    for a in rec.get("attributes") or []:
        if "kenteken" in str(a.get("name") or "").lower():
            v = re.sub(r"[^A-Za-z0-9]", "", str(a.get("value") or "")).upper()
            if 6 <= len(v) <= 8 and re.search(r"\d", v) and re.search(r"[A-Z]", v):
                return v
    m = PLATE.search((rec.get("title") or "").upper())
    if m and len(m.group(1).replace("-", "")) == 6:
        return m.group(1).replace("-", "")
    return None


def rdw(plate: str) -> dict | None:
    """RDW open data (public): odometer judgement (NAP), dates, APK, recalls. None when RDW doesn't know it."""
    try:
        r = requests.get(RDW, params={"kenteken": plate}, timeout=20)
        rows = r.json() if r.ok else []
    except Exception:
        return None
    if not rows:
        return None
    return {k: rows[0].get(k) for k in RDW_FIELDS if rows[0].get(k) is not None}


def add_rdw_to_saved(path: str) -> int:
    """Only add RDW data to an earlier saved search (no Troostwijk pages read)."""
    import base64
    import json
    repo, tok = private_repo.repo_name(), private_repo.token()
    r = requests.get(f"{private_repo.API}/repos/{repo}/contents/{path}", timeout=30,
                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"})
    if not r.ok:
        print(f"could not read {path}: {r.status_code}")
        return 1
    data = json.loads(base64.b64decode(r.json()["content"]))
    for rec in data.get("lots") or []:
        plate = plate_of(rec)
        if plate:
            rec["plate"] = plate
            rec["rdw"] = rdw(plate)
    n = sum(1 for x in data.get("lots") or [] if x.get("rdw"))
    ok = private_repo.put_json(path, data, f"RDW data for {path}")
    print(f"{n} of {len(data.get('lots') or [])} checked at RDW; saved: {ok}")
    return 0 if ok else 1


def main() -> int:
    if os.environ.get("RDW_ONLY"):
        return add_rdw_to_saved(os.environ["RDW_ONLY"].strip())
    models = re.compile(os.environ.get("MODELS") or DEFAULT_MODELS, re.I)
    reader = Reader(SimpleNamespace(http=None), 8.0)
    found: list[dict] = []
    auctions_read = 0
    try:
        auctions = list_auctions(reader, 25)
        cars = [a for a in auctions if countries_of(a) & {"nl", "be"} and VEHICLE_AUCTION.search(a.get("name") or "")]
        print(f"{len(auctions)} auctions listed, {len(cars)} NL/BE vehicle auctions")
        pages_left = 120
        for a in cars:
            if pages_left <= 0:
                break
            lots, _ = read_auction(reader, a["urlSlug"], min(pages_left, 10))
            pages_left -= max(1, (len(lots) + 47) // 48)
            auctions_read += 1
            for rec in lots:
                if rec.get("title") and models.search(rec["title"]):
                    rec["auction"] = a.get("name")
                    rec["auction_slug"] = a.get("urlSlug")
                    rec["town"] = town_of(a, {"nl", "be"})
                    found.append(rec)
        print(f"{auctions_read} vehicle auctions read, {len(found)} lots match")
        for i, rec in enumerate(found[:80]):
            try:
                rec.update(lot_details(reader.props(f"/nl/l/{rec['slug']}")))
            except BlockedError:
                raise
            except Exception as e:
                rec["error"] = type(e).__name__
            plate = plate_of(rec)
            if plate:
                rec["plate"] = plate
                rec["rdw"] = rdw(plate)
            if (i + 1) % 20 == 0:
                print(f"{i + 1} lot pages read")
    except BlockedError as e:
        print(f"stopped: {e}")
    if not found:
        print("nothing found; nothing saved")
        return 0
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    data = {"read": datetime.now(timezone.utc).isoformat(), "auctions_read": auctions_read, "lots": found}
    ok = private_repo.put_json(f"lookups/cars-{day}.json", data, f"Car search {day}")
    print(f"{sum(1 for r in found if r.get('rdw'))} of {len(found)} checked at RDW")
    print(f"saved {len(found)} lots to the private repository: {ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
