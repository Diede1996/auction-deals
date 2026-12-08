"""How many listings does the dealer filter drop? Price lookup query "DIAG-DEALERS q1;q2;..." prints per search the
listings flagged as dealer (name + title) and the count, so the filter can be checked on other categories."""
import html, sys
from scanner.http import Http
from scanner.marktplaats import search, looks_like_dealer, bulk_sellers, BUSINESS_TRAITS

queries = (sys.argv[1] if len(sys.argv) > 1 else "dell optiplex 3060").split(";")
http = Http(delay=6.0, jitter=2.0)


def old_business(li):
    s = li.get("sellerInformation") or {}
    return bool(s.get("showWebsiteUrl") or (li.get("priorityProduct") or "NONE") != "NONE"
                or str(li.get("itemId") or "").startswith("a") or BUSINESS_TRAITS & set(li.get("traits") or []))


for q in queries:
    try:
        found = [li for li in search(http, q.strip()) if (li.get("priceInfo") or {}).get("priceCents")]
    except Exception as e:
        print("FAIL", q, e); continue
    bulk = bulk_sellers(found)
    old = new = 0
    for li in found:
        s = li.get("sellerInformation") or {}
        o = old_business(li)
        n = o or looks_like_dealer(li) or s.get("sellerId") in bulk
        old += o; new += n
        if n and not o:
            why = "bulk" if s.get("sellerId") in bulk and not looks_like_dealer(li) else "dealer"
            print(f"NEW|{q}|{why}|{s.get('sellerName')}|{li['priceInfo']['priceCents']/100:.0f}|"
                  f"{html.unescape(li.get('title') or '')[:70]}|{html.unescape(li.get('description') or '')[:140]}")
    print(f"SUM|{q}|{len(found)} priced|old business {old}|new {new}")
