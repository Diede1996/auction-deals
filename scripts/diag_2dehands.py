"""One-off check (2 Dec 2026), prints only counts: the price check on the normal search pages (30 listings per
search, allowed by robots.txt) instead of the API (100 per search).

1. What the search page asks Marktplaats (title only or also description?).
2. Lots priced on the dashboard now (via the API, data/lots.json): how many keep a price on the search pages, and
   how much the median moves.
3. Unpriced lots: how many get a price when 2dehands search pages are added.
"""
import json, random, re, statistics, sys, time
from datetime import datetime, timezone
from pathlib import Path
from scanner.http import Http
from scanner.marktplaats import page_url
from scanner.models import Lot, WatchItem
from scanner.pricing import PriceFinder
from scanner.storage import load_yaml

n_priced = int(sys.argv[1]) if len(sys.argv) > 1 else 60
n_unpriced = int(sys.argv[2]) if len(sys.argv) > 2 else 40
http = Http(delay=5.0, jitter=2.0)
page = http.text(page_url("makita dhr243"))
data = json.loads(re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S).group(1))
res = data["props"]["pageProps"]["searchRequestAndResponse"]
req = res.get("searchRequest") or {}
print("SEARCH REQUEST:", json.dumps({k: v for k, v in (req.get("searchRequest") or req).items()
                                      if not isinstance(v, (list, dict)) or k in ("searchOptions",)})[:600])
print("RESPONSE KEYS:", sorted(res)[:40], "total", res.get("totalResultCount"), "listings", len(res.get("listings") or []))

watch = load_yaml(Path("watchlist.yml"))
items = {d["name"]: WatchItem.from_dict(d) for d in watch.get("items") or []}
lots = json.load(open("data/lots.json"))["lots"]
now = datetime.now(timezone.utc)
random.seed(3)


def lot_of(d):
    return Lot(d.get("site") or "x", d["key"], d["title"], d.get("url") or "", d.get("bid"), None)


finder = PriceFinder(http, {}, now, max_lookups=10_000)
priced = [d for d in lots if d.get("mp") and d.get("item") in items]
random.shuffle(priced)
started, kept, ratios, by_kind = time.time(), 0, [], {}
for d in priced[:n_priced]:
    est = finder.for_lot(items[d["item"]], lot_of(d))
    k = d["mp"].get("kind") or "?"
    by_kind.setdefault(k, [0, 0])[0] += 1
    if finder.blocked:
        break
    if est:
        kept += 1
        by_kind[k][1] += 1
        ratios.append(est.median / d["mp"]["median"])
n = sum(v[0] for v in by_kind.values())
print(f"\nPRICED NOW (API): {n} lots re-checked on search pages in {time.time() - started:.0f} s, {finder.lookups} pages"
      f"{', BLOCKED' if finder.blocked else ''}: {kept} keep a price  {by_kind}")
if ratios:
    q = statistics.quantiles(ratios, n=4) if len(ratios) > 3 else ratios
    print(f"   new median / old median: median {statistics.median(ratios):.2f}, middle half {q[0]:.2f}-{q[-1]:.2f}, "
          f"within 10%: {sum(abs(r - 1) <= 0.10 for r in ratios)} of {len(ratios)}")

todo = [d for d in lots if not d.get("mp") and not d.get("alwaysShow") and d.get("item") in items
        and items[d["item"]].price_check and items[d["item"]].market_price is None]
random.shuffle(todo)
mp_only = PriceFinder(http, {}, now, max_lookups=10_000)
both = PriceFinder(http, {}, now, max_lookups=10_000, max_lookups_2dehands=10_000)
got, tested = 0, 0
for d in todo[:n_unpriced]:
    if mp_only.blocked or both.blocked_be:
        break
    item, lot = items[d["item"]], lot_of(d)
    if mp_only.for_lot(item, lot):
        continue
    tested += 1
    both._results = mp_only._results
    if both.for_lot(item, lot):
        got += 1
print(f"\nUNPRICED: {tested} lots without a Marktplaats price, {got} get one with 2dehands pages added "
      f"({mp_only.lookups} MP + {both.lookups_be} 2dehands pages{', MP BLOCKED' if mp_only.blocked else ''}"
      f"{', 2dehands BLOCKED' if both.blocked_be else ''})")
