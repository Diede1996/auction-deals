"""Which item is this lot exactly? Titles are real lot titles from the scans of 24-27 Sep 2026."""
import pytest
from scanner.identify import brand_in, model_code, model_in, plan_for, quantity
from scanner.models import Lot, WatchItem
from scanner.util import normalize

MONITOR = WatchItem(name="Monitor", keywords=["monitor", "beeldscherm"])
LAPTOP = WatchItem(name="Laptop", keywords=["thinkpad", "elitebook", "surface pro", "laptop", "notebook"])
TOOLS = WatchItem(name="Power tools", keywords=["makita", "dewalt", "hilti", "metabo", "festool"])
COFFEE = WatchItem(name="Coffee machine", keywords=["jura", "nespresso", "koffiemachine", "volautomaat"])
SUITS = WatchItem(name="Suit", keywords=["suitsupply", "hugo boss", "kostuum", "colbert"])
PLANTS = WatchItem(name="Plants", keywords=["kunstplant", "kunstbloemen", "olijfboom"])


def plan(item, title):
    return plan_for(item, Lot("s", "1", title, "u", 1, None))


@pytest.mark.parametrize("title, model", [
    ("Curved beeldscherm 27 inch SAMSUNG S27C366EAU. Krasje in scherm", "s27c366eau"),
    ("Twee 27 inch beeldschermen ACER V277", "v277"),
    ("Twee beeldschermen HP COMPAQ LA2306x . In hoogte verstelbaar en draaibaar", "la2306x"),
    ("Laptop Lenovo THINKPAD T440S. 128 GB HDD. 8 GB RAM. Intel Core i5", "t440s"),
    ("Laptop TERRA Mobile 1513A. 233 GB HDD. 4 GB werkgeheugen.", "1513a"),
    ("Hilti DX 460 kruitschiethamer in koffer", "dx 460"),
    ("Makita JR 3030T reciprozaag", "jr 3030t"),
    ("Makita AVT Breekhamer HM1812", "hm1812"),
    ("DEWALT Accuboormachine DC910; 28V, incl. accu & oplaadstation", "dc910"),
    ("DEWALT XRP Accu klopboormachine DC925 493905-01", "dc925"),
    ("Makita Acculader DC18RC T incl. Accu 5.0Ah, 18V Lithium-ion", "dc18rc"),
    ("Hilti Meetstatief PUA 25", "pua 25"),
    ("Philips HD7695/90 Intense koffiemachine", "hd7695"),
    ("De'Longhi Magnifica S ECAM22.110.B", "ecam22"),
    ("Festool TS 55 invalzaag in systainer", "ts 55"),
    # specs, processors and sizes are not model numbers
    ("Laptop HP i5-fcoxx. 238 GB opslag. 8GB RAM. AMD Ryzen 3 7320u 2.40 GHz processor", None),
    ("Beeldscherm LENOVO 22 inch, voedingskabel ontbreekt", None),
    ("Colbert, maat 50, Dsquared2", None),
    ("2 x Kunstplant in pot. Hoogte ca. 240 cm", None),
    ("Bouwradio DEWALT ( exclusief accu )", None),
    ("Apple iPad Air 5 64GB A2588 wifi", None),
])
def test_model_code(title, model):
    found = model_code(title)
    assert (found[0] if found else None) == model


def test_exact_plans_search_brand_and_model():
    p = plan(MONITOR, "Curved beeldscherm 27 inch SAMSUNG S27C366EAU. Krasje in scherm")
    assert p.kind == "exact" and p.searches == ["samsung monitor s27c366eau", "samsung s27c366eau", "s27c366eau"] and p.model == "S27C366EAU"
    # a short model number needs the brand in the listing too
    p = plan(MONITOR, "Twee 27 inch beeldschermen ACER V277")
    assert p.searches == ["acer monitor v277", "acer v277"] and p.rules[0].groups == [("acer",)]
    assert p.rules[0].matches(normalize("Acer V277 27 inch full hd"))
    assert not p.rules[0].matches(normalize("Philips V277 lamp"))
    # the brand closest to the model: "HP COMPAQ LA2306x" -> compaq
    assert plan(MONITOR, "Twee beeldschermen HP COMPAQ LA2306x").searches[0] == "compaq monitor la2306x"
    # the watchlist keyword is the brand
    assert plan(TOOLS, "Makita JR 3030T reciprozaag").searches == ["makita reciprozaag jr 3030t", "makita jr 3030t", "makita jr3030t"]
    assert plan(LAPTOP, "Microsoft Surface Pro 1796 i5").searches == ["surface pro 1796"]


