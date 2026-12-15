from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from conftest import FakeHttp, url_has
from fixtures import (HNVI_AUCTION_INFO, HNVI_HOME, OVM_AUCTIONS, OVM_LOT, PJB_AUCTIONS, PV_HOME, PV_INFO,
                      PV_INFO_PAGE, TW_AUCTION_LIST, TW_SEARCH_LOTS, hnvi_item, next_page, pjb_lot, pv_page, pv_row)
from scanner.matching import bankruptcy_matcher
from scanner.sites import hnvi, onlineveilingmeester, plaatsjebod, proveiling, troostwijk
from scanner.sites.base import SiteContext
from scanner.util import AMS

NOW = datetime(2026, 9, 22, 19, 30, tzinfo=timezone.utc)
IS_B = bankruptcy_matcher(["faillissement", "failliet", "faillite", "curator", "bankrupt", "insolvent"])


def ctx(http, **kw):
    return SiteContext(http=http, now=NOW, is_bankruptcy=IS_B, **kw)


class FakeSession:
    """requests.Session for the Troostwijk reader: answers by path, remembers what was asked."""

    def __init__(self, pages):
        self.pages, self.headers, self.asked = pages, {}, []

    def get(self, url, timeout=None):
        path = url.replace("https://www.troostwijkauctions.com", "")
        self.asked.append(path)
        status, body = self.pages.get(path, (404, "not found"))

        class R:
            status_code, text = status, body

            def raise_for_status(self):
                if status >= 400:
                    raise RuntimeError(status)
        return R()


TW_PAGES = {
    "/nl/auctions": (200, next_page({"listData": TW_AUCTION_LIST, "totalSize": 3, "pageSize": 48})),
    "/nl/a/faillissement-fulfilment-magazijn-A1-50096": (200, next_page({"lots": {
        "results": [TW_SEARCH_LOTS[0], {**TW_SEARCH_LOTS[0], "displayId": "A1-50096-5", "title": "Bureaustoel"}],
        "hasNext": True, "pageNumber": 1, "pageSize": 48, "totalSize": 50}})),
    "/nl/a/faillissement-fulfilment-magazijn-A1-50096?page=2": (200, next_page({"lots": {
        "results": [{**TW_SEARCH_LOTS[0], "displayId": "A1-50096-9", "title": "Lenovo ThinkPad T14",
                     "urlSlug": "t14-A1-50096-9", "biddingStatus": "BIDDING_CLOSED"}],
        "hasNext": False, "pageNumber": 2, "pageSize": 48, "totalSize": 50}})),
    "/nl/a/audiovisueel-en-horeca-materiaal-wegens-faillissement-virtulan-bv-A1-49861": (200, next_page({"lots": {
        "results": [], "hasNext": False}})),
}


def test_troostwijk():
    session = FakeSession(TW_PAGES)
    c = ctx(FakeHttp([]), search_terms=["thinkpad"], settings={"countries": ["nl"], "delay_seconds": 0, "window_days": 10})
    lots = troostwijk.fetch_lots(c, session)
    # the Belgian LED auction isn't a bankruptcy and isn't in the Netherlands: never opened; the chair isn't on
    # the watchlist and the closed T14 is over
    assert not any("search" in p or "countries=" in p for p in session.asked)
    assert not any("led-binnen" in p for p in session.asked)
    assert session.headers["User-Agent"].startswith("auction-deals personal bot")
    assert len(lots) == 1
    lot = lots[0]
    assert lot.lot_id == "A1-50096-100091"
    assert lot.current_bid == 100.0 and lot.bids == 2
    assert lot.auction_title == "Faillissement fulfilment magazijn"
    assert lot.url == "https://www.troostwijkauctions.com/nl/l/lenovo-thinkpad-t580-i5-8gb-256gb-15-3%22-laptop-A1-50096-100091"
    assert lot.closes_at == datetime.fromtimestamp(1790772000, tz=timezone.utc)
    assert lot.location == "Purmerend"
    # a second scan within reread_hours reuses what it read: only the auction list again
    session.asked.clear()
    assert [l.lot_id for l in troostwijk.fetch_lots(c, session)] == ["A1-50096-100091"]
    assert session.asked == ["/nl/auctions"]


