"""The morning mail on a closing day (Diede, 2 Dec 2026: "op de ochtend van een sluitende veiling die dag een
berichtje op mijn mail ... ik heb ook tijd nodig om de max biedingen in te stellen").

At 07:30 (Amsterdam) on a day when lots close, one mail lists what closes today and is worth a bid: your favorites
and the lots Claude says to buy (or doubts, with a price and room to bid, as on the Lots tab), grouped per
auction and pickup address, with closing time, the bid at the last scan and the max bid. No lots, no mail.
Sent by the 'Favorite reminders' job (scanner/reminders.py), which stays awake, so it doesn't depend on GitHub's
late schedule. Troostwijk lots come from the private repository and only go to your own mailbox.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from urllib.parse import quote_plus

from . import advice as adv_mod
from .telegram import attr, esc
from .util import AMS, fmt_eur, from_iso

SKIP_ITEMS = {"Wine", "Spirits", "Mixed lot", "Clothing"}  # shown on the dashboard for sharing, not for a profit bid


def send_time(cfg: dict) -> time:
    try:
        h, m = str(cfg.get("at") or "07:30").split(":")
        return time(int(h), int(m))
    except ValueError:
        return time(7, 30)


def due(now: datetime, cfg: dict, state: dict) -> bool:
    """Time for today's mail: past the send time (Amsterdam) and not yet sent (or checked) today."""
    if cfg.get("enabled", True) is False:
        return False
    local = now.astimezone(AMS)
    return local.time() >= send_time(cfg) and state.get("morning") != local.date().isoformat()


def _hidden(hidden: dict | None) -> set[str]:
    items = (hidden or {}).get("items") or {}
    return {k for k, v in items.items() if isinstance(v, dict) and v.get("h")}


def _claude(lot: dict, a: dict | None, settings: dict) -> tuple[str | None, float | None]:
    """(label, max bid) by Claude's price and today's bid: 'kopen', 'twijfel' (only with a price and room), or None."""
    if not a or a.get("price") is None or str(a.get("verdict") or "").lower().startswith("niet"):
        return None, None
    units = max(1, int(lot.get("units") or 1))
    mx = adv_mod.max_bid(lot, settings, float(a["price"]) * units, a.get("bidPrice"))
    nb = adv_mod.next_bid(lot)
    if mx <= 0 or nb is None or nb > mx:
        return None, mx
    v = str(a.get("verdict") or "").lower()
    return ("kopen" if v.startswith("kopen") else "twijfel"), mx


def _need(minutes: float | None, rules: list) -> int | None:
    if minutes is None or not rules:
        return 1
    for up_to, lots in rules:
        if minutes <= up_to:
            return int(lots)
    return None


def pick(favs: list[dict], lots: list[dict], advice: dict | None, hidden: dict | None, settings: dict,
         driving: dict, now: datetime) -> list[dict]:
    """The lots closing later today worth a look: favorites always, Claude's buys when the drive is worth it
    (driving.trip_rules, counted per pickup address and closing day, like the dashboard)."""
    today = now.astimezone(AMS).date()
    by_key = {lot["key"]: lot for lot in lots if isinstance(lot, dict) and lot.get("key")}
    fav_keys = {f["key"] for f in favs}
    advice_lots = (advice or {}).get("lots") or {}
    hide = _hidden(hidden)
    rows = []
    for f in favs:  # favorites, also when the lot isn't in today's scan (closing time saved with the star)
        lot = by_key.get(f["key"]) or {}
        closes = from_iso(lot.get("closes") or f.get("closes"))
        if not closes or closes <= now or closes.astimezone(AMS).date() != today:
            continue
        label, mx = _claude(lot, advice_lots.get(f["key"]), settings) if lot else (None, None)
        if mx is None:
            mx = (advice_lots.get(f["key"]) or {}).get("maxBid") or lot.get("maxBid") or f.get("maxBid")
        rows.append({"fav": True, "lot": lot, "f": f, "closes": closes, "label": label, "maxBid": mx})
    for lot in lots:
        key = lot.get("key")
        if not key or key in fav_keys or key in hide or lot.get("item") in SKIP_ITEMS or lot.get("repairOf") in SKIP_ITEMS:
            continue
        closes = from_iso(lot.get("closes"))
        if not closes or closes <= now or closes.astimezone(AMS).date() != today:
            continue
        label, mx = _claude(lot, advice_lots.get(key), settings)
        if not label and lot.get("marketSource") == "table" and not advice_lots.get(key):
            nb, bot_mx = adv_mod.next_bid(lot), lot.get("maxBid")  # clothing priced from your own Vinted sales
            if bot_mx and nb is not None and nb <= bot_mx:
                label, mx = "prijstabel", bot_mx
        if label:
            rows.append({"fav": False, "lot": lot, "f": {"key": key, "title": lot.get("title") or key,
                                                          "url": lot.get("url")}, "closes": closes,
                         "label": label, "maxBid": mx})
    # the drive: drop non-favorites at a pickup where too few lots are worth it (favorites always stay)
    rules = driving.get("trip_rules") or []
    transport = bool((driving.get("transport") or {}).get("enabled"))
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(_place(r).lower(), []).append(r)
    keep = []
    for g in groups.values():
        trip = next((r["lot"].get("trip") for r in g if r["lot"].get("trip")), None) or {}
        delivery = any(r["lot"].get("delivery") for r in g)
        need = _need(trip.get("min"), rules)
        ok = delivery or (need is None and transport) or (need is not None and len(g) >= need)
        keep += [r for r in g if ok or r["fav"] or r["lot"].get("followed")]
    return sorted(keep, key=lambda r: (r["closes"], r["f"]["title"]))