def test_general_plans_are_rough_and_never_just_a_brand():
    p = plan(MONITOR, "Beeldscherm LENOVO 22 inch, voedingskabel ontbreekt")
    assert p.kind == "general" and p.searches == ["monitor lenovo"]
    assert p.rules[0].matches(normalize("Lenovo beeldscherm 22 inch"))  # monitor = beeldscherm
    p = plan(TOOLS, "Bouwradio MAKITA zonder accu")
    assert [r.label for r in p.rules] == ["makita bouwradio accu", "makita bouwradio"]  # never "makita" alone
    p = plan(SUITS, "Colbert, maat 50, Loro Piana")
    assert p.searches == ["colbert loro piana"] and p.rules[0].matches(normalize("Loro Piana blazer maat 50"))
    p = plan(PLANTS, "Kunstplant olijfboom 180 cm in pot")
    assert p.searches[-1] == "kunstplant olijfboom"
    # "laptop hp" alone ranges from € 50 to € 1.000: the rough price needs one more word
    assert plan(LAPTOP, "Laptop HP i5-fcoxx. 8GB RAM. AMD Ryzen 3 7320u").searches == ["laptop hp fcoxx 8gb", "laptop hp fcoxx"]
    assert plan(COFFEE, "Jura E8 volautomaat").searches == ["jura koffiemachine e8", "jura e8"]  # E8 right after the brand: exact
    assert plan(TOOLS, "Makita").rules == []


def test_custom_marktplaats_query_wins():
    item = WatchItem(name="PS5", keywords=["ps5"], marktplaats_query="playstation 5 console")
    p = plan(item, "PS5 met controller")
    assert p.kind == "custom" and p.searches == ["playstation 5 console"]


def test_model_in_handles_spaces_dashes_and_variants():
    assert model_in("jr3030t", normalize("Makita JR-3030T reciprozaag"))
    assert model_in("jr3030t", normalize("Makita JR 3030 T"))
    assert model_in("dx460", normalize("Hilti DX460 schiethamer"))
    assert not model_in("dx460", normalize("Hilti DX 4600"))
    assert model_in("s27c366eau", normalize("Samsung S27C366EAUXEN"))
    assert model_in("hd7695", normalize("Philips HD 7695/90"))
    assert not model_in("t440s", normalize("Lenovo T440 laptop"))


def test_brand_in():
    assert brand_in("Twee beeldschermen HP COMPAQ LA2306x", before=4) == "compaq"
    assert brand_in("Colbert, maat 50, Loro Piana") == "loro piana"
    assert brand_in("Koffiemachine zonder merk") is None


@pytest.mark.parametrize("title, n", [
    ("2 x Kunstplant in pot", 2), ("2x Vaas met kunstbloemen", 2), ("Twee 27 inch beeldschermen ACER V277", 2),
    ("Makita gereedschapskoffers - 2 stuks", 2), ("Ca. 41x Man, overjassen en colberts", 41),
    ("40x Colbert heren", 40), ("40 x Colbert", 40), ("Colberts heren (40x)", 40), ("Colberts (40 stuks)", 40),
    ("Colberts x40", 40), ("Colberts 40x", 40), ("Robotmaaier Husqvarna, 415x", 1),  # model 415X
    ("1 x HP Desktop Mini met 2 x 24-inch monitor", 1), ("Beeldscherm 27 inch ACER RG270", 1),
    ("Tafel 180 x 90 cm", 1),  # a size, not a quantity
    ("Doos met 6 flessen Merlot 2019", 6), ("Chateau Margaux 2015 12 x 75 cl", 12), ("Champagne, 3 fl.", 3),
    ("Fles rode wijn 75 cl", 1), ("Kist met twee flessen wijn", 2), ("Vin rouge 6 bouteilles", 6),
    ("4x cava 4x wijn", 8), ("2x rode wijn 3x witte wijn", 5),
])
def test_quantity(title, n):
    assert quantity(title) == n


