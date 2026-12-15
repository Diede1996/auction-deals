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


SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.ibood.com/nl/s-nl/o/makita-dlx4195jx1-lxt-18v-combiset/11251314</loc><lastmod>2026-12-15</lastmod></url>
<url><loc>https://www.ibood.com/nl/s-nl/o/oud/1</loc><lastmod>2026-09-26</lastmod></url>
<url><loc>https://www.ibood.com/be/s-be/o/belgisch/2</loc><lastmod>2026-12-15</lastmod></url>
</urlset>"""

PAGE = """<html><head><meta property="og:title" content="iBOOD | Makita">
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Product",
"name":"Makita DLX4195JX1 LXT 18V combiset","offers":{"@type":"Offer","price":"399.95","priceCurrency":"EUR"}}]}</script>
</head></html>"""


def test_ibood():
    urls = w.ibood_urls(SITEMAP, NOW)
    assert urls == ["https://www.ibood.com/nl/s-nl/o/makita-dlx4195jx1-lxt-18v-combiset/11251314"]
    d = w.ibood_deal(urls[0], PAGE)
    assert d["title"] == "Makita DLX4195JX1 LXT 18V combiset" and d["price"] == 399.95 and d["shop"] == "iBOOD"
    pages = {w.IBOOD_SITEMAP: SITEMAP, urls[0]: PAGE}
    deals = w.ibood_deals(lambda u: pages[u], set(), NOW)
    assert len(deals) == 1
    assert w.ibood_deals(lambda u: pages[u], {urls[0]}, NOW) == []


MAIL = """<html><body><table>
<tr><td><a href="https://click.ibood.com/x1"><img src="a.jpg" alt="Makita DHP484Z accu klopboormachine"></a>
<p>Adviesprijs € 129,95</p><p>Nu € 79,95</p><p>Verzendkosten € 5,95</p></td></tr>
<tr><td><a href="https://click.ibood.com/x2">Bekijk alle deals</a></td></tr>
<tr><td><a href="https://click.ibood.com/x3">Philips Hue White Ambiance starterkit E27</a> <b>€ 89,-</b></td></tr>
</table></body></html>"""


class FakeMailbox:
    def __init__(self, msgs):
        self.msgs = msgs

    def messages(self, since, limit=60):
        return self.msgs


REAL_MAIL = """<table><tr><td><a href="https://u1.ct.sendgrid.net/x"><img alt="Product Image"></a></td>
<td><a href="https://u1.ct.sendgrid.net/y">Bissell CrossWave Hydroscrub Select Stofzuiger met Dweilfunctie 4284N</a>
<p>Adviesprijs 399,00</p><p>55%</p><p>Nu! 179,00</p></td></tr>
<tr><td><a href="https://u1.ct.sendgrid.net/z">Apple iPhone 18 Pro 1 TB</a> Adviesprijs 2.229,00 10% Nu! 1.999,00</td></tr>
<tr><td><a href="mailto:ibood@mail.ibood.com">ibood@mail.ibood.com</a></td></tr></table>"""


def test_ibood_real_mail_layout():
    deals = w.ibood_mail_deals(REAL_MAIL, NOW)
    assert [(d["title"][:7], d["price"]) for d in deals] == [("Bissell", 179.0), ("Apple i", 1999.0)]


def test_ibood_mail():
    deals = w.ibood_mail_deals(MAIL, NOW)
    assert [(d["title"], d["price"]) for d in deals] == [("Makita DHP484Z accu klopboormachine", 79.95),
                                                         ("Philips Hue White Ambiance starterkit E27", 89.0)]
    from email.message import EmailMessage
    ib, other = EmailMessage(), EmailMessage()
    ib["From"], other["From"] = "iBOOD <deals@ibood.com>", "Troostwijk <info@troostwijk.com>"
    ib.set_content(MAIL, subtype="html")
    other.set_content(MAIL, subtype="html")
    assert len(w.ibood_mail(FakeMailbox([ib, other]), NOW)) == 2
    state = w.run(lambda url: FEED, {}, NOW, FakeFinder(200), mailbox=FakeMailbox([ib]))
    assert any(d["feed"] == "ibood-mail" and d["status"] == "hit" for d in state["deals"])


VV_MAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.vakantieveilingen.nl/veilingen/producten/elektronica/ooqe-pro-hx9-koptelefoon-korting</loc></url>
<url><loc>https://www.vakantieveilingen.nl/veilingen/vakanties/stedentrips/retourvlucht-korting</loc></url>
</urlset>"""
VV_PAGE = """<html><head><meta property="og:title" content="OOQE PRO HX9 koptelefoon | VakantieVeilingen"></head>
<body><h1>OOQE PRO HX9 koptelefoon</h1><div>Koop hem direct</div><div>€ 36,94</div><p>incl. veilingkosten</p></body></html>"""


def test_vakantieveilingen():
    urls = w.vv_urls(VV_MAP)
    assert urls == ["https://www.vakantieveilingen.nl/veilingen/producten/elektronica/ooqe-pro-hx9-koptelefoon-korting"]
    d = w.vv_deal(urls[0], VV_PAGE)
    assert d["title"] == "OOQE PRO HX9 koptelefoon" and d["price"] == 36.94
    pages = {w.VV_SITEMAP: VV_MAP, urls[0]: VV_PAGE}
    assert len(w.vv_deals(lambda u: pages[u], set())) == 1
