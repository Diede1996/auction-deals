import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

from scanner import rough_price

NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
SETTINGS = {"min_lot_profit": 40.0, "min_margin": 0.25, "min_profit": 25.0, "resale_factor": 0.75,
            "selling_costs": 0.0}


class Client:
    """Answers every lot with the same estimate; remembers what it was sent."""
    def __init__(self, answer, fail_with_image=False):
        self.answer, self.calls, self.fail_with_image = answer, [], fail_with_image
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.fail_with_image and any(b.get("type") == "image" for b in kw["messages"][0]["content"]):
            raise RuntimeError("could not process image")
        return NS(stop_reason="end_turn", content=[NS(type="text", text=json.dumps(self.answer))])


ANSWER = {"product": "Stihl GTA 26 accu snoeischaar", "newPrice": 199, "year": 2021, "condition": "gebruikerssporen",
          "low": 120, "high": 160, "confidence": "middel", "reason": "Nieuw €199, 2021, lichte sporen."}


def lot(key, title, bid=40, days=2, **kw):
    return {"key": key, "title": title, "item": "Garden tools", "site": "hnvi", "url": f"https://x/{key}",
            "closes": (NOW + timedelta(days=days)).isoformat(), "bid": bid, "nextBid": bid + 5, "units": 1,
            "premium": 0.19, "vat": 0.21, "fixed": 0, "mp": None, "market": None, "marketSource": None,
            "trip": {"cost": 10}, **kw}


class Http:
    def __init__(self):
        self.urls = []

    def get(self, url, **kw):
        self.urls.append(url)
        return NS(status_code=200, headers={"content-type": "application/octet-stream"}, content=b"\xff\xd8\xff" + b"0" * 50)


def test_asks_once_and_works_out_a_careful_max_bid_from_the_low_end():
    client = Client(ANSWER)
    lots = [lot("a", "Stihl - GTA26 - Accu snoeischaar", image="https://img/a.jpg")]
    out, counts = rough_price.run(lots, {}, {}, SETTINGS, NOW, client, Http())
    e = out["a"]
    assert (e["low"], e["high"], e["confidence"], e["photo"]) == (120, 160, "middel", True)
    # 120 x 0.75 = 90 resale; caps: 90/1.25 = 72 and 90 - 40 = 50 -> 50, minus the €10 drive = 40 all-in,
    # / 1.21 btw / 1.19 opgeld = 27
    assert e["maxBid"] == 27
    assert e["room"] is False  # next bid 45 > 27
    assert counts["asked"] == 1
    img = client.calls[0]["messages"][0]["content"][0]
    assert img["type"] == "image" and img["source"]["media_type"] == "image/jpeg"
    # the next day: no new question, today's bid
    lots[0]["nextBid"] = 20
    again, counts = rough_price.run(lots, {}, out, SETTINGS, NOW, client, Http())
    assert len(client.calls) == 1 and counts["asked"] == 0
    assert again["a"]["room"] is True and again["a"]["nextBid"] == 20


def test_skips_lots_that_have_a_price_or_are_not_for_this():
    lots = [lot("mp", "Makita DHR243", mp={"median": 100}),
            lot("table", "HUGO colbert", marketSource="table"),
            lot("wine", "Bordeaux", item="Wine"),
            lot("suit", "Pak", item="Suit / formalwear"),
            lot("dyson", "Dyson V15", alwaysShow=True),
            lot("claude", "Bosch GBH 2-26"),
            lot("late", "Stihl FS 55", days=9),
            lot("closed", "Stihl FS 56", days=-1),
            lot("ok", "Honda HRB 475")]
    out, _ = rough_price.run(lots, {"claude": {"price": 120}}, {}, SETTINGS, NOW, Client(ANSWER))
    assert set(out) == {"ok"}


def test_photo_refused_falls_back_to_text_and_descriptions_are_used():
    client = Client(ANSWER, fail_with_image=True)
    lots = [lot("a", "Grasmaaier Honda", image="https://img/a.jpg")]
    out, _ = rough_price.run(lots, {}, {}, SETTINGS, NOW, client, Http(), texts={"a": "Type HRB 475 C, 2020"})
    assert out["a"]["photo"] is False
    assert len(client.calls) == 2
    assert "Type HRB 475 C, 2020" in client.calls[1]["messages"][0]["content"][-1]["text"]