def test_short_keywords_match_whole_words_only():
    from scanner.matching import matches
    plants = WatchItem(name="Plants", keywords=["plant", "planten", "pot"], exclude=["kunstplant"])
    assert not matches(plants, "2010 Pottinger Jumbo 7210 D Opraapwagen")  # "pot" is not "Pottinger"
    assert matches(plants, "Terracotta pot") and matches(plants, "3 potten met olijfboom") and matches(plants, "Potjes")
    assert matches(plants, "Plantenbak met vulling")  # longer words still match the start of a word
    # "poten" (legs) is the plural of "poot", not of "pot"; "plantaardig" is not a plant
    assert not matches(plants, "Eettafel Indra rechthoek 180x90cm - Acacia blad en zwarte poten")
    assert not matches(plants, "Witte Melamine Gecoate Eettafel met Metalen Poten")
    assert not matches(plants, "Ca. 24x Plantaardige Billendoekjes - 50 pack Bipsje")
    assert matches(plants, "Set Oranje Thee-Potten") and matches(plants, "Partij Gekleurde Potjes")
    leds = WatchItem(name="LED", keywords=["led"])
    assert matches(leds, "Partij leds") and not matches(leds, "Stoelen voor leden")
    bags = WatchItem(name="Bags", keywords=["tas"])
    assert matches(bags, "Laptop tassen") and matches(bags, "Tasje") and not matches(bags, "Tasman")
    assert model_code("Eettafel Indra rechthoek 180x90cm - Acacia blad") is None  # a size, not a type number
    laptop = WatchItem(name="Laptop", keywords=["laptop"], exclude=["tas", "arm"])
    assert not matches(laptop, "Laptop tassen 5 stuks") and matches(laptop, "Laptop met armatuur")


@pytest.mark.parametrize("title, kind, searches, model", [
    ("Apple MacBook Pro 16”, Apple M1 Max, 32 GB RAM, 1 TB NVMe Laptop", "exact",
     ["macbook pro 16 m1 max 32gb", "macbook pro 16 m1 max", "macbook pro m1 max"], "MacBook Pro 16 M1 MAX"),
    ("Apple MacBook Air 13 inch M2 2022 8GB", "exact", ["macbook air 13 m2 8gb", "macbook air 13 m2", "macbook air m2"],
     "MacBook Air 13 M2"),
    ("Apple MacBook Pro 16“ Core(TM) i7 9th Gen, 32 GB RAM, 1 TB NVMe, AMD Radeon RX 5500 4GB Laptop", "general",
     ["macbook pro 16 i7 32gb", "macbook pro 16 i7", "macbook pro 16"], None),
])
def test_macs_by_chip_and_size(title, kind, searches, model):
    p = plan(WatchItem(name="MacBook", keywords=["macbook"]), title)
    assert (p.kind, p.searches, p.model) == (kind, searches, model)


def test_mac_rules():
    with_ram, m1max = plan(WatchItem(name="MacBook", keywords=["macbook"]), "Apple MacBook Pro 16”, Apple M1 Max, 32 GB").rules[:2]
    assert with_ram.matches(normalize("MacBook Pro 16 inch M1 Max 32GB 1TB"))
    assert not with_ram.matches(normalize('Apple Macbook Pro 16" M1 MAX 64gb'))  # first try the same memory
    assert m1max.matches(normalize("MacBook Pro 16 inch M1 Max 32GB 1TB"))
    assert m1max.matches(normalize('Apple Macbook Pro 16" M1 MAX 64gb'))
    assert not m1max.matches(normalize("Macbook pro 14 m1 max 32gb"))  # other size
    assert not m1max.matches(normalize("MacBook Pro M1 Pro 16 GB 14 inch"))  # 16 GB is memory, not the screen
    intel = plan(WatchItem(name="MacBook", keywords=["macbook"]), "Apple MacBook Pro 16“ Core(TM) i7 9th Gen").rules[0]
    assert intel.matches(normalize("Zeer goed staat) MacBook Pro 16 inch (2019) - i7"))
    assert not intel.matches(normalize("MacBook Pro 16 inch 2019 i9 32GB"))  # an i7, not an i9
    assert not intel.matches(normalize("MacBook Pro 16 inch M1 Pro"))
    # an inch mark makes a number a size, not a model code
    assert model_code("Apple MacBook Pro 16” laptop") is None


@pytest.mark.parametrize("title, kind, searches, model", [
    ("iPad Pro 10,5 inch", "exact", ["ipad pro 10.5"], "iPad Pro 10.5"),
    ("iPad 6th Gen.", "exact", ["ipad 6", "ipad 2018"], "iPad 6th gen"),
    ("Apple iPad (6e generatie) 32GB", "exact", ["ipad 6 32gb", "ipad 6", "ipad 2018"], "iPad 6th gen"),
    ("Apple iPad Air 5 64GB A2588 wifi", "exact", ["ipad air 5 64gb", "ipad air 5", "ipad air 2022"], "iPad Air 5th gen"),
    ("iPad Pro 11 M1 128GB", "exact", ["ipad pro m1 128gb", "ipad pro m1"], "iPad Pro 11 M1"),
    ("iPad 10,2 inch 32GB", "general", ["ipad 10.2 32gb", "ipad 10.2"], None),
])
def test_ipads_by_line_generation_and_size(title, kind, searches, model):
    p = plan(WatchItem(name="iPad", keywords=["ipad"]), title)
    assert (p.kind, p.searches, p.model) == (kind, searches, model)