def test_troostwijk_stops_when_refused():
    import pytest
    from scanner.http import BlockedError
    session = FakeSession({"/nl/auctions": (403, "Forbidden")})
    with pytest.raises(BlockedError):
        troostwijk.fetch_lots(ctx(FakeHttp([]), search_terms=["thinkpad"], settings={"delay_seconds": 0}), session)
    assert session.asked == ["/nl/auctions"]


def test_proveiling_home_and_lots():
    auctions = {a.auction_id: a for a in proveiling.parse_home(PV_HOME)}
    assert set(auctions) == {"15732", "15724", "15725"}
    assert auctions["15725"].kind == "Executie veiling"
    assert auctions["15732"].kind == "Executie veiling"  # label found on a later duplicate link
    assert auctions["15725"].url.endswith("/AuctionGroup.aspx")
    assert proveiling.parse_closing(PV_INFO) == datetime(2026, 9, 28, 20, 0, tzinfo=AMS)
    assert proveiling.parse_closing(PV_INFO_PAGE) == datetime(2026, 9, 28, 20, 0, tzinfo=AMS)
    assert proveiling.parse_pickup(PV_INFO) == (None, None)  # no pickup details on the page: nothing made up

    pages = {
        "1": pv_page([pv_row(3285247, "Royal Pelletkachel ILENA AIR 60", "110,00", "50,00", "6 dagen", 10),
                      pv_row(3285237, "PROBAT koffiebrander", "0,00", "20,00", "morgen vanaf 20:25", 0)]),
        "2": pv_page([pv_row(3270500, "Magnetron", "12,00", "10,00", "6 dagen")]),
        "3": pv_page([pv_row(3270501, "Gram horeca koelkast", "1.110,00", "100,00", "6 dagen")]),
    }

    def post(m, u, kw):
        data = kw["data"]
        assert data["__EVENTTARGET"] == proveiling.PAGER_TARGET
        assert data["__VIEWSTATE"] == "abc123"
        return pages[data["__EVENTARGUMENT"]]

    http = FakeHttp([
        (lambda m, u, kw: m == "GET" and u == "https://www.proveiling.nl/", PV_HOME),
        (url_has("AuctionGroup.aspx"), PV_INFO_PAGE),
        (url_has("/Alle-kavels/", method="GET"), pages["1"]),
        (url_has("/Alle-kavels/", method="POST"), post),
    ])
    lots = proveiling.fetch_lots(ctx(http))
    # two bankruptcy auctions x 4 lots each (the fake serves the same pages for both)
    assert len(lots) == 8
    by_id = {l.lot_id: l for l in lots}
    pellet = by_id["3285247"]
    assert pellet.title == "Royal Pelletkachel ILENA AIR 60"
    assert pellet.current_bid == 110.0 and pellet.bids == 10
    assert pellet.closes_at == datetime(2026, 9, 28, 20, 0, tzinfo=AMS)  # "6 dagen" -> auction closing time
    assert pellet.image.startswith("https://img.proveiling.nl/")
    assert pellet.location == "Emmeloord"
    assert pellet.pickup == "Produktieweg 9, 8304AV Emmeloord"  # the "ophaallocatie"
    assert pellet.pickup_when == "Thu 1 Oct, 10:00–12:00"
    assert pellet.condition == "Nieuw"  # "Conditie: Nieuw"; "Conditie: Defect" hides the lot
    probat = by_id["3285237"]
    assert probat.current_bid == 20.0  # no bids yet -> starting bid
    assert probat.closes_at == datetime(2026, 9, 23, 20, 25, tzinfo=AMS)
    assert by_id["3270501"].current_bid == 1110.0
    assert not any("15724" in u for _, u, _ in http.calls)  # non-bankruptcy auction skipped


