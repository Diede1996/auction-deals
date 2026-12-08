"""Which Optiplex comparison listings come from dealers? Prints seller, flags and description per listing.
Run via Price lookup with query "DIAG-DEALERS model1,model2" (e.g. "DIAG-DEALERS 3060,3070,3080")."""
import html, json, os, re, statistics, sys
from collections import defaultdict
from scanner.http import Http
from scanner.marktplaats import search, is_business, condition_of

models = (sys.argv[1] if len(sys.argv) > 1 else "3060,3070,3080").split(",")
http = Http(delay=6.0, jitter=2.0)
DEALER_WORDS = re.compile(r"garantie|refurb|factuur|btw|inkoop|voorraad|op voorraad|meerdere|webshop|winkel|bedrijf|"
                          r"zakelijk|leasing|kvk|bezorg|verzending|showroom|\bpc\d{3}|\[pc|black friday|aanbieding|"
                          r"keurmerk|getest|gereviseerd|geleverd|ophalen of verzenden", re.I)
by_seller = defaultdict(set)
rows = []
for m in models:
    for q in (f"dell optiplex {m}", f"optiplex {m} micro"):
        try:
            found = search(http, q, pages=2)
        except Exception as e:
            print("FAIL", q, e); continue
        for li in found:
            title = html.unescape(li.get("title") or "")
            if m not in title:
                continue
            s = li.get("sellerInformation") or {}
            sid = str(s.get("sellerId") or "")
            iid = li.get("itemId")
            by_seller[sid].add(iid)
            rows.append((m, iid, li, s))
seen = set()
first = True
for m, iid, li, s in rows:
    if (m, iid) in seen:
        continue
    seen.add((m, iid))
    if first:
        print("SELLER KEYS", json.dumps(s)[:400]); first = False
    title = html.unescape(li.get("title") or "")
    desc = html.unescape(li.get("description") or "").replace("\n", " ")
    price = ((li.get("priceInfo") or {}).get("priceCents") or 0) / 100
    words = sorted({w.lower() for w in DEALER_WORDS.findall(title + " " + desc)})
    print(f"ROW|{m}|{price:.0f}|{iid}|seller={s.get('sellerId')}:{s.get('sellerName')}|n_optiplex={len(by_seller[str(s.get('sellerId') or '')])}"
          f"|biz={is_business(li)}|cond={condition_of(li)}|verified={s.get('isVerified')}|soi={s.get('showSoiUrl')}"
          f"|prio={li.get('priorityProduct')}|traits={li.get('traits')}|words={','.join(words)}|{title}|{desc[:300]}|{li.get('vipUrl')}")