def test_ipad_rules():
    pro = plan(WatchItem(name="iPad", keywords=["ipad"]), "iPad Pro 10,5 inch").rules[0]
    assert pro.matches(normalize("Apple iPad Pro 10.5 64GB wifi")) and pro.matches(normalize("iPad Pro 10,5 inch 256GB"))
    assert not pro.matches(normalize("iPad Pro 12.9 2017")) and not pro.matches(normalize("iPad Pro 10 5G"))
    six = plan(WatchItem(name="iPad", keywords=["ipad"]), "iPad 6th Gen.").rules[0]
    assert six.matches(normalize("Apple iPad 6e generatie 32GB")) and six.matches(normalize("iPad 2018 128gb"))
    assert not six.matches(normalize("iPad Pro 12.9 6e generatie")) and not six.matches(normalize("iPad 9 64GB"))


def test_accessories_are_not_the_device():
    from scanner.marktplaats import comparable_listings
    rule = plan(WatchItem(name="iPad", keywords=["ipad"]), "iPad Pro 10,5 inch").rules[0]

    def li(title, euros):
        return {"title": title, "priceInfo": {"priceType": "FIXED", "priceCents": euros * 100}, "itemId": title}

    found = comparable_listings([li("Apple Smart Keyboard iPad 7-9/Air 3/Pro 10.5 (K83)", 40),
                                 li("Tempered Glass iPad Air (2019)/iPad Pro 10.5", 8),
                                 li("Hoes voor iPad Pro 10.5", 15),
                                 li("Apple iPad Pro 10.5 64GB wifi", 180),
                                 li("iPad Pro 10,5 inch 256GB space grey", 240)], rule, [])
    assert [f["price"] for f in found] == [180, 240]


@pytest.mark.parametrize("title, searches, model", [
    ("HP ZBook Firefly G10 14”, Core(TM) i7 13th Gen, 32 GB", ["zbook firefly 14 g10 32gb", "zbook firefly 14 g10",
                                                               "zbook firefly g10"], "ZBook Firefly 14 G10"),
    ("Laptop HP EliteBook 840 G5 i5 8GB", ["elitebook 840 g5 8gb", "elitebook 840 g5"], "EliteBook 840 G5"),
    ("HP ZBook Studio 16 G10 i7", ["zbook studio 16 g10", "zbook studio g10"], "ZBook Studio 16 G10"),
    ("HP 250 G8 laptop", ["hp 250 g8"], "HP 250 G8"),
])
def test_hp_line_model_and_generation(title, searches, model):
    p = plan(WatchItem(name="Laptop", keywords=["laptop", "zbook", "elitebook"]), title)
    assert (p.kind, p.searches, p.model) == ("exact", searches, model)


def test_zbook_g10_is_not_any_g10():
    rule = plan(WatchItem(name="Laptop", keywords=["zbook"]), "HP ZBook Firefly G10 14”, Core(TM) i7 13th Gen").rules[0]
    assert rule.matches(normalize("HP ZBook Firefly 14 G10 i7 32GB")) and rule.matches(normalize("HP ZBook Firefly 14 inch G10"))
    for other in ["HP ZBook Power 15 G10 - Core i7 / 32GB", "HP ZBook FireFly 16 G10 - Core i7-1365", "HP ZBook Fury 16 G10 - i9",
                  "HP ZBook Firefly 14 G9"]:
        assert not rule.matches(normalize(other)), other


def test_a_battery_is_not_a_drill():
    from scanner.marktplaats import comparable_listings
    p = plan(WatchItem(name="Power tools", keywords=["makita"]), "Accu met lader Makita, 12V 1.9Ah")
    assert p.searches == ["makita accu 12v"]

    def li(title, euros):
        return {"title": title, "priceInfo": {"priceType": "FIXED", "priceCents": euros * 100}, "itemId": title}

    found = comparable_listings([li("Accuhouder voor Makita LXT", 4), li("Worx Accu Converter Makita 18V", 13),
                                 li("Makita Accu Adapter voor Einhell 18V", 14),
                                 li("Makita 60120 Accuboormachine 12V met Koffer (zonder accu)", 15),
                                 li("Makita 6271D 12V Accu Boor-/Schroefmachine met Oplader", 20),
                                 li("Makita 1220 12V accu, 123accu huismerk", 20),
                                 li("Makita BL1815N 18V LXT accu", 25),
                                 li("Makita accu 12V 1.9Ah Ni-MH", 18), li("Originele Makita 12 volt accu 1220", 22)],
                                p.rules[0], [])
    assert [f["price"] for f in found] == [18, 22]