def test_hnvi():
    items = [hnvi_item(196542, "antieke-wereldbol-met-kompas", "Antieke wereldbol met kompas. Doorsnede 43 cm. Hoogte ca. 80 cm", "60"),
             hnvi_item(196556, "transporter-aanhanger-hapert", "Transporter aanhanger HAPERT Indigo", "1.250")]
    page1 = "".join(items) + '<a href="/online-veiling/x/1880/page:2">2</a>'
    page2 = hnvi_item(196600, "laptop-hp", "Laptop HP EliteBook 840 G5", "85")
    http = FakeHttp([
        (lambda m, u, kw: u == "https://www.hnvi.nl/", HNVI_HOME),
        (url_has("/page:2"), page2),
        (url_has("/page:"), ""),
        (url_has("/online-veiling/"), HNVI_AUCTION_INFO + page1),
    ])
    auctions = hnvi.parse_home(HNVI_HOME)
    assert [a.auction_id for a in auctions] == ["1877", "1881", "1880"]
    lots = hnvi.fetch_lots(ctx(http))
    assert not any("1881" in u for _, u, _ in http.calls)  # bedrijfsbeëindiging is not a bankruptcy
    globe = next(l for l in lots if l.lot_id == "196542")
    assert globe.title == "Antieke wereldbol met kompas. Doorsnede 43 cm. Hoogte ca. 80 cm"
    assert globe.current_bid == 60.0
    assert globe.closes_at == datetime(2026, 10, 5, 19, 30, tzinfo=AMS)
    assert globe.url == "https://www.hnvi.nl/veiling-kavel/antieke-wereldbol-met-kompas/196542"
    assert next(l for l in lots if l.lot_id == "196556").current_bid == 1250.0
    assert any(l.lot_id == "196600" for l in lots)
    assert globe.pickup == "Jan van Hooffstraat 3, Eindhoven" and globe.pickup_when == "Mon 5 Oct, 08:00–13:00"
    assert globe.location == "Eindhoven"  # town from the homepage
    # a lot page writes it on one line
    assert hnvi.parse_pickup("<p>Adres : Jan van Hooffstraat 3, Eindhoven</p>")[0] == "Jan van Hooffstraat 3, Eindhoven"
    # the site's own address in the page header is not the pickup address
    header = "<header><p>Adres:</p><p>Kraanven 21</p><p>Loon op Zand</p></header>"
    assert hnvi.parse_pickup(header + HNVI_AUCTION_INFO)[0] == "Jan van Hooffstraat 3, Eindhoven"


def test_plaatsjebod():
    slug = "faillissementsveiling-tandartsenpraktijk-nieuwe-steen-bv-te-hoorn"
    http = FakeHttp([
        (url_has("/nl/auctions/"), PJB_AUCTIONS),
        (url_has(f"/nl/lots/auction/{slug}?pagination=100&page=1"),
         pjb_lot(57971, "2-x-tom-vac-stoelen-van-vitra", "2 x Tom Vac stoelen van Vitra", "110")
         + pjb_lot(57972, "apple-imac", "Apple iMac 24 inch M1", "1.050")),
    ])
    lots = plaatsjebod.fetch_lots(ctx(http))
    # car audio auction isn't a bankruptcy, Prefab auction already closed
    assert [l.lot_id for l in lots] == ["57971", "57972"]
    chairs = lots[0]
    assert chairs.title == "2 x Tom Vac stoelen van Vitra"
    assert chairs.current_bid == 110.0 and chairs.bids == 8
    assert chairs.closes_at == datetime(2026, 9, 28, 20, 5, tzinfo=AMS)
    assert chairs.url == "https://www.plaatsjebod.nl/nl/lots/2-x-tom-vac-stoelen-van-vitra"
    assert chairs.image.startswith("https://www.plaatsjebod.nl/media/")
    assert lots[1].current_bid == 1050.0
    assert chairs.pickup == "Nieuwe Steen 25, Hoorn" and chairs.location == "Hoorn"


