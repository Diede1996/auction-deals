import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

from scanner import outside, weekly_mail
from scanner.models import Lot, WatchItem

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
CFG = {"min_resale": 300, "max_bid": 1000, "max_minutes": 120, "confidence": ["middel", "hoog"]}


class Client:
    """Answers each batch with picks by title word; counts the calls."""
    def __init__(self, picks):
        self.picks, self.calls = picks, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        lines = kw["messages"][0]["content"].split("\n")
        found = []
        for line in lines:
            i, rest = line.split(". ", 1)
            for word, pick in self.picks.items():
                if word in rest:
                    found.append({"i": int(i), **pick})
        return NS(stop_reason="end_turn", content=[NS(type="text", text=json.dumps({"flagged": found}))],
                  usage=NS(input_tokens=10, output_tokens=5))


def lot(i, title, bid=50, days=3, site="onlineveilingmeester"):
    return Lot(site=site, lot_id=str(i), title=title, url=f"https://x/{i}", current_bid=bid,
               closes_at=NOW + timedelta(days=days), auction_title="Faillissement X", location="Oss")


PICKS = {
    "QWIC": {"what": "e-bike QWIC 2023", "resale": 1100, "why": "Recente e-bike.", "confidence": "middel"},
    "Rolex": {"what": "Rolex horloge", "resale": 7000, "why": "Rolex.", "confidence": "hoog"},
    "Muuto": {"what": "lamp", "resale": 120, "why": "Te weinig.", "confidence": "middel"},
    "Gubi": {"what": "lampen", "resale": 400, "why": "Gok.", "confidence": "laag"},
}


def test_screen_asks_once_per_lot_and_keeps_no_titles_in_state():
    state = {}
    lots = [lot(1, "E-Bike, QWIC, MN7, 2023"), lot(2, "Bureaustoel"), lot(3, "Kantoorkast")]
    client = Client(PICKS)
    picks, stats = outside.screen(lots, state, NOW, client, batch=2)
    assert [p["key"] for p in picks] == ["onlineveilingmeester:1"] and stats["asked"] == 3 and len(client.calls) == 2
    assert "QWIC" not in json.dumps(state["outside_seen"]) and "onlineveilingmeester:1" not in json.dumps(state)
    again, stats = outside.screen(lots, state, NOW + timedelta(hours=20), client)
    assert again == [] and stats["asked"] == 0 and len(client.calls) == 2
    outside.screen([], state, NOW + timedelta(days=5), client)  # closed: forgotten
    assert state["outside_seen"] == {}


def test_failed_batch_is_asked_again():
    class Broken:
        messages = None

        def __init__(self):
            self.messages = self

        def create(self, **kw):
            raise RuntimeError("down")
    state = {}
    picks, stats = outside.screen([lot(1, "E-Bike, QWIC")], state, NOW, Broken())
    assert picks == [] and stats["failed"] == 1 and state["outside_seen"] == {}


def test_run_filters_and_updates_bids():
    state = {}
    lots = [lot(1, "E-Bike, QWIC, MN7, 2023", bid=150), lot(2, "Rolex Datejust", bid=500),
            lot(3, "Muuto hanglamp"), lot(4, "2x Gubi lamp")]
    shown = outside.run(lots, state, NOW, Client(PICKS), CFG)
    assert [p["title"] for p in shown] == ["E-Bike, QWIC, MN7, 2023"]  # Rolex: watch; Muuto: <300; Gubi: laag
    assert shown[0]["item"] == outside.ITEM and shown[0]["resale"] == 1100 and "marktplaats" in shown[0]["search"]
    # next scan: the bid went up past max_bid -> hidden, but still kept
    lots[0].current_bid = 1200
    shown = outside.run(lots, state, NOW + timedelta(hours=20), Client(PICKS), CFG)
    assert shown == [] and len(state["outside_picks"]) == 1
    # closed -> dropped
    outside.run([], state, NOW + timedelta(days=4), Client(PICKS), CFG)
    assert state["outside_picks"] == []


def test_pick_now_on_the_watchlist_is_dropped():
    state = {}
    outside.run([lot(1, "E-Bike, QWIC, MN7, 2023")], state, NOW, Client(PICKS), CFG)
    item = WatchItem.from_dict({"name": "E-bike", "keywords": ["e-bike"]})
    assert outside.run([], state, NOW, Client(PICKS), CFG, items=[item]) == []


def test_far_pickups_are_hidden():
    pick = {"confidence": "middel", "resale": 500, "bid": 10, "title": "Bambu P1S", "what": "3D-printer",
            "trip": {"km": 200, "minutes": 150}}
    assert not outside.keep(pick, CFG)
    pick["trip"] = {"km": 60, "minutes": 50}
    assert outside.keep(pick, CFG)
    pick["trip"] = None  # pickup not found on the map: shown
    assert outside.keep(pick, CFG)


def test_exclude_words():
    for t in ["Gouden ring 18k", "Schoudertas, Chanel", "IWC Portugieser", "Ketting Marco Bicego", "TAG Heuer Aquaracer"]:
        assert outside.EXCLUDE.search(t), t
    for t in ["Hanglamp Gubi", "E-Bike QWIC", "Bambu lab P1S", "Leica Rugby 840", "Bureaustoel Herman Miller"]:
        assert not outside.EXCLUDE.search(t), t


def test_sunday_mail_lists_top_picks():
    picks = [{"title": f"Lot {i}", "url": f"https://x/{i}", "closes": (NOW + timedelta(days=2)).isoformat(),
              "bid": 20, "resale": 300 + i * 100, "why": "Reden.", "trip": {"minutes": 40}} for i in range(7)]
    picks.append({"title": "Later", "url": "https://x/l", "closes": (NOW + timedelta(days=10)).isoformat(), "resale": 9999})
    top = weekly_mail.outside_top(picks, NOW)
    assert [p["title"] for p in top] == ["Lot 6", "Lot 5", "Lot 4", "Lot 3", "Lot 2"]
    text = weekly_mail.message([], {}, [], NOW, outside=picks)
    assert "Buiten je watchlist" in text and "Lot 6" in text and "Later" not in text and "40 min rijden" in text
    assert "Buiten je watchlist" not in weekly_mail.message([], {}, [], NOW)
