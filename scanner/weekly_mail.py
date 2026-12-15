"""The Sunday mail (Diede, 2026-11-20): which favorites close in the coming week, where and when to pick them
up, and whether the bot works. Nothing about the best lots (their price still rises) or profit (that's in the
app). Sent by the Sunday run of the daily Bot check (scanner/health.py), only by email (MAIL_TO).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote_plus

from .favorites import closing_between
from .telegram import attr, esc
from .util import AMS, fmt_eur, from_iso

DAYS = ["ma", "di", "wo", "do", "vr", "za", "zo"]
MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


def nl_time(t: datetime) -> str:
    t = t.astimezone(AMS)
    return f"{DAYS[t.weekday()]} {t.day} {MONTHS[t.month - 1]} {t:%H:%M}"


def is_sunday(now: datetime) -> bool:
    return now.astimezone(AMS).weekday() == 6


def _place(fav: dict, lot: dict) -> str:
    return (lot.get("pickup") or fav.get("pickup") or lot.get("location") or "").strip()


def _groups(favs: list[dict], lots_by_key: dict[str, dict], now: datetime) -> list[tuple[str, list]]:
    """Favorites closing in the coming 7 days per pickup address; the address whose first lot closes first comes first."""
    groups: dict[str, list] = {}
    for f, c in closing_between(favs, lots_by_key, now, now + timedelta(days=7)):
        lot = lots_by_key.get(f["key"]) or {}
        groups.setdefault(_place(f, lot).lower() or "?", []).append((f, c, lot))
    return [(_place(items[0][0], items[0][2]), items) for _, items in sorted(groups.items(), key=lambda g: g[1][0][1])]


def _coords(place: str, geo: dict | None) -> tuple[float, float] | None:
    e = (geo or {}).get(place) if place else None
    if isinstance(e, dict) and isinstance(e.get("lat"), (int, float)) and isinstance(e.get("lon"), (int, float)):
        return e["lat"], e["lon"]
    return None


def map_points(favs: list[dict], lots_by_key: dict[str, dict], now: datetime, geo: dict | None) -> list[tuple[float, float]]:
    """Coordinates of the pickup addresses, in the order of their numbers in the mail."""
    return [xy for place, _ in _groups(favs, lots_by_key, now) if (xy := _coords(place, geo))]


CLOTHES_ITEMS = ("Clothing", "Suit / formalwear", "Outdoor jacket")  # the dashboard's 👕 Clothing tab


def clothing_auctions(lots_by_key: dict[str, dict], now: datetime) -> list[tuple[str, list[dict], datetime]]:
    """Auctions with clothing lots that close in the coming 7 days (Diede, 2026-12-03), most lots first:
    (auction name, its clothing lots, first closing time)."""
    groups: dict[str, list] = {}
    for lot in lots_by_key.values():
        if lot.get("item") not in CLOTHES_ITEMS:
            continue
        c = from_iso(lot.get("closes"))
        if not c or not now <= c <= now + timedelta(days=7):
            continue
        groups.setdefault(f"{lot.get('siteName') or lot.get('site') or ''} · {lot.get('auction') or '?'}", []).append((c, lot))
    out = [(name, [lot for _, lot in sorted(items, key=lambda x: x[0])], min(c for c, _ in items))
           for name, items in groups.items()]
    return sorted(out, key=lambda g: (-len(g[1]), g[2]))


def outside_top(picks: list[dict], now: datetime, n: int = 5) -> list[dict]:
    """Claude's picks outside the watchlist (scanner/outside.py) that close in the coming 7 days, highest guessed
    resale value first."""
    out = []
    for p in picks or []:
        c = from_iso(p.get("closes"))
        if isinstance(p, dict) and c and now <= c <= now + timedelta(days=7):
            out.append((c, p))
    out.sort(key=lambda x: (-(x[1].get("resale") or 0), x[0]))
    return [p for _, p in out[:n]]


def webshop_lines(state: dict | None, now: datetime) -> list[str]:
    """The webshop deals trial (Diede, 15 Dec 2026): deals of the past 7 days with room to resell."""
    if not state:
        return []
    from .webshop_deals import summary
    s = summary(state, now - timedelta(days=7))
    if not s["total"]:
        return []
    hits = s["hits"]
    lines = [f"🛒 <b>Proef webshop-deals: {len(hits)} hit{'s' if len(hits) != 1 else ''} van {s['total']} deals deze week</b>"]
    for d in hits[:8]:
        lines.append(f'• <a href="{attr(d.get("url") or "")}">{esc(d["title"][:80])}</a>\n'
                     f"   {fmt_eur(d['price'])} bij {esc(d.get('shop') or '?')} · Marktplaats {fmt_eur(d['median'])} "
                     f"({d['count']}x{', ruw' if d.get('rough') else ''}) · winst ±{fmt_eur(d['profit'])}")
    c = s["counts"]
    lines.append(f"Vergeleken: {s['compared']} · geen typenummer: {c.get('geen typenummer', 0)} · "
                 f"te weinig op Marktplaats: {c.get('te weinig op Marktplaats', 0)} · te weinig marge: {c.get('te weinig marge', 0)}")
    lines += ["Winst = 85% van de Marktplaats-mediaan min de dealprijs, zonder verzending en tijd. "
                 "'ruw' = geen typenummer, vergeleken op merk en productwoorden: check zelf of het hetzelfde is.", ""]
    return lines


def message(favs: list[dict], lots_by_key: dict[str, dict], problems: list[str], now: datetime,
            url: str | None = None, geo: dict | None = None, with_map: bool = False,
            outside: list[dict] | None = None, webshop: dict | None = None) -> str:
    """geo: the scan's address cache (address -> {"lat", "lon"}); addresses found there get a number that
    matches their pin on the map (with_map: the image is attached to the mail as cid:map)."""
    groups = _groups(favs, lots_by_key, now)
    n = sum(len(items) for _, items in groups)
    head = (f"🗓 <b>Weekoverzicht veilingbot: {n} favoriet{'en' if n != 1 else ''} "
            f"sluit{'en' if n != 1 else ''} deze week</b>")
    lines = [head, ""]
    if with_map:
        lines += ['<img src="cid:map" alt="Kaart met de ophaaladressen" width="640" '
                  'style="max-width:100%;height:auto;border-radius:6px">', ""]

    pin = 0
    for place, items in groups:
        f0, _, lot0 = items[0]
        trip = lot0.get("trip") or {}
        km = f" · {trip['km']:.0f} km" if isinstance(trip.get("km"), (int, float)) else ""
        count = f" · {len(items)} kavels" if len(items) > 1 else ""
        label = "📍"
        if _coords(place, geo):
            pin += 1
            label = f"📍 {pin}."
        if place:
            maps = "https://www.google.com/maps/search/?api=1&query=" + quote_plus(place)
            name = f'<a href="{attr(maps)}"><b>{esc(place)}</b></a>'
        else:
            name = "<b>Ophaaladres nog onbekend</b>"
        lines.append(f"{label} {name}{km}{count}")
        when = next((x[2].get("pickupWhen") or x[0].get("pickupWhen") for x in items
                     if x[2].get("pickupWhen") or x[0].get("pickupWhen")), None)
        lines.append(f"🚚 Ophalen: {esc(when)}" if when else "🚚 Ophalen: staat nog niet bij de veiling")
        for f, c, lot in items:
            max_bid = lot.get("maxBid", f.get("maxBid"))
            bits = [f"sluit {nl_time(c)}"]
            if max_bid is not None:
                bits.append(f"je max bod {fmt_eur(max_bid)}")
            lines.append(f'• <a href="{attr(f["url"])}">{esc(f["title"][:80])}</a>\n   ' + " · ".join(bits))
        lines.append("")
    if not groups:
        lines += ["Er sluiten deze week geen favorieten.", ""]

    clothes = clothing_auctions(lots_by_key, now)
    if clothes:
        n = sum(len(g[1]) for g in clothes)
        lines.append(f"👕 <b>Kleding: {n} kavel{'s' if n != 1 else ''} in {len(clothes)} veiling{'en' if len(clothes) != 1 else ''} "
                     f"sluit{'en' if n != 1 else ''} deze week</b>")
        for name, items, first in clothes[:8]:
            example = items[0]
            more = f" (+{len(items) - 1})" if len(items) > 1 else ""
            lines.append(f"• {esc(name[:90])}: {len(items)} kavel{'s' if len(items) != 1 else ''}, eerste sluit {nl_time(first)}\n"
                         f'   bv. <a href="{attr(example.get("url") or "")}">{esc((example.get("title") or "")[:70])}</a>{more}')
        if len(clothes) > 8:
            lines.append(f"• en nog {len(clothes) - 8} veiling{'en' if len(clothes) - 8 != 1 else ''}")
        lines += ["Alles staat in de tab 👕 Clothing. Interesse in een kavel? Vraag Claude om een Vinted-check.", ""]

    picks = outside_top(outside or [], now)
    if picks:
        lines.append("🔎 <b>Buiten je watchlist: Claude's top 5 van deze week</b>")
        for p in picks:
            bits = [f"sluit {nl_time(from_iso(p['closes']))}"]
            if p.get("bid") is not None:
                bits.append(f"bod nu {fmt_eur(p['bid'])}")
            if p.get("resale"):
                bits.append(f"Claude schat ±{fmt_eur(p['resale'])}")
            trip = p.get("trip") or {}
            if isinstance(trip.get("minutes"), (int, float)):
                bits.append(f"{trip['minutes']:.0f} min rijden")
            lines.append(f'• <a href="{attr(p.get("url") or "")}">{esc((p.get("title") or "")[:80])}</a>\n   '
                         + " · ".join(bits) + (f"\n   {esc(p['why'][:140])}" if p.get("why") else ""))
        lines += ["Claude's bedrag is een schatting op basis van de titel, geen Marktplaats-prijs. "
                  "Alles staat ingeklapt onder de kavellijst op het dashboard.", ""]

    lines += webshop_lines(webshop, now)

    if problems:
        lines.append(f"🩺 <b>Bot check: {len(problems)} ding{'en' if len(problems) != 1 else ''} werkt niet</b>")
        lines += [f"• {esc(p)}" for p in problems]
        lines.append("Vraag Claude in het project om ernaar te kijken.")
    else:
        lines.append("🩺 <b>Bot check:</b> alles werkt ✅")
    if url:
        lines += ["", f'📊 <a href="{attr(url)}">Dashboard</a>']
    return "\n".join(lines)
