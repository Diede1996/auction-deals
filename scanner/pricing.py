"""Look up a lot's resale value on Marktplaats, politely.

identify.plan_for() decides what to search for: the exact model when the lot title has a type number
("samsung s27c366eau"), otherwise a rough comparison with similar items ("monitor lenovo").
"""
from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import datetime, timedelta

from . import marktplaats
from .http import BlockedError
from .identify import SearchPlan, is_brand, plan_for
from .marktplaats import PriceEstimate
from .models import Lot, WatchItem

log = logging.getLogger(__name__)

# Bump when what counts as a comparable listing changes: saved prices from older rules are checked again
# (and still shown as a fallback until they are).
RULES_VERSION = 11


def result_kind(plan: SearchPlan, rule_groups: list) -> str:
    """"exact" when the listings compared name the same model; "general" for a rough comparison.
    A general search that still pins a model ("jura e8", "ipad air 5", "playstation 5 slim") counts as exact:
    a word with a number in it that isn't a brand ("dsquared2") or a category."""
    if plan.kind != "general" or plan.rough:
        return plan.kind
    words = [group[0] for group in rule_groups if len(group) == 1 and not is_brand(group[0]) and group[0] != "5g"]
    return "exact" if any(ch.isdigit() for w in words for ch in w) else "general"