def test_listing_titles_are_unescaped_and_cases_left_out():
    from scanner.marktplaats import comparable_listings
    rule = plan(WatchItem(name="iPad", keywords=["ipad"]), "iPad Pro 10,5 inch").rules[0]
    found = comparable_listings([
        {"title": "Incipio Faraday iPad Pro 10.5&quot; 2017 - Black", "priceInfo": {"priceType": "FIXED", "priceCents": 3500}},
        {"title": "Apple iPad Pro 10.5&quot; 64GB", "priceInfo": {"priceType": "FIXED", "priceCents": 18000}}], rule, [])
    assert [f["title"] for f in found] == ['Apple iPad Pro 10.5" 64GB']


def test_lenovo_generation_from_the_description():
    lot = Lot("openbareverkopen", "1", "Laptop Lenovo ThinkBook", "u", 70.0, None,
              description="type: 15 g2 itl besturingssysteem Ubuntu (Linux) incl oplader en toetsenbord")
    p = plan_for(WatchItem(name="Laptop", keywords=["laptop"]), lot)
    assert (p.kind, p.searches, p.model) == ("exact", ["thinkbook 15 g2", "thinkbook g2"], "ThinkBook 15 G2")
    assert "from the lot description" in p.note
    sized, any_size = p.rules
    for title in ["Lenovo Thinkbook 15G2-ITL 20VE00F JMH laptop", "Lenovo ThinkBook 15 G2 ITL - Laptop"]:
        assert sized.matches(normalize(title)), title
    for title in ["Lenovo ThinkBook 15 G3 ACL - Krachtige Laptop", "Lenovo ThinkBook 14s Yoga Laptop/Tablet",
                  "Prima Lenovo THINKBOOK 13s-IWL FHD Laptop..", "Lenovo ThinkBook 14G2 Yoga Laptop/Tablet i5"]:
        assert not sized.matches(normalize(title)) and not any_size.matches(normalize(title)), title
    assert any_size.matches(normalize("Lenovo Thinkbook G2 ITL Laptop"))  # no size given: fine as a fallback


@pytest.mark.parametrize("title, model", [
    ("Lenovo ThinkPad T14 Gen 2 i5 16GB", "ThinkPad T14 G2"),
    ("Lenovo ThinkPad X1 Carbon Gen 9", "ThinkPad X1 Carbon G9"),
])
def test_thinkpad_gen(title, model):
    p = plan(WatchItem(name="Laptop", keywords=["laptop", "thinkpad"]), title)
    assert p.model == model
    assert p.rules[0].matches(normalize(title.replace("Gen ", "Gen")))
    assert not p.rules[0].matches(normalize(title.replace("Gen 2", "Gen 3").replace("Gen 9", "Gen 10")))


def test_processor_generation_is_not_a_model_generation():
    assert plan(WatchItem(name="Laptop", keywords=["laptop"]), "Dell Latitude 5420 i5 11th gen").searches[0] == \
        "laptop dell latitude 5420"


def test_no_model_no_price():
    """A title that doesn't say which model gets no price at all, not one from every Dell or Surface on Marktplaats."""
    laptops = WatchItem(name="Laptop", keywords=["surface pro", "latitude", "laptop"])
    for title in ["Laptop - Dell Inc. -", "Microsoft Surface Pro"]:
        p = plan(laptops, title)
        assert (p.kind, p.rules) == ("unknown", []), title
    assert plan(laptops, "Microsoft Surface Pro 7").rules  # a generation is enough for a rough price


def test_accu_alone_is_not_a_tool():
    p = plan(TOOLS, "Accu slagschoevendraaier Hilti")
    assert p.searches == ["hilti slagschroevendraaier accu", "hilti slagschroevendraaier"]
    assert all("slagschroevendraaier" in r.label for r in p.rules)  # never "hilti accu"