def test_onlineveilingmeester():
    no_bid = dict(OVM_LOT, id=1898105, hoogsteBod=0, openingsBod=10, volgNummer="7", naam="Fauteuil")
    watch = dict(OVM_LOT, id=1900001, naam="Heren polshorloge Richard Mille RM 61-01", hoogsteBod=50000,
                 volgNummer="1", btwPercentage=0)  # margin scheme
    http = FakeHttp([
        (url_has("/rest/nl/veilingen?"), OVM_AUCTIONS),
        (url_has("/veilingen/9527/kavels?page=1"), {"content": [OVM_LOT, no_bid], "last": True}),
        (url_has("/veilingen/9472/kavels?page=1"), {"content": [watch], "last": True}),
    ])
    lots = {l.lot_id: l for l in onlineveilingmeester.fetch_lots(ctx(http))}
    assert set(lots) == {"1898104", "1898105", "1900001"}
    assert not any("/veilingen/9168/" in u for _, u, _ in http.calls)  # a normal auction is skipped
    bank = lots["1898104"]
    assert bank.title == "3-zits Design bank, Dutch New Design, Lefkas"
    assert bank.current_bid == 76.0 and (bank.premium, bank.vat) == (0.17, 0.21)
    assert bank.url == "https://onlineveilingmeester.nl/nl/veilingen/9527/kavels/6"
    assert bank.image == "https://onlineveilingmeester.nl/images/original/2026-09-08/c13bb75a-3718-4020-ba10-c2de0a6222e1/74084.jpg"
    assert bank.closes_at == datetime(2026, 9, 30, 17, 46, 24, tzinfo=timezone.utc)
    assert lots["1898105"].current_bid == 10.0
    # Domeinen Roerende Zaken lot, margin scheme: 12.1% premium incl. VAT
    drz = lots["1900001"]
    assert drz.url == "https://onlineveilingmeester.nl/nl/veilingen/9472/kavels/1"
    assert (drz.premium, drz.vat) == (0.121, 0.0)
    # pickup ("afgifte") details come with the auction list, coordinates when the site knows them
    assert bank.pickup == "Ottolaan 12, 9207 JR Drachten" and bank.pickup_latlon is None
    assert bank.pickup_when == "Mon 5 Oct, 09:00–15:00" and bank.location == "Drachten"
    assert drz.pickup == "Zuiderweg 21, 3769AB Soesterberg" and drz.pickup_latlon == (52.117204, 5.316177)


def test_onlineveilingmeester_types_are_configurable():
    http = FakeHttp([
        (url_has("/rest/nl/veilingen?"), OVM_AUCTIONS),
        (url_has("/kavels?page=1"), {"content": [OVM_LOT], "last": True}),
    ])
    onlineveilingmeester.fetch_lots(ctx(http, settings={"auction_types": ["FAILLISEMENT"]}))
    assert not any("/veilingen/9472/" in u for _, u, _ in http.calls)  # DRZ switched off


def test_drz_fees_in_the_math():
    from scanner.evaluate import Fees, total_cost
    from scanner.models import Lot
    vat_lot = Lot("onlineveilingmeester", "1", "x", "u", 100.0, None, premium=0.10, vat=0.21)
    margin_lot = Lot("onlineveilingmeester", "2", "x", "u", 100.0, None, premium=0.121, vat=0.0)
    site = Fees(premium=0.17, vat=0.21)
    assert round(total_cost(100, site, vat_lot), 2) == 133.10  # 100 x 1.10 x 1.21
    assert round(total_cost(100, site, margin_lot), 2) == 112.10  # 100 x 1.121


def test_troostwijk_all_auctions():
    pages = dict(TW_PAGES)
    pages["/nl/a/led-binnen-en-buitenverlichting-A1-49452"] = (200, next_page({"lots": {
        "results": [{**TW_SEARCH_LOTS[1], "location": {"city": "Venlo", "countryCode": "nl"}}], "hasNext": False}}))
    session = FakeSession(pages)
    c = ctx(FakeHttp([]), search_terms=["thinkpad"],
            settings={"countries": ["nl", "be"], "delay_seconds": 0, "all_auctions": True, "window_days": 10})
    lots = {l.lot_id: l for l in troostwijk.fetch_lots(c, session)}
    assert set(lots) == {"A1-50096-100091", "A1-49452-77"}
    assert lots["A1-49452-77"].regular and not lots["A1-50096-100091"].regular


