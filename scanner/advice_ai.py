"""Claude's buy advice every day, through the API (Diede, 12 Nov 2026).

The same steps as the scheduled Claude session (scanner/advice.py, docs/claude-advice.md), but run by the bot itself
after each daily scan with a small Claude model (Haiku), so every promising lot is checked before Diede sees it, not
only 40 twice a week. Lots without a Marktplaats price get a search on 2dehands.be (the Belgian sister site of
Marktplaats); Claude picks the listings that really compare there too. Prices always come from real listings: the
median of the ones Claude kept, never from Claude's memory.

    python -m scanner.advice_ai --private ../auction-private     (needs ANTHROPIC_API_KEY)
"""
from __future__ import annotations

import argparse
import html
import json
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote_plus, urlparse

from . import advice, claude_check, private_repo
from .identify import battery_kit, kit_compares, listing_kit, specs_compare, specs_from_text

log = logging.getLogger(__name__)

MODEL = claude_check.MODEL
MAX_JUDGE = 150  # lots per day; ones judged before on the same listings are skipped, so a normal day has far fewer
MAX_2DEHANDS = 30  # 2dehands searches per day for lots Marktplaats couldn't price

SYSTEM = """You check auction lots for a Dutch reseller who buys at auctions and resells on Marktplaats/2dehands.
You get one lot and numbered second-hand listings a bot found for it. Decide which listings are REALLY the same
thing as the lot, so the reseller's price is right. Be strict, when in doubt leave a listing out:
- exactly the same model and version: the type number must match (Kärcher BR 30/1 is not BR 35/12; K5 home model is
  not an HD professional machine; Makita DHR243 is not DHR242), same storage/memory for laptops and phones (500 GB = 512 GB; 1 TB or 2 TB is NOT the same as 512 GB), same
  year or chip for Apple;
- the whole device in working order: not only a battery, charger, case, attachment or part; not a set with other
  machines; not "defect" or "for parts";
- cordless tools: a lot "zonder accu", "excl. accu", "body", "solo" or Makita ...Z/ZJ is the bare machine; then
  keep ONLY listings that are bare too, never one "met accu", with Ah, accu's, lader or a kit code like RTJ/SFE.
  A lot with batteries: leave out the bare listings. Read the lot title word for word; the line "Battery:" says
  what the bot read there;
- private sellers only: leave out shops and traders. Signs: several listings with the same title where only a year,
  number or size differs, "Pack 2015", "BTW", "garantie", "factuur", "inruil", "leverbaar", a company name.
modelKnown = false when the lot itself doesn't say which model it is (only a brand and a kind of machine, or
several different models in one lot): then keep nothing.
verdict: "kopen" = the model is clear and at least 2 listings really compare (the bot works out the price and max
bid from those; you don't know the bid, so never doubt because of the price); "twijfel" = model unknown, fewer
than 2 real listings, or a mixed lot; "niet" = defect, for parts, poor resale, or a trap.
dropUnseen = true when the search clearly mixes in other models (the dearer listings beyond the ones shown then
don't count either). model = what the lot is, as precisely as it says. confidence: hoog / middel / laag.
reason: one or two short sentences, ALWAYS in Dutch: what compares, and what the bot got wrong if it did. risks: optional,
short, Dutch. Never guess a price."""

SCHEMA = {
    "type": "object",
    "properties": {
        "modelKnown": {"type": "boolean"},
        "keep": {"type": "array", "items": {"type": "integer"}},
        "verdict": {"type": "string", "enum": ["kopen", "twijfel", "niet"]},
        "model": {"type": "string"},
        "confidence": {"type": "string", "enum": ["hoog", "middel", "laag"]},
        "reason": {"type": "string"},
        "risks": {"type": "string"},
        "dropUnseen": {"type": "boolean"},
    },
    "required": ["modelKnown", "keep", "verdict", "model", "confidence", "reason", "risks", "dropUnseen"],
    "additionalProperties": False,
}


def _lot_text(lot: dict) -> list[str]:
    out = [f"LOT: {lot.get('title')}", f"Category: {lot.get('item')}"]
    if lot.get("units") and int(lot["units"]) > 1:
        out.append(f"Items in the lot: {lot['units']} (listing prices are per item)")
    if lot.get("description"):
        out.append(f"Description: {str(lot['description'])[:600]}")
    if lot.get("auction"):
        out.append(f"Auction: {lot['auction']}")
    kit = lot_kit(lot)
    if kit == "bare":
        out.append("Battery: the lot is WITHOUT battery and charger (bare machine): only bare listings compare")
    elif kit == "battery":
        out.append("Battery: the lot comes WITH battery: bare listings ('zonder accu', 'body', 'solo') don't compare")
    return out