def test_parts_damaged_and_new_listings_dont_count():
    from scanner.marktplaats import comparable_listings
    rule = plan(TOOLS, "Accu slagschoevendraaier Hilti").rules[-1]

    def li(title, euros):
        return {"title": title, "priceInfo": {"priceType": "FIXED", "priceCents": euros * 100}, "itemId": title + str(euros)}

    found = comparable_listings([li("Hilti B22 5.2 Accu - Gebruikt, slagschroevendraaier", 50),
                                 li("Hilti SID 4-A22 slagschroevendraaier met accu en lader", 150),
                                 li("Hilti slagschroevendraaier SID 4-A22 | Nieuw", 400),
                                 li("Hilti slagschroevendraaier (beschadigd)", 40),
                                 li("Hilti slagschroevendraaier, zo goed als nieuw", 180),
                                 li("Hilti slagschroevendraaier, geen schade", 170)], rule, [])
    assert [f["price"] for f in found] == [150, 180, 170]

    surface = plan(WatchItem(name="Laptop", keywords=["surface pro"]), "Microsoft Surface Pro 7").rules[0]
    found = comparable_listings([li("Origineel Microsoft Surface Pro Toetsenbord met Verlichting", 50),
                                 li("Microsoft Surface Pro 3/7+ toetsenbord zwart", 50),
                                 li("Microsoft Surface pro 7 16GB/256GB", 300),
                                 li("Microsoft Surface Pro 7 | i5 | 128GB | Pen + Toetsenbord", 350)], surface, [])
    assert [f["price"] for f in found] == [300, 350]


def test_a_charger_lot_compares_with_chargers():
    from scanner.marktplaats import comparable_listings
    rule = plan(TOOLS, "Acculader MAKITA DC18RC").rules[0]
    found = comparable_listings([{"title": "Makita DC18RC snellader", "itemId": "1",
                                  "priceInfo": {"priceType": "FIXED", "priceCents": 4000}}], rule, [])
    assert len(found) == 1


def test_one_shop_listing_the_same_thing_counts_once():
    from scanner.marktplaats import comparable_listings
    rule = plan(TOOLS, "Makita DHR242 boorhamer").rules[0]
    found = comparable_listings([{"title": "Makita DHR242 boorhamer", "itemId": str(i),
                                  "priceInfo": {"priceType": "FIXED", "priceCents": 20000}} for i in range(3)], rule, [])
    assert len(found) == 1


def li_(title, euros):
    return {"title": title, "priceInfo": {"priceType": "FIXED", "priceCents": euros * 100}, "itemId": title}


def test_short_model_needs_the_brand():
    """FS800 is also a Kawai keyboard, a Koyo tuner and a STAR sink drain."""
    from scanner.marktplaats import comparable_listings
    p = plan(WatchItem(name="Power tools", keywords=["festool"]), "2x Geleiderail Festool, FS800/2")
    assert p.searches[:2] == ["festool geleiderail fs800", "festool fs800"]
    found = comparable_listings([li_("Kawai FS800 Superboard", 50), li_("STAR AFVOERGOOT MST-FS800 Zwart 800mm", 40),
                                 li_("Koyo FS-800 Solid State Stereo Tuner", 79),
                                 li_("4 x Festool FS 800/2 geleiderail 0,8m", 50)], p.rules[0], [])
    assert [f["price"] for f in found] == [12.5]  # four rails for € 50
    assert found[0]["title"].startswith("4 x Festool")


def test_milwaukee_m18_is_a_range_not_a_model():
    from scanner.marktplaats import comparable_listings
    p = plan(WatchItem(name="Power tools", keywords=["milwaukee"]), "Milwaukee Accu vetspuit M18 GG")
    assert p.model == "M18 GG" and p.searches[0] == "milwaukee vetspuit m18 gg"
    found = comparable_listings([li_("milwaukee koffer m18 fjs", 15), li_("Milwaukee M18 REDLITHIUM 5.0 Ah Accu", 35),
                                 li_("Milwaukee M18 GG-0 vetspuit", 150), li_("Milwaukee M18GG accu vetpomp", 170)],
                                p.rules[0], [])
    assert [f["price"] for f in found] == [150, 170]


def test_model_name_in_capitals_is_kept():
    p = plan(WatchItem(name="Power tools", keywords=["festool"]), "Bouwstofzuiger Festool, CTL Midi")
    assert all({"ctl", "midi"} <= {g[0] for g in r.groups} for r in p.rules)
    assert not p.rules[-1].matches(normalize("Festool CTL 26 E AC bouwstofzuiger"))
    assert p.rules[-1].matches(normalize("Festool CTL Midi I bouwstofzuiger"))


