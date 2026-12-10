"""DIAG (10 Dec 2026): can the bot read the bids on Marktplaats listings from robots-allowed pages?
Prints robots.txt rules, then for a few listing pages: whether bids appear in the page and in which form."""
import json, re, sys
from scanner.http import Http

urls = sys.argv[1:]
http = Http(delay=5.0, jitter=2.0)
robots = http.get("https://www.marktplaats.nl/robots.txt").text
print("===== robots.txt (User-agent * part) =====")
part, on = [], False
for line in robots.splitlines():
    l = line.strip()
    if l.lower().startswith("user-agent:"):
        on = l.split(":", 1)[1].strip() == "*"
    elif on and l:
        part.append(l)
print("\n".join(part[:120]))
for u in urls:
    print(f"\n===== {u} =====")
    try:
        t = http.get(u).text
    except Exception as e:
        print("error", e); continue
    print("length", len(t))
    for kw in ["bids", "bidsInfo", "biddingInfo", "currentMinimumBid", "highestBid", "bod", "Biedingen", "isBiddingAllowed", "/bids"]:
        idx = [m.start() for m in re.finditer(re.escape(kw), t)][:3]
        for i in idx:
            print(f"[{kw}] ...{t[max(0,i-150):i+250]!r}")
    for m in re.finditer(r'"(/[a-z0-9/_-]*api[a-z0-9/_-]*)"', t):
        pass
    apis = sorted(set(re.findall(r'(/[A-Za-z0-9_\-/]*api/[A-Za-z0-9_\-/{}]*)', t)))
    print("api paths in page:", apis[:40])