def lot_kit(lot: dict) -> str | None:
    """"bare" / "battery" for a cordless tool lot whose title (or else description) says so."""
    item = lot.get("item") or ""
    return battery_kit(lot.get("title") or "", item) or battery_kit(str(lot.get("description") or ""), item)


def drop_wrong_kit(j: dict, lot: dict, listings: list[dict]) -> dict:
    """Claude kept a listing with batteries for a "zonder accu" lot (or the other way round): drop it, so the price
    only comes from what really compares (Diede, 25 Nov 2026: MAKITA DDF484 zonder accu priced as one with accu)."""
    kit = lot_kit(lot)
    if not kit or not j.get("keep"):
        return j
    keep = [i for i in j["keep"] if not (isinstance(i, int) and 0 <= i < len(listings))
            or kit_compares(kit, listing_kit(listings[i].get("title") or "", listings[i].get("desc") or ""))]
    if len(keep) < len(j["keep"]):
        j["keep"] = keep
        if len(keep) < 2 and j.get("verdict") == "kopen":
            j["verdict"] = "twijfel"
        what = "zonder accu" if kit == "bare" else "met accu"
        j["reason"] = (j.get("reason") or "").rstrip() + f" [Bot: kavel is {what}; advertenties met het andere " \
            f"pakket weggelaten, {len(keep)} over.]"
    return j


def drop_wrong_specs(j: dict, lot: dict, listings: list[dict]) -> dict:
    """Claude kept a laptop listing with other memory or storage than the lot (16 GB / 512 GB lot, 1 TB listing):
    drop it (Diede, 10 Dec 2026: MacBook Pro 16 M1 Pro 500 GB compared with 1 TB and 2 TB listings)."""
    specs = specs_from_text(lot.get("title") or "", lot.get("item") or "", str(lot.get("description") or ""))
    if not specs or not j.get("keep"):
        return j
    keep = [i for i in j["keep"] if not (isinstance(i, int) and 0 <= i < len(listings))
            or specs_compare(specs, listings[i].get("title") or "", listings[i].get("desc") or "")]
    if len(keep) < len(j["keep"]):
        j["keep"] = keep
        if len(keep) < 2 and j.get("verdict") == "kopen":
            j["verdict"] = "twijfel"
        what = " / ".join(x for x in (f"{specs[0]} GB" if specs[0] else None,
                                      (f"{int(specs[1]) // 1024} TB" if int(specs[1]) >= 1024 else f"{specs[1]} GB")
                                      if specs[1] else None) if x)
        j["reason"] = (j.get("reason") or "").rstrip() + f" [Bot: kavel is {what}; advertenties met ander " \
            f"geheugen of andere opslag weggelaten, {len(keep)} over.]"
    return j


def prompt(lot: dict, listings: list[dict], unseen: int = 0, where: str = "Marktplaats") -> str:
    lines = _lot_text(lot) + ["", f"LISTINGS ON {where.upper()} (cheapest first):"]
    for i, li in enumerate(listings):
        each = f" (per piece, set of {li['of']})" if li.get("of") else ""
        bid = " (bieden vanaf)" if li.get("bid") else ""
        lines.append(f"{i}. €{li.get('price'):g}{each}{bid} {li.get('title') or ''}"
                     + (f" | {li['desc']}" if li.get("desc") else ""))
    if unseen:
        lines.append(f"(+ {unseen} dearer listings not shown)")
    return "\n".join(lines)


def ask(client, text: str) -> dict | None:
    try:
        r = client.messages.create(model=MODEL, max_tokens=2000, system=SYSTEM,
                                   output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                                   messages=[{"role": "user", "content": text}])
    except Exception as e:
        log.warning("advice: Claude call failed: %s (%r)", e, getattr(e, "__cause__", None))
        return None
    if r.stop_reason != "end_turn":
        return None
    try:
        j = json.loads(next((b.text for b in r.content if b.type == "text"), ""))
    except json.JSONDecodeError:
        return None
    if j.get("modelKnown") is False:  # no type number in the lot: no listing can be "the same", whatever was kept
        j["keep"], j["verdict"] = [], "niet" if j.get("verdict") == "niet" else "twijfel"
    return j


# ---------------------------------------------------------------- 2dehands for lots Marktplaats couldn't price

