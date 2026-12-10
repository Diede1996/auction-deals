"""Bids on Marktplaats listings as a price sign (Diede, 10 Dec 2026)."""
import json
from datetime import datetime, timezone

from scanner import advice, advice_ai, bids

NOW = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)
PAGE = ('<script>window.__CONFIG__ = {"listing":{"itemId":"m2474547081","adType":"RegularFree","bidsInfo":'
        '{"isBiddingEnabled":true,"isRemovingBidEnabled":false,"currentMinimumBid":69900,"bids":[{"id":1,"value":69900,'
        '"date":"2026-12-08T11:47:29Z","user":{"id":5,"nickname":"Danil"}},{"id":2,"value":60000,"date":"2026-12-07T10:00:00Z",'
        '"user":{"id":6,"nickname":"X"}}]},"priceInfo":{"priceCents":74900,"priceType":"MIN_BID"}}}</script>')
OLD = PAGE.replace("2026-12-08", "2026-09-01").replace("2026-12-07", "2026-09-01")
EMPTY = PAGE.split('"bids":[')[0] + '"bids":[]},"priceInfo":{}}}'
URL = "https://www.marktplaats.nl/v/computers-en-software/apple-macbooks/m{}-macbook"


def test_bids_from_page():
    got = bids.bids_from_page(PAGE)
    assert got[0] == {"value": 699.0, "date": "2026-12-08T11:47:29Z"} and len(got) == 2
    assert bids.top_bid(got, NOW) == 699.0
    assert bids.top_bid(bids.bids_from_page(OLD), NOW) is None  # older than 30 days
    assert bids.bids_from_page(EMPTY) == [] and bids.bids_from_page("<html>") is None


def test_bid_price_is_median_of_top_bids_plus_a_little():
    assert bids.bid_price([{"top": 699}, {"top": None}, {"top": 820}]) == round(759.5 * 1.05, 2)
    assert bids.bid_price([{"top": None}]) is None


def test_bids_only_lower_the_max_bid():
    lot = {"premium": 0.18, "vat": 0.21, "fixed": 0, "units": 1, "itemMinMargin": 0.15, "itemMinProfit": 50}
    s = {"resale_factor": 0.9, "min_lot_profit": 40}
    plain = advice.max_bid(lot, s, 862)
    assert advice.max_bid(lot, s, 862, 734) < plain
    assert advice.max_bid(lot, s, 862, 2000) == plain  # bids above the asking prices don't raise it


class FakeResp:
    def __init__(self, text):
        self.text = text


class FakeHttp:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url):
        self.asked.append(url)
        return FakeResp(self.pages[url])


def test_add_bids_lowers_a_lots_max_bid(tmp_path):
    urls = [URL.format(i) for i in range(3)]
    listings = [{"url": u, "price": p, "kind": "bid"} for u, p in zip(urls, (749, 849, 949))]
    lot = {"key": "t:1", "title": "MacBook", "premium": 0.18, "vat": 0.21, "fixed": 0, "units": 1, "nextBid": 380,
           "itemMinMargin": 0.15, "itemMinProfit": 50, "closes": "2026-12-10T13:07:00+00:00",
           "mp": {"listings": listings}}
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "lots.json").write_text(json.dumps({"settings": {"resale_factor": 0.9}, "lots": [lot]}))
    res = {"lots": {"t:1": {"label": "kopen", "verdict": "kopen", "price": 862.0, "maxBid": 472,
                            "kept": urls, "closes": lot["closes"]}}}
    http = FakeHttp({urls[0]: PAGE, urls[1]: EMPTY, urls[2]: EMPTY})
    pages = advice_ai.add_bids(tmp_path, None, res, NOW, http)
    a = res["lots"]["t:1"]
    assert pages == 3 and a["bidPrice"] == round(699 * 1.05, 2) and a["bidsRead"] == 3
    assert a["maxBid"] < 472 and a["label"] == "kopen"
    # the next run reuses them
    http2 = FakeHttp({})
    assert advice_ai.add_bids(tmp_path, None, res, NOW, http2) == 0 and not http2.asked
