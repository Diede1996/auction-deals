from datetime import datetime, timezone

from scanner import webshop_deals as w
from scanner.marktplaats import PriceEstimate
from scanner.weekly_mail import webshop_lines

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:pepper="http://www.pepper.com/rss" xmlns:media="http://search.yahoo.com/mrss/">
<channel><title>Pepper</title>
<item><title>121° - Braun MultiQuick 9 MQ9135XI staafmixerset</title>
<pepper:merchant name="Braun" price="€43,75"/>
<category>Huishouden</category>
<link>https://nl.pepper.com/aanbiedingen/braun-1?utm_source=rss</link>
<guid>https://nl.pepper.com/aanbiedingen/braun-1</guid>
<pubDate>Tue, 15 Dec 2026 08:16:31 +0100</pubDate></item>
<item><title>80° - Anker SOLIX Solarbank Max AC</title>
<pepper:merchant name="Solago" price="€1.305,62"/>
<guid>https://nl.pepper.com/aanbiedingen/anker-2</guid></item>
<item><title>50° - Spotify Premium 3 maanden gratis</title>
<guid>https://nl.pepper.com/aanbiedingen/spotify-3</guid></item>
</channel></rss>"""

NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


def test_price_of():
    assert w.price_of("€17,19") == 17.19
    assert w.price_of("€1.305,62") == 1305.62
    assert w.price_of("€ 199") == 199
    assert w.price_of(None) is None


def test_parse_feed():
    deals = w.parse_feed(FEED)
    assert [d["title"] for d in deals] == ["Braun MultiQuick 9 MQ9135XI staafmixerset", "Anker SOLIX Solarbank Max AC",
                                           "Spotify Premium 3 maanden gratis"]
    assert deals[0]["price"] == 43.75 and deals[0]["shop"] == "Braun"
    assert deals[0]["url"] == "https://nl.pepper.com/aanbiedingen/braun-1"
    assert deals[1]["price"] == 1305.62 and deals[2]["price"] is None


def test_plan_exact_or_rough():
    p = w.plan("Braun MultiQuick 9 MQ9135XI staafmixerset")
    assert p and p.kind == "exact" and all(r.new_ok for r in p.rules)
    rough = w.plan("Bose QuietComfort hoofdtelefoon (2e gen.), Zwart, voor €240,95 bij Amazon")
    assert rough and rough.kind == "general" and "240" not in rough.searches[0]
    assert w.clean_title("[Amazon BE] Anker powerbank voor €69,99") == "Anker powerbank"
    tab = w.plan("Samsung Galaxy Tab A11+ 128GB (grijs) - na cashback")
    assert tab is None or "tab" in tab.searches[0]
    lego = w.plan("LEGO Editions Voetbal 43019")
    assert lego and lego.searches == ["lego 43019"]


class FakeFinder:
    lookups = 0

    def __init__(self, median):
        self.median = median

    def for_plan(self, item, plan, lookup=True, prefix=""):
        self.lookups += 1
        if self.median is None:
            return None
        return PriceEstimate(median=self.median, low=self.median, high=self.median, count=5, query=plan.searches[0],
                             search=plan.searches[0])


def test_run_and_summary():
    state = w.run(lambda url: FEED, {}, NOW, FakeFinder(100))
    by = {d["title"][:5]: d for d in state["deals"]}
    assert by["Braun"]["status"] == "hit" and by["Braun"]["profit"] == 41.25  # 85 - 43,75
    assert by["Anker"]["status"] == "te weinig marge" and by["Anker"]["rough"]  # no type number: rough comparison
    assert by["Spoti"]["status"] == "goedkoop"
    s = w.summary(state)
    assert len(s["hits"]) == 1 and s["compared"] == 2
    # seen deals are not checked again
    finder = FakeFinder(100)
    again = w.run(lambda url: FEED, state, NOW, finder)
    assert finder.lookups == 0 and len(again["deals"]) == 3


def test_low_margin_and_mail():
    state = w.run(lambda url: FEED, {}, NOW, FakeFinder(60))
    braun = next(d for d in state["deals"] if d["title"].startswith("Braun"))
    assert braun["status"] == "te weinig marge"
    assert webshop_lines(None, NOW) == []
    text = "\n".join(webshop_lines(w.run(lambda url: FEED, {}, NOW, FakeFinder(100)), NOW))
    assert "1 hit van 3 deals" in text and "Braun MultiQuick" in text
