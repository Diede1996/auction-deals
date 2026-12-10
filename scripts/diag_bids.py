"""DIAG (10 Dec 2026): bids on Marktplaats listing pages (/v/..., allowed by robots.txt)."""
import json, re, sys
from scanner.http import Http

http = Http(delay=5.0, jitter=2.0)
for u in sys.argv[1:]:
    try:
        t = http.get(u).text
    except Exception as e:
        print("ERR", u, e); continue
    m = re.search(r'"bidsInfo":(\{.*?\]\})', t)
    p = re.search(r'"priceInfo":\{"priceCents":(\d+),"priceType":"(\w+)"', t)
    acct = re.search(r'"SellerAccountType","scopeLevel":\d,"value":"(\w+)"', t)
    bids = json.loads(m.group(1))["bids"] if m else None
    top = max((b["value"] for b in bids), default=None) if bids else None
    print(f"ROW ask={int(p.group(1))/100 if p else None} {p.group(2) if p else ''} acct={acct.group(1) if acct else None} "
          f"nbids={len(bids) if bids is not None else 'NA'} top={top/100 if top else None} "
          f"dates={[b['date'][:10] for b in bids] if bids else []} | {u.split('/')[-1]}")