def test_spaced_model_is_searched_too():
    p = plan(WatchItem(name="Power tools", keywords=["festool"]), "Bandschuurmachine Festool, BS105E")
    assert p.searches == ["festool bandschuurmachine bs105e", "festool bs105e", "festool bs 105 e"]
    assert p.rules[0].matches(normalize("Festool BS 105 E-Set bandschuurmachine"))


def test_in_after_a_model_is_not_inches():
    assert model_code("Decoupeerzaag METABO ST50 in metalen kist.") == ("st50", 2)
    assert plan(TOOLS, "Haakse slijper MAKITA NN").rules == [] or "nn" not in plan(TOOLS, "Haakse slijper MAKITA NN").searches[0]


def test_a_listing_of_several_is_priced_per_item():
    from scanner.marktplaats import comparable_listings
    rule = plan(WatchItem(name="Power tools", keywords=["festool"]), "2x Geleiderail Festool, FS800/2").rules[0]
    found = comparable_listings([li_("4 x Festool FS 800/2 geleiderail 0,8m", 50),
                                 li_("2x Festool FS 800/2 geleiderail, € 40 per stuk", 40),
                                 {**li_("3x Festool FS800/2", 45), "description": "Prijs is per stuk"},
                                 li_("Festool FS 800/2 geleiderail", 30)], rule, [])
    assert [f["price"] for f in found] == [12.5, 40, 45, 30]
    assert (found[0]["of"], found[0]["total"]) == (4, 50)


@pytest.mark.parametrize("title, kind", [
    ("4x cava 4x wijn", "unknown"), ("Prosecco 6 flessen", "unknown"), ("6 flessen rode wijn", "unknown"),
    ("Doos met 6 flessen Merlot Chili 2019", "general"), ("12 x Champagne Moet & Chandon Brut 75 cl", "general"),
    ("6 flessen rode wijn Rioja Reserva 2018", "general"),
])
def test_wine_needs_a_name_to_get_a_price(title, kind):
    # Wine left the watchlist on 2026-12-05; plan_for still knows wine lots (one-off searches)
    item = WatchItem(name="Wine", keywords=["champagne", "prosecco", "cava", "rioja", "merlot", "wijn"])
    lot = Lot(site="x", url="u", title=title, lot_id="1", current_bid=0, closes_at=None)
    assert plan_for(item, lot).kind == kind


def test_robot_vacuums_by_brand_line_and_generation():
    robots = WatchItem(name="Dyson / robot vacuum", keywords=["dyson", "robotstofzuiger", "ecovacs"])
    p = plan(robots, "DREAME L10s Ultra Gen 3 Kit Robotstofzuiger met dweilfunctie")
    assert p.searches == ["dreame l10s ultra gen 3"]  # not "ultra g3": that found a BenQ monitor
    rule = p.rules[-1]
    assert rule.matches(normalize("Dreame L10s Ultra Gen 3 robotstofzuiger")) and not rule.matches(normalize("BenQ Ultra G3 monitor"))
    assert not rule.matches(normalize("Dreame L10s Ultra robotstofzuiger"))
    p = plan(robots, "MOVA Z60 Ultra Roller SA robotstofzuiger")
    assert p.searches[0] == "mova robotstofzuiger z60" and p.rules[0].groups[0] == ("mova",)
    heat = plan(robots, "DREAME L10s Pro Ultra Heat Robotstofzuiger en dweil").rules
    assert heat[0].matches(normalize("Dreame L10s Pro Ultra Heat")) and not heat[0].matches(normalize("Dreame L10s Ultra"))
    assert not heat[-1].matches(normalize("Dreame L10s Plus"))  # another variant
    assert plan(robots, "Xiaomi Robotstofzuiger X20+").model == "X20"
    assert plan(robots, "Dyson V8 Cyclone draadloze stofzuiger").model == "V8"
    assert plan(robots, "Cecotec Robotstofzuiger").rules == []  # no model: no price


def test_amazon_numbers_and_lumens_are_no_model():
    assert model_code("Xiaomi robotstofzuiger B0DFHW2JTT") is None or model_code("Xiaomi robotstofzuiger B0DFHW2JTT")[0] != "b0dfhw2jtt"
    assert model_code("4K UHD 2200 lumen HDR10+ Beamer") is None or "2200" not in model_code("4K UHD 2200 lumen HDR10+ Beamer")[0]


def test_power_tool_model_keeps_sds_plus_listings():
    rule = plan(TOOLS, "Accu boorhamer MAKITA DHR242 met accu").rules[-1]
    assert rule.matches(normalize("Makita DHR242 18V SDS-Plus Boorhamer met accu"))