class PriceFinder:
    """- At most two Marktplaats searches per lot: the most specific one and, if that finds too few
      comparable listings, a broader or differently written one (three when the first one names the lot's
      storage or memory: "galaxy a12 64gb"). Rules are tried on the combined results.
    - A lot's price is reused for `cache_days`; identical searches in one run are made only once.
    - When Marktplaats blocks us, no further requests are made this run and lots get their last
      known price (up to `stale_days` old) instead.
    - Too few comparable listings on Marktplaats: the same searches on 2dehands.be (Belgian sister site, same
      format) and the rules again on both together (Diede, 2 Dec 2026). Its own budget; a 2dehands block only
      stops 2dehands. Lots Marktplaats prices alone never search 2dehands, so their price stays Dutch.
    """

    def __init__(self, http, cache: dict, now, cache_days: float = 3, stale_days: float = 14,
                 min_listings: int = 4, max_lookups: int = 40, enabled: bool = True, min_listings_exact: int = 2,
                 max_lookups_2dehands: int = 0, unpriced_days: float | None = None):
        self.http = http
        self.cache = cache
        self.now = now
        self.cache_days = cache_days
        # a search that found too few comparable listings is tried again after this many days: a thin market rarely
        # fills up within days, and those repeat searches used most of the 500 per scan (3 Dec 2026)
        self.unpriced_days = cache_days if unpriced_days is None else max(unpriced_days, cache_days)
        self.stale_days = stale_days
        self.min_listings = min_listings
        self.min_listings_exact = min_listings_exact
        self.lookups_left = max_lookups
        self.enabled = enabled
        self.blocked = False
        self.errors = 0
        self.last_error: str | None = None
        self.lookups = 0  # searches actually sent to Marktplaats
        self.stale_used = 0  # lots shown with an older saved price
        self._results: dict[str, list] = {}
        self.lookups_left_be = max_lookups_2dehands  # 0 = no 2dehands
        self.lookups_be = 0  # searches sent to 2dehands.be
        self.priced_by_be = 0  # lots that got a price only thanks to 2dehands listings
        self.blocked_be = False
        self._results_be: dict[str, list] = {}

    def _age(self, entry: dict) -> timedelta:
        return self.now - datetime.fromisoformat(entry["at"])

    def _saved(self, entry: dict | None) -> PriceEstimate | None:
        if entry and entry.get("est") and self._age(entry) <= timedelta(days=self.stale_days):
            self.stale_used += 1
            return PriceEstimate(**entry["est"])
        return None

    def _search(self, query: str, pages: int = 1) -> list[dict]:
        """pages=2: also the second page of 30 when the first is full (an exact model: the search page gives 30
        listings where the API gave 100; 7 of 35 exact lots lost their price with one page, test 2 Dec 2026)."""
        if query not in self._results:
            self.lookups_left -= 1
            self.lookups += 1
            self._results[query] = marktplaats.search(self.http, query, pages=pages)
        return self._results[query]

    def _search_be(self, query: str) -> list[dict]:
        if query not in self._results_be:
            self.lookups_left_be -= 1
            self.lookups_be += 1
            self._results_be[query] = marktplaats.search(self.http, query, site="2dehands")
        return self._results_be[query]

    def _with_2dehands(self, item: WatchItem, plan: SearchPlan, queries: list, results: list, min_count: int):
        """Marktplaats found too few: add 2dehands listings for the same searches, one at a time.
        Returns the estimate (or None) and whether 2dehands answered at least one search."""
        found, answered = None, False
        for query in queries:
            if self.blocked_be or (self.lookups_left_be <= 0 and query not in self._results_be):
                break
            try:
                results = results + self._search_be(query)
            except BlockedError as e:
                self.blocked_be = True
                log.warning("2dehands blocks the price check: %s", e)
                break
            except Exception as e:
                log.warning("2dehands lookup failed for %r: %s", query, e)
                break
            answered = True
            found = marktplaats.best_estimate(results, plan.rules, item.exclude, min_count)
            if found:
                self.priced_by_be += 1
                break
        return found, answered

    def for_lot(self, item: WatchItem, lot: Lot, lookup: bool = True) -> PriceEstimate | None:
        """lookup=False: only a saved price, no new Marktplaats search (lots too far away to collect)."""
        if not self.enabled or item.market_price is not None or not item.price_check:
            return None
        if item.table_price(lot.title) is not None:
            return None  # your own price for this kind of thing (price_table): no Marktplaats search needed
        plan = plan_for(item, lot)
        if not plan or not plan.rules:  # no model in the title: no reliable comparison possible
            return None
        return self.for_plan(item, plan, lookup)

    def for_plan(self, item: WatchItem, plan: SearchPlan, lookup: bool = True, prefix: str = "") -> PriceEstimate | None:
        """The price for a ready search plan (also one Claude made: prefix "ai", kept apart in the saved prices)."""
        kit = next((r.kit for r in plan.rules if r.kit), None)  # bare and with-battery lots: separate prices
        specs = next((r.specs for r in plan.rules if r.specs), None)  # 16 GB / 512 GB vs 16 GB / 1 TB: separate
        tag = (":" + kit if kit else "") + (":" + "/".join(x or "" for x in specs) if specs else "")
        key = marktplaats.cache_key(f"{prefix}{plan.kind}{tag}:{plan.searches[0]}", item.exclude)
        entry = self.cache.get(key)
        days = self.cache_days if entry and entry.get("est") else self.unpriced_days
        if entry and self._age(entry) <= timedelta(days=days) and entry.get("v") == RULES_VERSION \
                and (entry.get("est") or entry.get("be") or self.lookups_left_be <= 0):  # unpriced: try 2dehands once
            return PriceEstimate(**entry["est"]) if entry.get("est") else None
        if self.blocked or self.lookups_left <= 0 or not lookup:
            return self._saved(entry)

        min_count = self.min_listings_exact if plan.exact else self.min_listings
        results: list[dict] = []
        found = None
        tried: list[str] = []
        # two searches; three for an exact model or when the first names the lot's options ("galaxy a12 64gb")
        for i, query in enumerate(plan.searches[:3 if plan.options or plan.kind == "exact" else 2]):
            if i and self.lookups_left <= 0 and query not in self._results:
                break
            try:
                results = results + self._search(query, pages=2 if plan.exact else 1)
            except BlockedError as e:
                self.blocked = True
                self.last_error = str(e)
                return self._saved(entry)
            except Exception as e:
                self.errors += 1
                self.last_error = str(e)
                log.warning("marktplaats lookup failed for %r: %s", query, e)
                return self._saved(entry)
            tried.append(query)
            found = marktplaats.best_estimate(results, plan.rules, item.exclude, min_count)
            if found:
                break
        be_tried = False
        if not found and tried and self.lookups_left_be > 0 and not self.blocked_be:
            found, be_tried = self._with_2dehands(item, plan, tried, results, min_count)
        est = None
        if found:
            est, rule = found
            est.as_of = self.now.isoformat()
            est.kind = result_kind(plan, rule.groups)
            est.model = plan.model
            est.search = plan.searches[0] if plan.kind != "general" else rule.label
        self.cache[key] = {"at": self.now.isoformat(), "est": asdict(est) if est else None, "v": RULES_VERSION,
                           **({"be": True} if be_tried else {})}
        return est

    def prune(self) -> None:
        """Forget saved prices that are too old to fall back on."""
        for key in [k for k, v in self.cache.items() if self._age(v) > timedelta(days=self.stale_days)]:
            del self.cache[key]
