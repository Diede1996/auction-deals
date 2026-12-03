"""Clothing (Diede, 2026-12-03): an unpriced, always-shown Clothing item last on the watchlist, expensive coats
priced on Outdoor jacket, and a clothing section in the Sunday mail."""
from datetime import datetime, timedelta, timezone

import yaml

from scanner import weekly_mail
from scanner.matching import matches
from scanner.models import WatchItem

ITEMS = [WatchItem.from_dict(i) for i in yaml.safe_load(open("watchlist.yml"))["items"]]


def item_of(title):
    return next((i for i in ITEMS if matches(i, title)), None)


def test_clothing_is_last_unpriced_and_always_shown():
    c = ITEMS[-1]
    assert c.name == "Clothing" and not c.price_check and c.always_show


def test_clothing_titles():
    for t in ["Partij dameskleding", "15x Jeans G-Star", "Nike Air Max sneakers maat 43", "Rokken 12 stuks",
              "Tommy Hilfiger trui", "Dr. Martens laarzen 1460"]:
        assert item_of(t).name == "Clothing", t
    for t in ["Kledingrek verrijdbaar", "Werkkleding partij", "Jackplug kabel 10x", "Volkswagen Polo",
              "Veiligheidsschoenen S3", "Broekriem leer", "Mantelbuis 110 mm", "Adidas voetbal"]:
        assert item_of(t) is None, t


def test_suits_and_coats_keep_their_price():
    assert item_of("HUGO colbert Arti grijs 48").name == "Suit / formalwear"
    for t, price in [("Max Mara mantel camel maat 40", 140), ("Burberry trenchcoat", 125),
                     ("Moncler jas heren maat L", 130), ("Parajumpers Gobi bodywarmer", 175),
                     ("Stone Island overshirt", 199)]:
        it = item_of(t)
        assert it.name == "Outdoor jacket" and it.table_price(t) == price, t


def test_sunday_mail_lists_clothing_auctions():
    now = datetime(2026, 12, 6, 18, tzinfo=timezone.utc)
    soon = (now + timedelta(days=2)).isoformat()
    lots = {
        "a": {"key": "a", "item": "Clothing", "auction": "Kledijveiling diverse merken", "siteName": "Openbare Verkopen",
              "title": "Partij jeans", "url": "https://x/a", "closes": soon},
        "b": {"key": "b", "item": "Suit / formalwear", "auction": "Kledijveiling diverse merken",
              "siteName": "Openbare Verkopen", "title": "20x kostuumvesten", "url": "https://x/b", "closes": soon},
        "c": {"key": "c", "item": "Clothing", "auction": "Later", "title": "Jurk", "url": "https://x/c",
              "closes": (now + timedelta(days=9)).isoformat()},
        "d": {"key": "d", "item": "Monitor", "auction": "IT", "title": "Dell", "url": "https://x/d", "closes": soon},
    }
    groups = weekly_mail.clothing_auctions(lots, now)
    assert [(g[0], len(g[1])) for g in groups] == [("Openbare Verkopen · Kledijveiling diverse merken", 2)]
    text = weekly_mail.message([], lots, [], now)
    assert "👕 <b>Kleding: 2 kavels in 1 veiling sluiten deze week</b>" in text
    assert "Vinted-check" in text
    assert "Kleding" not in weekly_mail.message([], {"d": lots["d"]}, [], now)
