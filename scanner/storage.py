"""Reading and writing the repository files (config, watchlist, state)."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

WATCHLIST_HEADER = """\
# Your watchlist. Edit it here on GitHub or send commands to your Telegram bot (/help).
#
# settings:
#   resale_factor  what you expect to sell for, as a share of the Marktplaats median: 0.85 = 85%, 0.5 = 50%
#   min_margin     the suggested max bid always leaves at least this margin at that price:
#                  profit as a share of what you pay (bid + premium + VAT + driving): 0.3 = 30%
#   margin_tiers   (optional) a different margin for cheaper things, by expected sale price per item:
#                  - {up_to: 50, min_margin: 0.3} = things selling for at most €50 need 30%, the rest min_margin
#   transport_margin (optional) lots too far to drive that a transporter brings (config.yml driving.transport)
#                  need this margin instead; the transport estimate is still a cost
#   min_profit     minimum profit in euros per item in the lot (x the number of items)
#   min_lot_profit minimum profit in euros for the whole lot, however few items (worth the drive)
#   monthly_goal   (optional) profit you aim for per month; the dashboard's Finance tab shows how far you are
#   capital_goal   (optional) working capital to build up (stock at cost + real profit); also on the Finance tab
#   transport_min_value (optional) only when the lot, or the lots collected at the same pickup together, sell
#                  for at least this (at resale_factor); cheaper ones keep margin_tiers
#
# items: one entry per thing you want to find
#   name               label used in messages and on the dashboard
#   keywords           search phrases; a lot matches when its title contains all words of one phrase
#   exclude            lots whose title contains any of these words are skipped
#   max_price          (optional) never suggest paying more than this in total (bid + premium + VAT)
#   market_price       (optional) your own resale value; skips the Marktplaats lookup
#   price_table        (optional) your own resale value per kind of thing: [{match: [hugo smoking], price: 250}],
#                      first matching entry wins, "unless: [pantalon]" skips it; skips the Marktplaats lookup
#   marktplaats_query  (optional) exact Marktplaats search to use for the resale value
#   min_margin         (optional) overrides the default above for this item
#   min_profit         (optional) minimum profit in euros per item for this item, instead of settings.min_profit
#   price_check        (optional) false = no Marktplaats price; the lot is shown for you to judge yourself
#   always_show        (optional) true = always on the dashboard: never hidden for margin, max bid, distance, age or
#                      defects (wine and spirits you share out among people you know; Diede 2026-11-11)
"""


def load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def save_watchlist(path: Path, data: dict) -> None:
    opts = {"sort_keys": False, "allow_unicode": True, "width": 100}
    body = (yaml.safe_dump({"settings": data.get("settings") or {}}, default_flow_style=False, **opts)
            + yaml.safe_dump({"items": data.get("items") or []}, default_flow_style=None, **opts))
    path.write_text(WATCHLIST_HEADER + "\n" + body, encoding="utf-8")


def load_json(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("%s unreadable, starting fresh", path)
    return {}


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def dashboard_url(config: dict) -> str | None:
    """Configured URL, or the GitHub Pages address of the repository this runs in."""
    url = ((config.get("dashboard") or {}).get("url") or os.environ.get("DASHBOARD_URL") or "").strip()
    if url:
        return url
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        if name.lower() == f"{owner.lower()}.github.io":
            return f"https://{owner.lower()}.github.io/"
        return f"https://{owner.lower()}.github.io/{name}/"
    return None


def github_output(key: str, value: str) -> None:
    """Pass a value to later workflow steps (no-op outside GitHub Actions)."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"{key}={value}\n")
