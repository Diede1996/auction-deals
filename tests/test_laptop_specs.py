"""Laptops and Macs: listings with other memory or storage don't count (Diede, 10 Dec 2026: a MacBook Pro 16 M1 Pro
16 GB / 500 GB lot was compared with 1 TB and 2 TB listings)."""
import pytest

from fixtures import mp_listing
from scanner import advice, advice_ai, marktplaats
from scanner.identify import laptop_specs, plan_for
from scanner.models import Lot, WatchItem
from scanner.util import normalize


@pytest.mark.parametrize("text,specs", [
    ("Apple MacBook Pro 16”, Apple M1 Pro, 16 GB RAM, 500 GB NVMe Laptop", ("16", "512")),
    ("MacBook Pro | M1 Pro 2021 | 16 inch | 16GB RAM | 1TB SSD", ("16", "1024")),
    ("Macbook M1 pro, 16 inch, 16GB 2TB", ("16", "2048")),
    ("Apple MacBook Pro 16\" M1 Pro 2021 16GB/512GB ZGAN", ("16", "512")),
    ("MacBook Pro 16-inch (2021) - Apple M1 Pro, 16GB RAM", ("16", None)),
    ("MacBook Pro 14\" M1 Pro (2021) – 32GB / 1TB", ("32", "1024")),
    ("MacBook Pro 16 Radeon Pro 5300M 4GB, 16GB, 512GB", ("16", "512")),
    ("Dell Latitude 5420 i5 8GB 256GB SSD", ("8", "256")),
])
def test_laptop_specs(text, specs):
    assert laptop_specs(normalize(text)) == specs


MAC = WatchItem(name="MacBook", keywords=["macbook"])
LISTINGS = [
    ("MacBook Pro 16-inch M1 Pro | 16GB RAM | 512GB SSD", 74900),
    ("MacBook Pro 16-inch (2021) - Apple M1 Pro, 16GB RAM", 80000),
    ("MacBook Pro 16\" (2021) M1 Pro – 16GB – 1TB – Nette staat", 85000),
    ("MacBook Pro 16 inch M1 Pro – 16GB RAM – 512GB SSD", 87500),
    ("MacBook Pro | M1 Pro 2021 | 16 inch | 16GB RAM | 1TB SSD", 90000),
    ("Macbook M1 pro, 16 inch, 16GB 2TB", 95000),
    ("MacBook Pro 16 inch (2021) - M1 Pro, 16GB RAM, 512GB SSD", 94900),
]


def test_macbook_lot_only_compares_with_same_storage():
    lot = Lot("troostwijk", "1", "Apple MacBook Pro 16”, Apple M1 Pro, 16 GB RAM, 500 GB NVMe Laptop", "u", 1, None)
    plan = plan_for(MAC, lot)
    found = [dict(mp_listing(t, c), itemId=f"m{i}") for i, (t, c) in enumerate(LISTINGS)]
    est, _ = marktplaats.best_estimate(found, plan.rules, MAC.exclude, 2)
    assert est.prices == [749, 800, 875, 949]  # no 1 TB or 2 TB; the one without storage stays


def test_claude_keeping_other_storage_is_overruled():
    lot = {"title": "Apple MacBook Pro 16”, Apple M1 Pro, 16 GB RAM, 500 GB NVMe Laptop", "item": "MacBook"}
    listings = [{"price": 749, "title": "MacBook Pro 16 M1 Pro 16GB 512GB"}, {"price": 850, "title": "MacBook Pro 16 M1 Pro 16GB 1TB"},
                {"price": 875, "title": "MacBook Pro 16 inch M1 Pro 16GB RAM 512GB SSD"}]
    j = advice_ai.drop_wrong_specs({"keep": [0, 1, 2], "verdict": "kopen", "reason": "x"}, lot, listings)
    assert j["keep"] == [0, 2] and j["verdict"] == "kopen" and "512 GB" in j["reason"]


def test_advice_remembers_which_listings_claude_counted():
    lot = {"mp": {"listings": [{"url": "a", "price": 1}, {"url": "b", "price": 2}, {"url": "c", "price": 3}]}}
    assert advice.kept_urls(lot, {"keep": [0, 2]}) == ["a", "c"]
    assert advice.kept_urls(lot, {"listings": [{"price": 1}]}) is None


def test_one_word_shop_names():
    for name in ["AmsterdamHandel", "EenvoudPc", "All About Macs"]:
        li = {"title": "MacBook", "sellerInformation": {"sellerName": name}}
        assert marktplaats.looks_like_dealer(li), name
    for name in ["Marieke", "Lauris Stepanovs", "GTJ", "Rico N", "Kali"]:
        assert not marktplaats.looks_like_dealer({"title": "MacBook", "sellerInformation": {"sellerName": name}}), name
