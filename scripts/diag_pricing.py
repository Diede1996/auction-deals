"""One-off diagnosis (thread "Meer watchlist-kavels een prijs geven", 3 Dec 2026): for lots without a price in the
3 Dec scan, how many get a price with (a) the old bot search, (b) the new one without kit suffixes, (c) Claude's
saved type number; and how many comparable listings each finds (private only, and with shops for comparison)."""
import json, sys, time, statistics
from scanner.http import Http, BlockedError
from scanner import marktplaats, identify
from scanner.ai_query import plan_from
from scanner.identify import plan_for, battery_kit
from scanner.models import Lot, WatchItem
from scanner.storage import load_yaml
from pathlib import Path

MAX = int(sys.argv[1]) if len(sys.argv) > 1 else 250
wl = load_yaml(Path("watchlist.yml"))
items = {w.name: w for w in (WatchItem.from_dict(x) for x in wl["items"])}
lots = json.load(open("scripts/diag_lots.json"))["lots"]
http = Http(delay=4, jitter=3)
results, sent, blocked = {}, [0], [False]


def search(q, pages):
    if q not in results:
        if sent[0] >= MAX or blocked[0]:
            return None
        sent[0] += 1
        try:
            results[q] = marktplaats.search(http, q, pages=pages)
        except BlockedError as e:
            blocked[0] = True
            print("BLOCKED", e)
            return None
    return results[q]


def run(plan, item):
    if not plan or not plan.rules:
        return None
    n = 3 if plan.options or plan.kind == "exact" else 2
    found = []
    for q in plan.searches[:n]:
        r = search(q, 2 if plan.exact else 1)
        if r is None:
            return "skipped"
        found += r
    min_count = 2 if plan.exact else 4
    best = (0, 0)
    for rule in plan.rules:
        priv = marktplaats.comparable_listings(found, rule, item.exclude)
        orig = marktplaats.is_business
        marktplaats.is_business = lambda li: False
        try:
            alls = marktplaats.comparable_listings(found, rule, item.exclude)
        finally:
            marktplaats.is_business = orig
        best = max(best, (len(priv), len(alls)))
    est = marktplaats.best_estimate(found, plan.rules, item.exclude, min_count)
    try:
        est1 = marktplaats.best_estimate(found, plan.rules, item.exclude, max(2, min_count - 1))
    except Exception:
        est1 = None
    return {"min": min_count, "priv": best[0], "all": best[1], "price": est[0].median if est else None,
            "price_min_minus_1": est1[0].median if est1 else None, "searches": plan.searches[:n]}


orig_split = identify.split_kit_suffix
summary = {"old": 0, "new": 0, "ai": 0, "any": 0, "min-1": 0, "shops": 0, "lots": 0}
for rec in lots:
    item = items[rec["item"]]
    lot = Lot("x", "1", rec["title"], "u", rec["bid"], None, description=rec["desc"])
    identify.split_kit_suffix = lambda b, s: (s, None)
    old = plan_for(item, lot)
    identify.split_kit_suffix = orig_split
    new = plan_for(item, lot)
    ai = plan_from(rec["ai"])
    if ai:
        kit = battery_kit(lot.title, item.name) or battery_kit(lot.description, item.name)
        for r in ai.rules:
            r.kit = kit
    row = {"old": run(old, item), "new": run(new, item) if new and old and new.searches != old.searches else "same",
           "ai": run(ai, item)}
    if blocked[0] or sent[0] >= MAX:
        print("STOP after", summary["lots"], "lots,", sent[0], "searches")
        break
    summary["lots"] += 1
    got = {k: (v.get("price") if isinstance(v, dict) else None) for k, v in row.items()}
    if row["new"] == "same":
        got["new"] = got["old"]
    for k in ("old", "new", "ai"):
        summary[k] += bool(got[k])
    summary["any"] += bool(got["new"] or got["ai"])
    summary["min-1"] += any(isinstance(v, dict) and v.get("price_min_minus_1") for v in row.values())
    summary["shops"] += any(isinstance(v, dict) and v["all"] >= v["min"] > v["priv"]
                            for v in row.values())
    print("LOT", json.dumps({"title": rec["title"][:60], "item": rec["item"], "bid": rec["bid"], **row}, ensure_ascii=False))
print("SUMMARY", json.dumps(summary), "searches", sent[0])
