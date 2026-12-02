"""One-off check (2 Dec 2026): what 2dehands.be adds to the Marktplaats price check. Prints only counts.

1. robots.txt of 2dehands.be and marktplaats.nl (lines about /lrp, /q and the API).
2. Unpriced lots on the dashboard (data/lots.json): how many get a price with Marktplaats + 2dehands.
3. Lots Marktplaats prices: 2dehands-only median vs Marktplaats median (do Belgian prices differ?).
"""
import json, random, statistics, sys, time
from datetime import datetime, timezone
from scanner.http import Http
from scanner.identify import plan_for
from scanner.marktplaats import best_estimate, search
from scanner.models import Lot, WatchItem
from scanner.pricing import PriceFinder
from scanner.storage import load_yaml

n_unpriced = int(sys.argv[1]) if len(sys.argv) > 1 else 100
n_priced = int(sys.argv[2]) if len(sys.argv) > 2 else 40
http = Http(delay=4.0, jitter=1.0)
for site in ("https://www.2dehands.be", "https://www.marktplaats.nl"):
    try:
        txt = http.text(site + "/robots.txt")
        lines = [l for l in txt.splitlines() if l.lower().startswith(("user-agent", "disallow", "allow"))]
        print(f"ROBOTS {site}: {len(lines)} rules")
        agent = ""
        for l in lines:
            if l.lower().startswith("user-agent"):
                agent = l
            elif agent.strip().lower().endswith("*"):
                print("   ", l)
    except Exception as e:
        print("ROBOTS", site, "failed", e)

from pathlib import Path
# the normal search page (not the API): does it carry the listings?
import re
for site in ("https://www.2dehands.be", "https://www.marktplaats.nl"):
    try:
        page = http.text(site + "/q/makita+dhr243/")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
        print(f"SEARCH PAGE {site}: {len(page)} chars, __NEXT_DATA__: {bool(m)}, 'priceCents' x{page.count('priceCents')}, "
              f"'listings' x{page.count('"listings"')}, 'itemId' x{page.count('itemId')}")
        if m:
            d = json.loads(m.group(1))
            def find(o, path=""):
                if isinstance(o, dict):
                    for k, v in o.items():
                        if k == "listings" and isinstance(v, list):
                            print("   listings at", path + "/" + k, len(v), sorted(v[0])[:30] if v else "")
                        find(v, path + "/" + k)
            find(d)
    except Exception as e:
        print("SEARCH PAGE", site, "failed", e)
watch = load_yaml(Path("watchlist.yml"))
items = {d["name"]: WatchItem.from_dict(d) for d in watch.get("items") or []}
lots = json.load(open("data/lots.json"))["lots"]
now = datetime.now(timezone.utc)


def lot_of(d):
    return Lot(d.get("site") or "x", d["key"], d["title"], d.get("url") or "", d.get("bid"), None)


todo = [d for d in lots if not d.get("mp") and not d.get("alwaysShow") and d.get("item") in items
        and items[d["item"]].price_check and items[d["item"]].market_price is None]
random.seed(2)
random.shuffle(todo)
todo = todo[:n_unpriced]
mp_only = PriceFinder(http, {}, now, max_lookups=10_000)
both = PriceFinder(http, {}, now, max_lookups=10_000, max_lookups_2dehands=10_000)
started = time.time()
got = {"exact": [0, 0], "general": [0, 0], "other": [0, 0]}
be_share = []
for d in todo:
    item, lot = items[d["item"]], lot_of(d)
    plan = plan_for(item, lot)
    kind = plan.kind if plan and plan.kind in got else "other"
    got[kind][0] += 1
    if mp_only.for_lot(item, lot):  # priced today with Marktplaats alone (prices change, or a different title read)
        continue
    both._results = mp_only._results  # same Marktplaats answers, no second search
    est = both.for_lot(item, lot)
    if est:
        got[kind][1] += 1
        be_share.append(est.be / est.count)
print(f"\nUNPRICED sample {len(todo)} lots ({time.time() - started:.0f} s, {mp_only.lookups} MP + {both.lookups_be} 2dehands searches"
      f"{', 2dehands BLOCKED' if both.blocked_be else ''}{', MP BLOCKED' if mp_only.blocked else ''}):")
for k, (n, p) in got.items():
    print(f"   {k}: {p} of {n} get a price with 2dehands added")
if be_share:
    print(f"   share of 2dehands listings in those prices: median {statistics.median(be_share):.0%}")

priced = [d for d in lots if d.get("mp") and d.get("item") in items and (d.get("mpPlan") or {}).get("kind") == "exact"]
random.shuffle(priced)
ratios, tried = [], 0
for d in priced[:n_priced]:
    item, lot = items[d["item"]], lot_of(d)
    plan = plan_for(item, lot)
    if not plan or not plan.rules or both.blocked_be:
        continue
    tried += 1
    results = []
    for q in plan.searches[:2]:
        try:
            results += search(http, q, site="2dehands")
        except Exception as e:
            print("2dehands error", e)
            break
        found = best_estimate(results, plan.rules, item.exclude, 2)
        if found:
            ratios.append(found[0].median / d["mp"]["median"])
            break
print(f"\nPRICE LEVEL: {tried} lots priced on Marktplaats, {len(ratios)} also priceable on 2dehands alone")
if ratios:
    q = statistics.quantiles(ratios, n=4) if len(ratios) > 3 else ratios
    print(f"   2dehands median / Marktplaats median: median {statistics.median(ratios):.2f}, "
          f"middle half {q[0]:.2f}-{q[-1]:.2f}, mean {statistics.mean(ratios):.2f}")
    print("   ratios:", " ".join(f"{r:.2f}" for r in sorted(ratios)))