def query_of(lot: dict, rough: bool = False) -> str | None:
    """The bot's own search (brand + type number) for a lot with a known model; with `rough`, also its search
    for a lot without one (only for favorites: Diede wants a price for every lot she starred)."""
    plan = lot.get("mpPlan") or {}
    if not rough and (plan.get("kind") != "exact" or not plan.get("model")):
        return None
    url = plan.get("search") or lot.get("mpSearch") or ""
    path = urlparse(url).path
    if "/q/" in path:
        return unquote_plus(path.split("/q/", 1)[1].strip("/")).strip() or None
    q = parse_qs(urlparse(url).query).get("query")
    return q[0] if q else (" ".join(x for x in (plan.get("brand"), plan.get("model")) if x) or None)


def lots_for_2dehands(lots: list[dict], old: dict, now: datetime, limit: int = MAX_2DEHANDS,
                      favorites: set | None = None) -> list[dict]:
    """Lots without a Marktplaats price to search on 2dehands: favorites first (also without a type number, and
    again each day while they have no price), then lots with a known model that weren't searched before."""
    favorites = favorites or set()
    out = []
    for lot in lots:
        if lot.get("mp") or lot.get("item") in advice.SKIP_ITEMS:
            continue
        fav = lot.get("key") in favorites
        prev = old.get(lot.get("key"))
        if prev and not (fav and prev.get("price") is None):
            continue
        closes = advice._closes(lot)
        if not closes or closes < now or closes > now + timedelta(hours=advice.WINDOW_HOURS):
            continue
        if query_of(lot, rough=fav):
            out.append((not fav, closes, lot))
    out.sort(key=lambda t: (t[0], t[1]))
    return [lot for *_, lot in out[:limit]]


def search_2dehands(http, query: str) -> list[dict]:
    from .marktplaats import PRICED_TYPES, condition_of, is_business, search
    rows = []
    for li in search(http, query, site="2dehands"):
        info = li.get("priceInfo") or {}
        if info.get("priceType") not in PRICED_TYPES or not info.get("priceCents") or is_business(li):
            continue
        if condition_of(li) in ("niet werkend", "defect"):
            continue
        vip = li.get("vipUrl") or ""
        rows.append({"price": round(info["priceCents"] / 100, 2),
                     "title": html.unescape(li.get("title") or "").strip()[:90],
                     "desc": html.unescape(li.get("description") or "").replace("\n", " ").strip()[:100],
                     **({"bid": True} if info.get("priceType") == "MIN_BID" else {}),
                     "url": ("https://www.2dehands.be" + vip) if vip.startswith("/") else vip})
    rows.sort(key=lambda r: r["price"])
    return rows[:30]


# ---------------------------------------------------------------- the daily run

def judge(root: Path, private: Path, now: datetime, client, http=None) -> dict:
    """Claude's judgments for today's lots, in the format advice.apply() takes."""
    data, lots = advice.all_lots(root, private)
    by_key = {lot.get("key"): lot for lot in lots}
    old = (advice._load(private / advice.ADVICE_PATH) or {}).get("lots") or {}
    todo = advice.prepare(root, private, now, MAX_JUDGE)
    judgments: dict = {}
    for entry in todo["lots"]:
        mp = entry.get("marktplaats") or {}
        if mp.get("sameListingsAs"):
            judgments[entry["key"]] = {"sameAs": mp["sameListingsAs"]}
            continue
        lot = by_key.get(entry["key"]) or entry
        j = ask(client, prompt(lot, mp.get("listings") or [], mp.get("notShown") or 0))
        if j:
            j = drop_wrong_kit(j, lot, mp.get("listings") or [])
            j = drop_wrong_specs(j, lot, mp.get("listings") or [])
            j["source"] = "marktplaats"
            judgments[entry["key"]] = j
    judgments = {k: j for k, j in judgments.items() if not j.get("sameAs") or j["sameAs"] in judgments}
    if http is None:
        from .http import Http
        http = Http(delay=4.0, jitter=3.0)
    done: dict = {}  # same search and title (ten identical lots): one search and one judgment
    favs = advice.favorite_keys(data)
    for lot in lots_for_2dehands(lots, old, now, favorites=favs):
        q = query_of(lot, rough=lot.get("key") in favs)
        same = (q, lot.get("title"))
        if same in done:
            judgments[lot["key"]] = dict(judgments[done[same]])
            continue
        try:
            found = search_2dehands(http, q)
        except Exception as e:  # blocked or down: the rest waits for tomorrow
            log.warning("advice: 2dehands search failed: %s", e)
            break
        if len(found) < advice.MIN_LISTINGS:
            continue
        j = ask(client, prompt(lot, found, where="2dehands.be"))
        if not j:
            continue
        j = drop_wrong_kit(j, lot, found)
        j = drop_wrong_specs(j, lot, found)
        keep = {i for i in j.get("keep") or [] if isinstance(i, int) and 0 <= i < len(found)}
        j["listings"] = [found[i] for i in sorted(keep)]
        j["keep"] = []
        j["source"] = "2dehands"  # no listing kept: apply() gives no price (it needs 2 real listings)
        judgments[lot["key"]] = j
        done[same] = lot["key"]
    return judgments