def _link(f: dict, text: str, escape: bool = True) -> str:
    text = esc(text) if escape else text
    return f'<a href="{attr(f["url"])}">{text}</a>' if f.get("url") else text


def _place(r: dict) -> str:
    lot, f = r["lot"], r["f"]
    return (lot.get("pickup") or f.get("pickup") or lot.get("location") or "").strip()


def message(rows: list[dict], now: datetime, url: str | None = None, scanned: datetime | None = None) -> str:
    n = len(rows)
    first = min(r["closes"] for r in rows).astimezone(AMS)
    head = (f"☀️ <b>Vandaag sluit{'en' if n != 1 else ''} {n} kavel{'s' if n != 1 else ''}, "
            f"de eerste om {first:%H:%M}</b>")
    lines = [head, "Tijd om je max bod in te stellen."]
    if scanned:
        lines[-1] += f" Biedingen van de laatste scan ({scanned.astimezone(AMS):%d-%m %H:%M}); kijk op de site voor het actuele bod."
    lines.append("")
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((_place(r).lower(), (r["lot"].get("auction") or r["f"].get("auction") or "").lower()), []).append(r)
    for _, items in sorted(groups.items(), key=lambda g: g[1][0]["closes"]):
        lot0, f0 = items[0]["lot"], items[0]["f"]
        place = _place(items[0])
        site = lot0.get("siteName") or f0.get("siteName") or ""
        auction = lot0.get("auction") or f0.get("auction") or ""
        trip = next((r["lot"].get("trip") for r in items if r["lot"].get("trip")), None) or {}
        km = f" · {trip['km']:.0f} km" if isinstance(trip.get("km"), (int, float)) else ""
        if place:
            maps = "https://www.google.com/maps/search/?api=1&query=" + quote_plus(place)
            lines.append(f'📍 <a href="{attr(maps)}"><b>{esc(place)}</b></a>{km}')
        else:
            lines.append("📍 <b>Ophaaladres nog onbekend</b>")
        if site or auction:
            lines.append("🏷 " + esc(" · ".join(x for x in (site, auction[:90]) if x)))
        when = next((r["lot"].get("pickupWhen") or r["f"].get("pickupWhen") for r in items
                     if r["lot"].get("pickupWhen") or r["f"].get("pickupWhen")), None)
        if when:
            lines.append(f"🚚 Ophalen: {esc(when)}")
        same: dict[tuple, list] = {}  # identical lots (same title, max bid and advice) on one line
        for r in items:
            k = ((r["f"].get("title") or "").strip().lower(), r["maxBid"], r["label"], r["fav"])
            same.setdefault(k, []).append(r)
        for group in same.values():
            r0 = group[0]
            tag = "⭐ " if r0["fav"] else ""
            extra = []
            if r0["maxBid"]:
                extra.append(f"max bod <b>{fmt_eur(r0['maxBid'])}</b>")
            if r0["label"] in ("kopen", "twijfel"):
                extra.append(f"Claude: {r0['label']}")
            if len(group) == 1:
                lot, f = r0["lot"], r0["f"]
                bits = [f"sluit {r0['closes'].astimezone(AMS):%H:%M}"]
                bid = lot.get("bid", f.get("bid"))
                if bid is not None:
                    bits.append(f"bod {fmt_eur(bid)}")
                lines.append(f"• {tag}{_link(f, (f.get('title') or '')[:90])}\n   " + " · ".join(bits + extra))
                continue
            title = esc((r0["f"].get("title") or "")[:90])
            lines.append(f"• {tag}<b>{len(group)}×</b> {title}" + ("\n   " + " · ".join(extra) if extra else ""))
            stamps = []
            for r in group:
                bid = r["lot"].get("bid", r["f"].get("bid"))
                txt = f"{r['closes'].astimezone(AMS):%H:%M}" + (f" ({fmt_eur(bid)})" if bid is not None else "")
                stamps.append(_link(r["f"], txt, escape=False))
            lines.append("   sluit (bod): " + " · ".join(stamps))
        lines.append("")
    if url:
        lines.append(f'📊 <a href="{attr(url)}">Dashboard</a>')
    return "\n".join(lines).rstrip()


def subject(rows: list[dict]) -> str:
    n = len(rows)
    first = min(r["closes"] for r in rows).astimezone(AMS)
    return f"☀️ Vandaag sluit{'en' if n != 1 else ''} {n} kavel{'s' if n != 1 else ''} (eerste om {first:%H:%M})"


def build(favs: list[dict], data: dict, lots: list[dict], advice: dict | None, hidden: dict | None, config: dict,
          now: datetime, url: str | None = None) -> tuple[str, str] | None:
    """(subject, text) for today's mail, or None when nothing worth a bid closes today."""
    rows = pick(favs, lots, advice, hidden, data.get("settings") or {}, config.get("driving") or {}, now)
    if not rows:
        return None
    return subject(rows), message(rows, now, url, from_iso(data.get("generated")))