def test_model_in_the_title_wins_over_a_code_in_the_description():
    lot = Lot("x", "1", "Dyson V8 Cyclone draadloze stofzuiger", "u", 1, None,
              description="Dyson V8 Cyclone draadloze stofzuiger, type AW 60, incl. lader")
    p = plan_for(WatchItem(name="Dyson", keywords=["dyson"]), lot)
    assert (p.model, p.searches) == ("V8", ["dyson v8"])  # not "dyson aw 60", which found V15s and V12s
    assert not p.rules[-1].matches(normalize("Dyson V15 Detect")) and not p.rules[-1].matches(normalize("Dyson V12 Slim"))


def test_sonos_other_products_and_bundles_left_out():
    from scanner.identify import plan_for
    from scanner.models import Lot, WatchItem
    plan = plan_for(WatchItem(name="Audio", keywords=["sonos"]), Lot("x", "1", "Sonos One Gen 2 Slimme speaker S18", "u", 1, None))
    rule = plan.rules[-1]
    assert rule.matches(normalize("Sonos One (Gen 2) - Zwart"))
    for title in ("Sonos play one gen 2", "2x Sonos One SL Gen 2", "2x Sonos One + Muurbeugels | Sub gen 2 Zwart"):
        assert not rule.matches(normalize(title)), title


def test_count_before_brand():
    assert quantity("2 Sonos One Gen 2 speakers, 1 met originele doos") == 2
    assert quantity("18 Makita accu") == 18
    assert quantity("2 Sonos") == 2


def test_product_type_after_the_model_goes_in_the_search():
    item = WatchItem(name="Power tools", keywords=["makita", "metabo", "dyson"])
    assert plan_for(item, Lot("x", "1", "Makita LS1214L Afkortzaag", "u", 1, None)).searches[0] == "makita afkortzaag ls1214l"
    assert plan_for(item, Lot("x", "1", "Makita DGA504Z haakse slijper body", "u", 1, None)).searches[0] \
        == "makita haakse slijper dga504"
    assert "cyclone" not in plan_for(item, Lot("x", "1", "Dyson V8 Cyclone draadloze stofzuiger", "u", 1, None)).searches[0]


def test_line_name_with_number_is_required():
    item = WatchItem(name="Garden tools", keywords=["husqvarna"])
    plan = plan_for(item, Lot("x", "1", "Grasmaaier Husqvarna, Royal 53 s", "u", 1, None))
    assert all("royal" in s and "53" in s for s in plan.searches)
    assert not any(r.matches(normalize("Husqvarna LC 347V grasmaaier met aandrijving")) for r in plan.rules)
    assert any(r.matches(normalize("Husqvarna Royal 53 S benzine grasmaaier")) for r in plan.rules)


def test_kit_suffix_left_out_of_the_type_number():
    """Private sellers write "Makita DGP180" for a DGP180Z: compare the base number, kit rule keeps bare apart."""
    from scanner.identify import split_kit_suffix, battery_kit
    assert split_kit_suffix("makita", "dgp180z") == ("dgp180", "bare")
    assert split_kit_suffix("makita", "dcl180zb") == ("dcl180", "bare")
    assert split_kit_suffix("makita", "dga504rtj") == ("dga504", "battery")
    assert split_kit_suffix("dewalt", "dwh161n") == ("dwh161", "bare")
    assert split_kit_suffix("dewalt", "dcd796p2") == ("dcd796", "battery")
    assert split_kit_suffix("makita", "ls1214l") == ("ls1214l", None)
    assert split_kit_suffix("makita", "jr3030t") == ("jr3030t", None)
    assert split_kit_suffix("dewalt", "dws780") == ("dws780", None)
    assert split_kit_suffix("bosch", "gsr18v") == ("gsr18v", None)
    assert battery_kit("Makita DCL180ZB stofzuiger", "Power tools") == "bare"
    assert battery_kit("DeWalt DCD796P2 boorschroefmachine", "Power tools") == "battery"
    item = WatchItem(name="Power tools", keywords=["makita", "dewalt"])
    plan = plan_for(item, Lot("x", "1", "Makita DGP180Z vetspuit body", "u", 1, None))
    assert plan.searches == ["makita vetspuit dgp180", "makita dgp180z", "makita dgp180"]
    rule = plan.rules[-1]
    assert rule.kit == "bare"
    assert rule.matches(normalize("Makita DGP180 accu vetspuit"))
    assert rule.matches(normalize("Makita DGP180Z vetspuit 18V"))
    assert not rule.matches(normalize("Makita DGP181 vetspuit"))