def add_bids(root: Path, private: Path, result: dict, now: datetime, http=None) -> int:
    """Read the bids on the listings Claude counted for the lots it would buy (bids.py) and lower their max bid when
    the bids say the sale will be lower. Lots closing soonest first; bids read in the last days are reused.
    Returns the number of listing pages read."""
    from . import bids as bids_mod
    from .http import BlockedError
    data, lots = advice.all_lots(root, private)
    settings = data.get("settings") or {}
    by_key = {lot.get("key"): lot for lot in lots}
    todo = [(k, a) for k, a in (result.get("lots") or {}).items()
            if a.get("label") in ("kopen", "twijfel") and a.get("price") is not None and a.get("kept")
            and k in by_key and (not a.get("closes") or datetime.fromisoformat(a["closes"]) > now)]
    todo.sort(key=lambda x: x[1].get("closes") or "9999")
    if http is None:
        from .http import Http
        http = Http(delay=5.0, jitter=3.0)
    pages = 0
    for key, a in todo:
        lot = by_key[key]
        fresh = a.get("bidsAt") and now - datetime.fromisoformat(a["bidsAt"]) < timedelta(days=bids_mod.REFRESH_DAYS) \
            and a.get("bidsFor") == a.get("kept")
        if not fresh:
            if pages >= bids_mod.PER_RUN:
                continue
            by_url = {li.get("url"): li for li in (lot.get("mp") or {}).get("listings") or []}
            urls = sorted(a["kept"], key=lambda u: (by_url.get(u, {}).get("kind") != "bid", by_url.get(u, {}).get("price") or 0))
            urls = urls[:min(bids_mod.PER_LOT, bids_mod.PER_RUN - pages)]
            try:
                rows = bids_mod.read(http, urls, now)
            except BlockedError as e:
                log.warning("advice: Marktplaats blocked the bid check: %s", e)
                break
            pages += len(urls)
            a["bids"] = [{"url": r["url"], "top": r["top"], "n": r["n"]} for r in rows if r["n"]]
            a["bidsRead"] = len(rows)
            a["bidsAt"], a["bidsFor"] = now.isoformat(), a.get("kept")
            a["bidPrice"] = bids_mod.bid_price(rows)
        units = max(1, int(lot.get("units") or 1))
        a["maxBid"] = advice.max_bid(lot, settings, a["price"] * units, a.get("bidPrice"))
        nb = advice.next_bid(lot)
        a["label"] = advice.label(a.get("verdict"), None if nb is None else nb <= a["maxBid"], a["price"])
    return pages


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--private", required=True, help="a checkout of auction-private")
    a = ap.parse_args(argv)
    import os
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if key:  # the shape only, never the key itself: a pasted space or line break inside breaks every call
        k = key.strip()
        print(f"API key: {len(k)} characters, starts with sk-ant-: {k.startswith('sk-ant-')}, "
              f"plain ASCII without spaces: {k.isascii() and not any(c.isspace() for c in k)}")
    client = claude_check.client_from_env()
    if client is None:
        print("no ANTHROPIC_API_KEY: no Claude advice today")
        return 0
    root, private, now = Path(a.root), Path(a.private), datetime.now(timezone.utc)
    started = time.time()
    judgments = judge(root, private, now, client)
    res = advice.apply(root, private, judgments, now, daily=True)
    try:
        pages = add_bids(root, private, res, now)
        print(f"Marktplaats bids: read {pages} listing pages; "
              f"{sum(1 for x in res['lots'].values() if x.get('bidPrice'))} lots have a bid price")
    except Exception as e:  # the bids are extra: the advice is saved without them
        log.warning("advice: bid check failed: %s", e)
    counts: dict[str, int] = {}
    for x in res["lots"].values():
        counts[x["label"]] = counts.get(x["label"], 0) + 1
    print(f"Claude judged {len(judgments)} lots in {time.time() - started:.0f} s; advice now {counts}")
    if not private_repo.put_json(advice.ADVICE_PATH, res, "Claude advice (daily)"):
        print("could not save the advice to the private repository", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