def test_bad_answers_are_dropped_and_closed_lots_kept_briefly():
    client = Client({**ANSWER, "low": 0})
    out, counts = rough_price.run([lot("a", "Iets")], {}, {}, SETTINGS, NOW, client)
    assert out == {} and counts["failed"] == 1
    old = {"gone": {"closes": (NOW - timedelta(hours=3)).isoformat(), "low": 1, "high": 2},
           "old": {"closes": (NOW - timedelta(days=5)).isoformat(), "low": 1, "high": 2}}
    out, _ = rough_price.run([], {}, old, SETTINGS, NOW, client)
    assert set(out) == {"gone"}


class SearchClient(Client):
    """Unsure of the new price without a search for titles in `unsure`; with a search: sure, with a link."""
    def __init__(self, answer, unsure=()):
        super().__init__(answer)
        self.unsure = unsure

    def create(self, **kw):
        self.calls.append(kw)
        searched = bool(kw.get("tools"))
        text = kw["messages"][0]["content"][-1]["text"]
        a = dict(self.answer, newPriceSure=searched or not any(u in text for u in self.unsure))
        if searched:
            a["newPriceSource"] = "Coolblue https://www.coolblue.nl/x"
        return NS(stop_reason="end_turn",
                  content=([NS(type="server_tool_use")] if searched else []) +
                          [NS(type="text", text="Ik zoek even."), NS(type="text", text=json.dumps(a))],
                  usage=NS(server_tool_use=NS(web_search_requests=1 if searched else 0)))


def test_own_knowledge_first_search_only_when_unsure_within_budget():
    client = SearchClient(ANSWER, unsure=("Samsung", "Honda", "Stihl"))
    lots = [lot("a", "Samsung S34C652UA", days=1), lot("b", "Samsung S34C652UA", days=1),
            lot("c", "Honda HRB 475", days=2), lot("d", "Stihl FS 55", days=3), lot("e", "Makita DHR243", days=3)]
    out, counts = rough_price.run(lots, {}, {}, SETTINGS, NOW, client, max_search=2)
    assert set(out) == {"a", "b", "c", "d", "e"}  # everyone gets an estimate from Claude's own knowledge
    plain = [c for c in client.calls if not c.get("tools")]
    search = [c for c in client.calls if c.get("tools")]
    assert len(plain) == 4 and len(search) == 2  # identical a/b asked once; Makita known: no search
    assert out["a"]["searched"] and out["b"]["newPriceSource"].startswith("Coolblue") and out["c"]["searched"]
    assert out["d"]["searchWanted"] and not out["d"]["searched"] and not out["e"]["searchWanted"]
    assert counts["searched"] == 2
    # the next run: only d's search, nothing asked again; a new lot with a known title reuses it
    lots.append(lot("f", "Samsung S34C652UA", days=4))
    n = len(client.calls)
    out2, counts = rough_price.run(lots, {}, out, SETTINGS, NOW, client, max_search=2)
    assert len(client.calls) == n + 1 and client.calls[-1].get("tools")
    assert out2["d"]["searched"] and out2["f"]["searched"] and counts["asked"] == 0
    # and after that: nothing at all
    n = len(client.calls)
    rough_price.run(lots, {}, out2, SETTINGS, NOW, client, max_search=2)
    assert len(client.calls) == n


def test_no_search_for_lots_without_a_model():
    client = SearchClient({**ANSWER, "confidence": "laag", "newPrice": None}, unsure=("Grasmaaier",))
    out, counts = rough_price.run([lot("a", "Grasmaaier Honda")], {}, {}, SETTINGS, NOW, client, max_search=5)
    assert not out["a"]["searchWanted"] and len(client.calls) == 1


def test_search_trouble_keeps_the_own_estimate_and_is_not_retried():
    class Picky(SearchClient):
        def create(self, **kw):
            if kw.get("tools"):
                self.calls.append(kw)
                raise RuntimeError("web search is not enabled for this organization")
            return super().create(**kw)
    client = Picky(ANSWER, unsure=("Honda",))
    out, counts = rough_price.run([lot("a", "Honda HRB 475")], {}, {}, SETTINGS, NOW, client, max_search=5)
    assert out["a"]["low"] == 120 and not out["a"]["searched"] and out["a"]["searchTried"]
    n = len(client.calls)
    rough_price.run([lot("a", "Honda HRB 475")], {}, out, SETTINGS, NOW, client, max_search=5)
    assert len(client.calls) == n


def test_a_lot_without_a_type_number_is_never_fairly_sure():
    client = SearchClient(ANSWER)
    out, _ = rough_price.run([lot("a", "Sloophamer HILTI"), lot("b", "Bosch GBH 2-26")], {}, {}, SETTINGS, NOW, client)
    assert out["a"]["confidence"] == "laag" and out["b"]["confidence"] == "middel"
    assert rough_price.has_type_number("iPhone 13 128GB") and not rough_price.has_type_number("Beamer Epson 2021")
