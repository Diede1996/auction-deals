"""Clothing only in bulk (Diede, 2026-12-05): single pieces in an ordinary auction ("Poloshirt, Lyle & Scott,
roodbruin, s" in Onlineveilingmeester's weekly 'Thuisbezorgveiling') are put up by the auction house to earn on
them, not cheap stock. Diede only wants clothing from a bankruptcy, overstock or closing-down sale, or sold as a
lot ("537x Scotch & Soda dames", "Partij diverse kleding", "plm 40 paar lederen schoenen")."""
from __future__ import annotations

import re

from .identify import quantity
from .util import normalize, token_in

CLOTHES_ITEMS = ("Clothing", "Suit / formalwear", "Outdoor jacket")  # the dashboard's 👕 Clothing tab
BULK_MIN = 5  # pieces in one lot

# in the lot title: a lot of things rather than one piece ("doos" alone is also "horloge inclusief doos")
_BULK_WORDS = ["partij", "partijen", "restpartij", "stocklot", "overstock", "restant", "restanten", "pallet",
               "palletten", "doos met", "doos inh", "dozen", "kist met", "kisten", "assortiment", "diverse", "divers",
               "gemengd", "gemengde", "bundel", "set van", "lot van", "collectie", "voorraad"]
_BULK_COUNT = re.compile(r"(?<![a-z0-9])(?:plm|ca|circa|ongeveer|ruim|meer dan|minimaal)\s+(\d{1,4})\b"
                         r"|(?<![a-z0-9])(\d{1,4})\s*(?:x|stuks|st|stk|paar|items|kledingstukken)(?![a-z0-9])")
# in the auction's name: where shops' stock is sold off
_STOCK_AUCTION = ["faillissement", "faillissementen", "failliet", "curator", "curatele", "overstock", "stock",
                  "stockverkoop", "restpartij", "restpartijen", "partij", "partijen", "liquidatie", "opheffing",
                  "bedrijfsbeeindiging", "beeindiging", "winkelbeeindiging", "winkelsluiting", "uitverkoop",
                  "voorraad", "winkelvoorraad", "winkelinventaris", "executie", "executieveiling", "boedel"]


def _has(words: list[str], text: str) -> bool:
    return any(token_in(w, text) if " " not in w else f" {normalize(w)} " in f" {text} " for w in words)


def bulk(title: str) -> bool:
    """The lot title says it holds several pieces (5 or more) or is a lot ("partij", "doos", "plm 40 paar")."""
    t = normalize(title)
    if quantity(title) >= BULK_MIN or _has(_BULK_WORDS, t):
        return True
    return any(int(n) >= BULK_MIN for m in _BULK_COUNT.finditer(t) for n in m.groups() if n)


def stock_auction(auction: str) -> bool:
    """The auction sells off a shop's or brand's stock: bankruptcy, overstock, closing down, liquidation."""
    return _has(_STOCK_AUCTION, normalize(auction))


def wanted(title: str, auction: str) -> bool:
    """A clothing lot Diede wants to see: a lot of pieces, or anything from a bankruptcy/overstock auction."""
    return bulk(title) or stock_auction(auction)