def test_troostwijk_only_this_weeks_auctions_and_fresh_bids():
    from datetime import timedelta
    session = FakeSession(TW_PAGES)
    c = ctx(FakeHttp([]), search_terms=["thinkpad"], settings={"countries": ["nl"], "delay_seconds": 0})
    assert troostwijk.fetch_lots(c, session) == []  # closes in 8 days: not this week yet
    assert session.asked == ["/nl/auctions"]
    c.now = NOW + timedelta(days=2)
    assert len(troostwijk.fetch_lots(c, session)) == 1
    session.asked.clear()
    c.now = NOW + timedelta(days=3)  # the next day, still days before closing: the earlier read is kept
    assert len(troostwijk.fetch_lots(c, session)) == 1
    assert session.asked == ["/nl/auctions"]
    c.now = NOW + timedelta(days=7, hours=12)  # closing day: read again for the current bids
    troostwijk.fetch_lots(c, session)
    assert "/nl/a/faillissement-fulfilment-magazijn-A1-50096" in session.asked


def test_troostwijk_new_auctions_before_bid_refresh():
    """Diede (11 Dec 2026): auctions not read yet come before reading known ones again, so lots show days ahead."""
    from datetime import timedelta
    session = FakeSession(TW_PAGES)
    c = ctx(FakeHttp([]), search_terms=["thinkpad"],
            settings={"countries": ["nl"], "delay_seconds": 0, "window_days": 14})
    troostwijk.fetch_lots(c, session)
    fulfilment = "/nl/a/faillissement-fulfilment-magazijn-A1-50096"
    virtulan = "/nl/a/audiovisueel-en-horeca-materiaal-wegens-faillissement-virtulan-bv-A1-49861"
    assert fulfilment in session.asked and virtulan in session.asked
    # a week later the fulfilment auction closes today; with only 1 page for it besides the list, the refresh
    # budget (0 here) keeps it from eating the pages: nothing is read again
    session.asked.clear()
    c.now = NOW + timedelta(days=7, hours=12)
    c.settings["refresh_max_pages"] = 0
    assert [l.lot_id for l in troostwijk.fetch_lots(c, session)] == ["A1-50096-100091"]
    assert session.asked == ["/nl/auctions"]


def test_troostwijk_shows_earlier_reads_when_the_list_is_refused():
    session = FakeSession(TW_PAGES)
    c = ctx(FakeHttp([]), search_terms=["thinkpad"], settings={"countries": ["nl"], "delay_seconds": 0,
                                                                "window_days": 10})
    assert len(troostwijk.fetch_lots(c, session)) == 1
    refused = FakeSession({"/nl/auctions": (403, "Forbidden")})
    lots = troostwijk.fetch_lots(c, refused)
    assert [l.lot_id for l in lots] == ["A1-50096-100091"]
    assert lots[0].auction_title == "Faillissement fulfilment magazijn" and lots[0].location == "Purmerend"
    assert refused.asked == ["/nl/auctions"] and c.cache["refused"]


def test_troostwijk_keeps_what_it_read_when_refused_halfway():
    pages = dict(TW_PAGES)
    pages["/nl/a/audiovisueel-en-horeca-materiaal-wegens-faillissement-virtulan-bv-A1-49861"] = (403, "Forbidden")
    session = FakeSession(pages)
    c = ctx(FakeHttp([]), search_terms=["thinkpad"],
            settings={"countries": ["nl"], "delay_seconds": 0, "window_days": 14})
    lots = troostwijk.fetch_lots(c, session)  # Virtulan closes later: read after the fulfilment auction
    assert [l.lot_id for l in lots] == ["A1-50096-100091"]
    assert c.cache["refused"]["after_pages"] == 4
    assert session.asked[-1].startswith("/nl/a/audiovisueel")  # nothing asked after the refusal


def test_troostwijk_auction_stats_for_the_private_repo():
    session = FakeSession(TW_PAGES)
    c = ctx(FakeHttp([]), search_terms=["thinkpad"], settings={"countries": ["nl"], "delay_seconds": 0,
                                                                "window_days": 14})
    troostwijk.fetch_lots(c, session)
    stats = {s["title"]: s for s in troostwijk.auction_stats(c.cache)}
    assert stats["Faillissement fulfilment magazijn"]["pages"] == 2
    assert stats["Faillissement fulfilment magazijn"]["watchlist"] == 1
    assert [s["watchlist"] for t, s in stats.items() if "Virtulan" in t] == [0]
