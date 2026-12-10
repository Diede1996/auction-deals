"""Work out *what exactly* a lot is, so Marktplaats is searched for that item and nothing else.

"Beeldscherm 27 inch SAMSUNG S27C366EAU" is a Samsung S27C366EAU, not "a 27 inch monitor": comparing it
with every monitor on Marktplaats gives prices of other monitors. So:

- model_code()   finds the type number in a title ("S27C366EAU", "JR 3030T", "DX 460", "T440S"),
                 skipping specs such as 8GB, 18V, 27inch, i5 or 1080p;
- brand_in()     finds the brand ("samsung", "hp compaq" -> "compaq");
- plan_for()     turns that into Marktplaats searches plus the rules a listing must meet to count:
                 exact    the listing must name the same model (and brand, if the model code is short),
                 general  no type number in the title: category + brand + a few words (a rough price),
                 custom   the watchlist item has its own marktplaats_query;
- quantity()     reads "2 x", "Twee ..." or "- 3 stuks", so a lot of two monitors is worth two monitors.
- mac_plan()     Macs are told apart by chip and screen size ("MacBook Pro 16 M1 Max"), not a type number.
- phone_plan()   iPhones and Pixels by number and variant ("iPhone 13 Pro Max": not a 13 Pro or a 13).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Lot, WatchItem
from .util import normalize, phrase_in, token_in

# Words that say nothing about which product it is.
NOISE = set("""
met zonder en de het een van voor in op tot aan bij of als uit incl inclusief excl exclusief
with and the for of to from new nieuw nieuwe gebruikt used zgan zga ongebruikt nieuwstaat
partij restpartij voorraad diverse div divers kavel lot set stuks stuk st stk pcs x cm mm m kg gr g l ltr liter
v w watt gb tb inch type model merk bj bwjr bouwjaar ca circa oa etc zie foto fotos afbeelding afbeeldingen
maat size nr no art artikel serie series gen generatie generation
inc bv nv ltd gmbh corp corporation co nn
hd uhd fhd qhd lumen lm
zwart wit grijs zilver blauw rood groen bruin beige black white grey gray silver blue red
twee drie vier vijf zes zeven acht negen tien
ontbreekt ontbreken krasje kras krassen geen beschadigd beschadiging schade werkend werkt getest ongetest
compleet toebehoren accessoires voedingskabel stroomkabel kabel kabels adapter lader oplader afstandsbediening
heren dames man mannen vrouw vrouwen kinder kinderen ouderwetse vintage verschillende kleuren kleur
doos originele verpakking koffer opslag ram geheugen werkgeheugen processor hdd ssd ghz mhz hz
fles flessen fl cl kist krat bouteilles
""".split())

# Category words: they say what kind of thing it is, not which one. Listings may use any word of a group.
CATEGORIES = [
    ("monitor", "monitoren", "beeldscherm", "beeldschermen"),
    ("laptop", "laptops", "notebook", "notebooks"),
    ("koffiemachine", "koffiemachines", "koffieapparaat", "koffiezetapparaat", "espressomachine",
     "espressoapparaat", "volautomaat", "espresso machine"),
    ("colbert", "colberts", "blazer", "blazers", "jasje", "jasjes"),
    ("kostuum", "kostuums", "maatpak", "maatpakken"),
    ("smoking", "smokings"),
    ("kunstplant", "kunstplanten", "nepplant", "kunstboom", "kunstbomen"),
    ("kunstbloemen", "kunstbloem"),
    ("olijfboom", "olijfbomen"),
    ("airfryer", "heteluchtfriteuse"),
    ("computer", "pc", "desktop"),
    ("printer", "printers"),
    ("tablet", "tablets"),
    ("slagschroevendraaier", "slagschroevendraaiers", "slagschoevendraaier", "slagschroefmachine"),  # with a typo
    ("accu", "accus", "batterij", "battery", "akku"),
    ("robotstofzuiger", "robotstofzuigers", "robot stofzuiger", "stofzuigerrobot", "zuigrobot", "dweilrobot"),
    ("beamer", "beamers", "projector", "projectors"),
    ("robotmaaier", "robotmaaiers", "maairobot", "grasmaairobot"),
    ("wijn", "wijnen", "wine", "vin"),
]
_SPELLING = {"slagschoevendraaier": "slagschroevendraaier"}  # typos in lot titles, fixed in the Marktplaats search
# Laptops, computers and tablets of one brand range from € 50 to € 2.000: without a model, no price at all.
_NEEDS_MODEL = {CATEGORIES[1], CATEGORIES[10], CATEGORIES[12]} | {g for g in CATEGORIES if g[0] in ("robotstofzuiger", "beamer")}
# Words that say how a tool works, not which tool it is: "Hilti accu" is not a product.
_WEAK = {"accu", "accus", "snoerloos", "snoerloze", "draadloos", "draadloze", "elektrisch", "elektrische",
         "electric", "cordless"}
_CATEGORY_OF = {w: group for group in CATEGORIES for w in group}
# Kinds of wine, not a wine: a lot needs a name, region or year besides these to get a price.
_WINE_STYLE = {"wijn", "wijnen", "wine", "vin", "cava", "prosecco", "champagne", "rode", "witte", "rose", "rouge",
               "blanc", "brut", "droog", "droge", "zoet", "zoete", "huiswijn", "mousserend", "mousserende", "bubbels",
               "sekt", "frizzante", "spumante", "tafelwijn", "wijnpakket"}
# In a lot like "HP desktop met beeldscherm" these words name other things in the bundle.
_BUNDLE_WORDS = set(CATEGORIES[0] + CATEGORIES[1] + CATEGORIES[10] + CATEGORIES[11] + CATEGORIES[12])

BRANDS = """
acer aoc apple asus benq compaq dell eizo fujitsu gigabyte hp huawei iiyama lenovo lg medion microsoft msi nec
philips razer samsung sharp sony terra toshiba viewsonic xiaomi alienware hyundai panasonic canon epson brother
aeg bosch dewalt einhell festool fein flex hikoki hilti hitachi makita metabo milwaukee ryobi stanley worx
mafell kress skil kärcher karcher husqvarna stihl
braun breville delonghi gaggia jura kenwood kitchenaid krups lelit magimix melitta miele moulinex nespresso
rancilio saeco sage siemens smeg tefal thermomix vitamix dyson ninja cosori princess senseo bialetti rocket
profitec
dreame mova eureka ecovacs roborock irobot lefant zaco shark cecotec ultenic tineco rowenta
sonos bose sennheiser beyerdynamic jbl marshall nikon fujifilm dji gopro oke aigostar gardena honda
suitsupply boss boggi dsquared2 zara cavallaro oger
""".split()
MULTI_BRANDS = ["hugo boss", "de longhi", "la marzocco", "loro piana", "ralph lauren", "tommy hilfiger",
                "black decker", "van gils", "scotch soda", "g star"]
_BRANDS = set(BRANDS)

# Tokens that look like model codes but are specifications, versions or ordinals.
_SPEC_RE = re.compile(r"""^(?:
    \d+(?:gb|tb|mb|kb|gig)
  | \d{1,3}(?:v|vac|vdc|ah|hz|bar|psi|pk|u|h|m|l|cl|dl|t)
  | \d{1,2}(?:a|k|e|de|ste|th|st|nd|rd)
  | \d{1,5}(?:w|kw|wh|kwh|mah|ml|mg|g|gr|kg|mm|cm|dm|nm|rpm|lm|db|ms|fps|mp|mpx|mbps|gbps|mhz|ghz|ltr|inch
             |in|st|stk|stuks|pcs|delig|dlg|dlig|x|jr|jaar|min|sec|km|mtr|liter|persoons|pers)
  | \d{3,4}(?:p|i)
  | x\d{1,3}
  | \d+x\d+(?:x\d+)?(?:mm|cm|dm|m|mtr|inch|in)?        # sizes: 180x90cm, 60x60x5
  | (?:usb|hdmi|ddr|lpddr|gddr|wifi|cat|sata|pcie|bt|dp|mp|gen|rev|ver|nr|no|type|art|ean|sku|ip|pd|qc)\d{1,3}[a-z]?
  | i[3579](?:\d{3,5}[a-z]{0,2})?
  | r[3579](?:\d{3,4}[a-z]{0,2})?
  | a\d{4}
  | b0[a-z0-9]{8}                                      # Amazon numbers: "B0DFHW2JTT"
  | hdr\d{1,2}
  | \d+(?:th|st|nd|rd)gen
  | (?:19|20)\d{2}s?
)$""", re.X)

# After one of these words the next few numbers describe a processor or graphics card, not the product.
_CPU_WORDS = {"i3", "i5", "i7", "i9", "ryzen", "core", "celeron", "pentium", "athlon", "xeon", "snapdragon",
              "exynos", "atom", "amd", "intel", "gtx", "rtx", "geforce", "radeon", "quadro", "apple"}


@dataclass
class Rule:
    """A Marktplaats listing counts as comparable when its title matches one alternative of every group
    (and contains the model code, if there is one)."""
    groups: list[tuple[str, ...]]
    model: str | None = None  # squashed model code, e.g. "jr3030t"
    label: str = ""  # human readable, e.g. "makita jr 3030t"

    size: str | None = None  # screen size in inches the listing must mention ("16" or "10.5", not "16 GB")
    without: tuple[str, ...] = ()  # words the listing must not have ("pro" for a plain iPad)
    without_parts: tuple[str, ...] = ()  # nor anywhere inside a word ("machine" in "accuboormachine")
    gen_norm: bool = False  # read "Gen 2" and "15G2" as "g2" / "15 g2" first
    ram: str | None = None  # memory the listing must mention: "32" -> "32GB" / "32 GB"
    parts_ok: bool = False  # the lot is a battery, charger or keyboard itself: such listings count
    new_ok: bool = False  # the lot is new itself: new (shop) listings count
    kit: str | None = None  # cordless tool: "bare" (zonder accu) or "battery" (met accu); see battery_kit()
    specs: tuple | None = None  # a laptop's (memory GB, storage GB): listings that name other ones don't count

    def matches(self, title_norm: str) -> bool:
        if self.gen_norm:
            title_norm = gen_norm(title_norm)
        if self.ram and not re.search(rf"(?<![0-9]){self.ram} ?gb(?![a-z0-9])", title_norm):
            return False
        if self.model and not model_in(self.model, title_norm):
            return False
        if any(part in title_norm for part in self.without_parts):
            return False
        if self.size and not size_in(self.size, title_norm):
            return False
        if any(token_in(w, title_norm) for w in self.without):
            return False
        return all(any(phrase_in(alt, title_norm) for alt in group) for group in self.groups)


@dataclass
class SearchPlan:
    kind: str  # "exact", "general" or "custom"
    searches: list[str]  # Marktplaats searches, most specific first (at most two are sent)
    rules: list[Rule]  # tried in order on the combined search results
    model: str | None = None  # display form, e.g. "S27C366EAU"
    brand: str | None = None
    note: str = ""  # why the plan is what it is, shown on the dashboard
    rough: bool = False  # always a rough price, even when the rule has a number in it (Intel MacBook "16")
    options: tuple[str, ...] = ()  # what the lot says about its version, e.g. ("5g", "64gb"): in the first search

    @property
    def exact(self) -> bool:
        return self.kind in ("exact", "custom")


# ---------------------------------------------------------------- pieces


def is_brand(word: str) -> bool:
    w = normalize(word)
    return w in _BRANDS or w in MULTI_BRANDS


def is_spec(token: str) -> bool:
    return bool(_SPEC_RE.match(token))


def _mixed(token: str) -> bool:
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def model_in(code: str, text_norm: str) -> bool:
    """True if the (squashed) model code starts a word of the text, also when the text writes it with
    spaces or dashes: "jr3030t" matches "JR3030T", "JR 3030T" and "JR-3030T"; "dx460" matches "DX 460"
    but not "DX 4600"."""
    code = code.replace(" ", "")
    tokens = text_norm.split()
    for i in range(len(tokens)):
        joined = ""
        for j in range(i, min(len(tokens), i + 4)):
            joined += tokens[j]
            if joined.startswith(code):
                rest = joined[len(code):]
                return not (rest and code[-1].isdigit() and rest[0].isdigit())
            if not code.startswith(joined):
                break
    return False


_NOT_INCHES = {"gb", "tb", "g", "gig", "ram", "core", "cores", "gpu", "cpu", "x", "stuks", "mp", "mm", "cm", "w"}
_INCH_RE = re.compile(r"(?<![A-Za-z\d.,])(\d{2})(?:[.,]\d)?\s*(?:\"|”|“|″|''|-?\s?inch\b|-?\s?in\b|-?\s?zoll\b)", re.I)


def size_in(size: str, text_norm: str) -> bool:
    """The listing mentions this screen size: "16 inch" or "16" yes, "16 GB" no. "10.5" is written
    "10.5", "10,5" or "10.5-inch", which normalise to "10 5"."""
    tokens = text_norm.split()
    whole, _, frac = size.partition(".")
    for i, tok in enumerate(tokens):
        if frac:
            if tok == whole and i + 1 < len(tokens) and tokens[i + 1] in (frac, f"{frac}inch"):
                nxt = tokens[i + 2] if i + 2 < len(tokens) else ""
                if nxt not in _NOT_INCHES:
                    return True
            continue
        if tok in (size, f"{size}inch"):
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            if nxt not in _NOT_INCHES:
                return True
    return False


def inches(title: str) -> str | None:
    """'MacBook Pro 16”' -> '16', '15.6 inch' -> '15'."""
    m = _INCH_RE.search(title or "")
    return m.group(1) if m else None


_MAC_LINES = ["macbook air", "macbook pro", "mac mini", "mac studio", "mac pro", "imac", "macbook"]
_CHIP_RE = re.compile(r"(?<![a-z0-9])m([1-5])(?: (pro|max|ultra))?(?![a-z0-9])")
_INTEL_RE = re.compile(r"(?<![a-z0-9])(i[3579]|intel|core|xeon)(?![a-z0-9])")


_MAC_CPU_RE = re.compile(r"(?<![a-z0-9])(i[3579])(?![a-z0-9])")


def mac_ram(text_norm: str) -> str | None:
    """"32 GB RAM, 1 TB" -> "32"; "16GB 512GB" -> "16" (memory comes before storage; Macs have at least 128 GB
    storage)."""
    m = re.search(r"(?<![0-9])(8|16|18|24|32|36|48|64|96) ?gb(?: (?:ram|geheugen|werkgeheugen|memory|unified))?(?![a-z0-9])",
                  text_norm)
    return m.group(1) if m else None


def mac_plan(title: str) -> SearchPlan | None:
    """Macs have no type number in lot titles; what sets the price is the line, the chip or processor, the screen
    size and the memory.
    "MacBook Pro 16, M1 Max, 32 GB" -> listings that say macbook pro + 16 inch + m1 max (+ 32 GB when there are
    enough of those): exact;
    "MacBook Pro 16 Core i7 9th Gen, 32 GB RAM" -> MacBook Pro 16 listings with an i7 (+ 32 GB), not i9: a rough price,
    as storage and years vary."""
    t = normalize(title)
    line = next((ln for ln in _MAC_LINES if re.search(rf"(?<![a-z0-9]){ln}(?![a-z0-9])", t)), None)
    if not line:
        return None
    size = inches(title)
    ram = mac_ram(t)
    base = [(w,) for w in line.split()]
    shown = line.replace("macbook", "MacBook").replace("imac", "iMac").replace("mac ", "Mac ")
    shown = " ".join(w if w[0].isupper() else w.title() for w in shown.split())
    chip = _CHIP_RE.search(t)
    if chip:
        name = "m" + chip.group(1) + (f" {chip.group(2)}" if chip.group(2) else "")
        groups = base + [(w,) for w in name.split()]
        rules = []
        if size and ram:
            rules.append(Rule(groups, size=size, ram=ram, label=f"{line} {size} {name} {ram}gb"))
        if size:
            rules.append(Rule(groups, size=size, label=f"{line} {size} {name}"))
        rules.append(Rule(groups, label=f"{line} {name}"))
        searches = list(dict.fromkeys([f"{line} {size} {name}" if size else f"{line} {name}", f"{line} {name}"]))
        return SearchPlan("exact", searches, rules, model=f"{shown}{' ' + size if size else ''} {name.upper()}",
                          brand="apple", note=f"exact: {line} {size + ' inch ' if size else ''}{name}"
                          + (f" ({ram} GB if enough listings say so)" if ram else ""))
    intel = _INTEL_RE.search(t)
    year = re.search(r"(?<![0-9])(20[12][0-9])(?![0-9])", t)
    if not (intel or year):
        return None
    cpu = _MAC_CPU_RE.search(t)
    if cpu:  # "Core i7": an i7, not an i9 or an i5
        which, what = (cpu.group(1),), cpu.group(1)
    elif year:
        which, what = (year.group(1),), year.group(1)
    else:
        which, what = ("intel", "i5", "i7", "i9", "2016", "2017", "2018", "2019", "2020"), "intel"
    rules = []
    if ram:
        rules.append(Rule(base + [which], size=size, ram=ram, label=" ".join(x for x in (line, size, what, f"{ram}gb") if x)))
    rules.append(Rule(base + [which], size=size, label=" ".join(x for x in (line, size, what) if x)))
    # listings rarely say "intel": search the line and size, the rule keeps the Intel ones
    searches = [" ".join(x for x in (line, size, what if what != "intel" else None) if x)]
    searches.append(f"{line} {size}" if size and what != "intel" else f"{line} intel")
    searches = list(dict.fromkeys(searches))
    return SearchPlan("general", searches, rules, brand="apple", rough=not year,
                      note=(f"Intel {shown}{' ' + size if size else ''} {what if what != 'intel' else ''}"
                            f"{' ' + ram + ' GB' if ram else ''}: a rough price, storage and years vary")
                      .replace("  ", " ") if not year else f"{line} {year.group(1)}")


# iPads: line, generation, chip and screen size set the price; lot titles rarely have a type number
_IPAD_RE = re.compile(r"(?<![a-z0-9])ipad(?: (pro|air|mini))?(?![a-z0-9])")
_IPAD_SIZE_RE = re.compile(r"(?<![\d.,])(7[.,]9|8[.,]3|9[.,]7|10[.,][259]|11|12[.,]9|13)(?:[.,]0)?\s*"
                           r"(\"|”|“|″|''|-?\s?inch\b|-?\s?in\b|-?\s?zoll\b)?", re.I)
_IPAD_GEN_RE = re.compile(r"(?<![0-9])(\d{1,2}) ?(?:e|ste|de|th|st|nd|rd)? ?(?:gen|generatie|generation)\b")
# generation -> year it came out, for listings that give the year instead
_IPAD_YEARS = {"ipad": {5: 2017, 6: 2018, 7: 2019, 8: 2020, 9: 2021, 10: 2022, 11: 2025},
               "ipad air": {2: 2014, 3: 2019, 4: 2020, 5: 2022},
               "ipad mini": {4: 2015, 5: 2019, 6: 2021, 7: 2024}}
# sizes that pin one model on their own
_IPAD_UNIQUE = {("ipad pro", "10.5"), ("ipad pro", "9.7"), ("ipad air", "10.5")}


def ipad_size(title: str, line: str) -> str | None:
    """"iPad Pro 10,5 inch" -> "10.5"; "iPad Pro 11" -> "11" (for a plain iPad, 11 is the generation)."""
    for m in _IPAD_SIZE_RE.finditer(title or ""):
        size = m.group(1).replace(",", ".")
        if "." in size or m.group(2) or line in ("ipad pro", "ipad air"):
            return size
    return None


def ipad_plan(title: str) -> SearchPlan | None:
    """"iPad Pro 10,5 inch" -> listings that say ipad pro + 10.5; "iPad 6th Gen." -> plain iPads (not Pro, Air
    or mini) of the 6th generation or 2018; "Apple iPad Air 5 64GB" -> iPad Air 5. A line without generation,
    chip, year or a telling size ("iPad Pro") is a rough price."""
    t = normalize(title)
    m = _IPAD_RE.search(t)
    if not m:
        return None
    line = "ipad" + (f" {m.group(1)}" if m.group(1) else "")
    base: list[tuple[str, ...]] = [(w,) for w in line.split()]
    without = () if m.group(1) else ("pro", "air", "mini")
    size = ipad_size(title, line)
    chip = _CHIP_RE.search(t)
    gen_m = _IPAD_GEN_RE.search(t)
    gen = int(gen_m.group(1)) if gen_m else None
    if gen is None and not chip:  # "iPad Air 5", "iPad 9": the number right after the line
        after = re.match(r" (\d{1,2})(?![0-9])", t[m.end():])
        if after and not (size and size.split(".")[0] == after.group(1)):
            gen = int(after.group(1))
    year_m = re.search(r"(?<![0-9])(20[12][0-9])(?![0-9])", t)
    year = int(year_m.group(1)) if year_m else _IPAD_YEARS.get(line, {}).get(gen)
    shown = line.replace("ipad", "iPad").replace(" pro", " Pro").replace(" air", " Air").replace(" mini", " mini")

    which: tuple[str, ...] | None = None
    if chip:
        name = "m" + chip.group(1)
        which, what = (name,), name.upper()
    elif gen:
        which = (f"{gen}e gen", f"{gen}th gen", f"{gen}e generatie", f"{gen}de generatie", f"{gen} generatie",
                 f"{gen}th generation", f"{line} {gen}") + ((str(year),) if year else ())
        what = f"{gen}th gen"
    elif year:
        which, what = (str(year),), str(year)
    if which:
        rules = ([Rule(base + [which], size=size, without=without, label=f"{line} {size} {which[0]}")] if size else []) \
            + [Rule(base + [which], without=without, label=f"{line} {which[-1] if gen and not chip else which[0]}")]
        searches = [f"{line} {gen}" if gen and not chip else f"{line} {which[0]}"]
        if year and gen and not chip:
            searches.append(f"{line} {year}")
        return SearchPlan("exact", searches, rules, model=f"{shown}{' ' + size if size else ''} {what}", brand="apple",
                          note=f"exact: {shown}{' ' + size + ' inch' if size else ''} {what}")
    if size:
        rule = Rule(base, size=size, without=without, label=f"{line} {size}")
        exact = (line, size) in _IPAD_UNIQUE
        return SearchPlan("exact" if exact else "general", [f"{line} {size}"], [rule],
                          model=f"{shown} {size}" if exact else None, brand="apple", rough=not exact,
                          note=f"exact: {shown} {size} inch" if exact else f"{shown} {size} inch: a rough price, generations vary")
    return None


# Phones: an iPhone or Pixel is named by number and variant ("iPhone 13 Pro Max 256GB"); "iPhone 13" listings
# must not be a Pro, Mini or Max. Screens, batteries and back covers sold under the phone's name don't count.
_IPHONE_PLAN_RE = re.compile(r"(?<![a-z0-9])iphone ?(se|xs|xr|x|\d{1,2})(e)?(?: ?(pro max|pro|plus|max|mini))?(?![a-z0-9])")
_PIXEL_RE = re.compile(r"(?<![a-z0-9])pixel ?(\d{1,2})(a)?(?: ?(pro xl|pro fold|pro|xl))?(?![a-z0-9])")
_PHONE_VARIANTS = ("pro", "max", "plus", "mini", "xl", "fold")
PHONE_PARTS = ("scherm", "display", "lcd", "batterij", "accu", "backcover", "achterkant", "icloud", "simlock",
               "moederbord", "camera")


def phone_plan(title: str) -> SearchPlan | None:
    """"Apple iPhone 13 Pro Max 256GB" -> listings that say iphone 13 + pro max (+ 256 GB, see with_options()):
    exact; "iPhone SE 2020" -> iPhone SE listings that say 2020 or 2nd gen. "iPhone SE" alone
    is a rough price (three generations look the same in a title)."""
    t = normalize((title or "").replace("+", " plus "))
    m = _IPHONE_PLAN_RE.search(t)
    pixel = None if m else _PIXEL_RE.search(t)
    if not (m or pixel):
        return None
    if m:
        number, e, variant = m.group(1), m.group(2) or "", m.group(3) or ""
        line, model, shown = "iphone", f"iphone{number}{e}", f"iPhone {number.upper() if number[0] in 'sx' else number}{e}"
    else:
        number, e, variant = pixel.group(1), pixel.group(2) or "", pixel.group(3) or ""
        line, model, shown = "pixel", f"pixel{number}{e}", f"Pixel {number}{e}"
    without = tuple(v for v in _PHONE_VARIANTS if v not in variant.split()) + PHONE_PARTS
    if m and not e and number.isdigit():
        without += (f"{number}e",)  # iPhone 16 is not a 16e
    if pixel and not e:
        without += (f"{number}a",)  # Pixel 6 is not a 6a
    groups: list[tuple[str, ...]] = [(w,) for w in variant.split()]
    label = " ".join(x for x in (line, number + e, variant) if x)
    if number == "se":
        rest = t[m.end():]
        if re.match(r" ?(?:2020|2 ?(?:e|nd|de)?(?: gen| generatie| generation)?(?![0-9]))", rest):
            which = ("2020", "2e gen", "2nd gen", "2de gen", "2e generatie", "2 gen", "se 2")
        elif re.match(r" ?(?:2022|3 ?(?:e|rd|de)?(?: gen| generatie| generation)?(?![0-9]))", rest):
            which = ("2022", "3e gen", "3rd gen", "3de gen", "3e generatie", "3 gen", "se 3")
        else:
            rule = Rule([("iphone",), ("se",)], without=without, label="iphone se")
            return SearchPlan("general", ["iphone se"], [rule], brand="apple", rough=True,
                              note="iPhone SE without a year: a rough price, three generations look the same")
        groups.append(which)
        label = f"iphone se {which[0]}"
        shown = f"iPhone SE {which[0]}"
    rules = [Rule(list(groups), model=model if number != "se" else None, without=without, label=label)]
    if number == "se":
        for r in rules:
            r.groups = [("iphone",), ("se",)] + r.groups
    search = label if number != "se" else f"iphone se {which[0]}"
    return SearchPlan("exact", [search], rules, model=f"{shown} {variant.title()}".strip(),
                      brand="apple" if m else "google",
                      note=f"exact: {shown} {variant.title()}".strip())


# HP and Lenovo name a laptop or PC by line, model and generation: "ZBook Firefly 14 G10", "EliteBook 840 G5",
# "ThinkBook 15 G2 ITL", "ThinkPad T14 Gen 2". The generation alone ("G10") says nothing.
_GEN_TOKEN = re.compile(r"g(\d{1,2})")
_ORDINAL = re.compile(r"\d+(?:th|st|nd|rd|e|de|ste)")


def gen_norm(text_norm: str) -> str:
    """Write generations one way: "gen 2" / "gen2" -> "g2", "15g2" -> "15 g2" (but "13th gen" is a processor)."""
    toks, out, i = text_norm.split(), [], 0
    while i < len(toks):
        t = toks[i]
        m = re.fullmatch(r"(1[0-8])g(\d{1,2})", t)
        if m:
            out += [m.group(1), "g" + m.group(2)]
        elif t in ("gen", "generation") and i + 1 < len(toks) and re.fullmatch(r"\d{1,2}", toks[i + 1]) \
                and not (out and _ORDINAL.fullmatch(out[-1])):
            out.append("g" + toks[i + 1])
            i += 1
        elif re.fullmatch(r"gen(\d{1,2})", t):
            out.append("g" + t[3:])
        else:
            out.append(t)
        i += 1
    return " ".join(out)


def _gen_tokens(text: str) -> list[str]:
    return gen_norm(normalize(_INCH_RE.sub(lambda m: f" {m.group(1)}inch ", text or ""))).split()


# Lines that name a laptop or PC without a number ("ZBook Firefly G10"); their brand stays out of the search
_GEN_LINES = {"zbook", "elitebook", "probook", "elitedesk", "prodesk", "thinkpad", "thinkbook", "thinkcentre", "ideapad",
              "latitude", "optiplex", "precision", "vostro", "inspiron", "yoga", "legion", "pavilion", "envy", "spectre",
              "omen", "victus", "firefly", "fury", "studio", "power", "carbon", "elite", "pro"}
_PC_BRANDS = {"hp", "lenovo", "dell", "fujitsu", "acer", "asus", "microsoft", "compaq", "toshiba", "medion", "msi"}


def _generation(title: str) -> SearchPlan | None:
    tokens = _gen_tokens(title)
    gi = next((i for i, t in enumerate(tokens) if i and _GEN_TOKEN.fullmatch(t)), None)
    if gi is None:
        return None
    size = inches(title)
    words: list[str] = []
    brand = None
    j = gi - 1
    while j >= 0 and len(words) < 3:
        tok = tokens[j]
        if tok in _BRANDS:
            brand = tok
            break
        if tok in NOISE or category(tok) or tok in _CPU_WORDS:
            break
        if re.fullmatch(r"1[0-8](?:inch)?", tok):  # "ZBook Studio 16 G10", "ThinkBook 15 G2": the screen size
            size = size or tok.replace("inch", "")
        elif (tok.isdigit() and len(tok) == 3) or (tok.isalpha() and len(tok) >= 3) \
                or re.fullmatch(r"[a-z]{1,3}\d{1,4}[a-z]{0,2}", tok):  # "Dreame L10s Ultra Gen 3"
            words.insert(0, tok)  # "elitebook 840", "zbook firefly", "thinkpad t14", "x1 carbon"
        else:
            break
        j -= 1
    if not words:
        return None
    if not brand and not any(any(c.isdigit() for c in w) or w in _GEN_LINES for w in words):
        return None  # "Ultra Gen 3" alone is no model: which brand and line is it?
    gen = tokens[gi]
    groups: list[tuple[str, ...]] = [(w,) for w in words] + [(gen,)]
    if all(w.isdigit() for w in words):  # "HP 250 G8": the brand is part of the name
        if not brand:
            return None
        groups.insert(0, (brand,))
        words = [brand] + words
    elif brand and brand not in _PC_BRANDS:  # "Dreame L10s Ultra G3": a Dreame, searched with the brand
        groups.insert(0, (brand,))
        words = [brand] + words
    name = " ".join(words)
    # without the size in the listing is fine, with another size is not ("ThinkBook 14 G2" for a 15 G2)
    other_sizes = tuple(f"{o} {gen}" for o in range(10, 19) if str(o) != size) if size else ()
    rules = ([Rule(groups, size=size, label=f"{name} {size} {gen}", gen_norm=True)] if size else []) + \
        [Rule(groups, label=f"{name} {gen}", gen_norm=True, without_parts=other_sizes)]
    shown = " ".join(("HP" if w == "hp" else w.title()) if w.isalpha() else w.upper() for w in words) + \
        (f" {size}" if size else "") + f" {gen.upper()}"
    for a, b in (("Zbook", "ZBook"), ("Elitebook", "EliteBook"), ("Probook", "ProBook"), ("Elitedesk", "EliteDesk"),
                 ("Prodesk", "ProDesk"), ("Thinkbook", "ThinkBook"), ("Thinkpad", "ThinkPad"), ("Ideapad", "IdeaPad")):
        shown = shown.replace(a, b)
    searches = list(dict.fromkeys(r.label for r in rules))
    if brand and brand not in _PC_BRANDS:  # listings write "Dreame L10s Ultra Gen 3", not "G3"
        searches = [re.sub(rf"\b{gen}$", "gen " + gen[1:], q) for q in searches]
    return SearchPlan("exact", searches, rules, model=shown, brand=brand,
                      note=f"exact: {shown}")


def generation_plan(title: str, description: str = "") -> SearchPlan | None:
    """"HP ZBook Firefly G10 14”" -> listings that say zbook + firefly + g10 + 14 inch (exact), not a ZBook Fury
    16 G10; "HP EliteBook 840 G5" -> elitebook + 840 + g5. When only the description has it ("Laptop Lenovo
    ThinkBook" + "type: 15 g2 itl"), the line comes from the title and size and generation from the description."""
    plan = _generation(title)
    if plan or not description:
        return plan
    d = _gen_tokens(description[:200])
    gi = next((i for i, t in enumerate(d) if _GEN_TOKEN.fullmatch(t)), None)
    if gi is None:
        return None
    t = normalize(title).split()
    line = [w for w in t if w.isalpha() and len(w) >= 3 and w not in NOISE and w not in _BRANDS and not category(w)
            and w not in _CPU_WORDS][:2]
    if not line:
        return None
    before = [w for w in d[max(0, gi - 2):gi] if w not in NOISE and w not in line]
    brand = brand_in(title)
    plan = _generation(" ".join(([brand] if brand else []) + line + before + [d[gi]]))
    if plan:
        plan.note += " (size and generation from the lot description)"
    return plan


# A battery (with or without charger) is not a drill that comes with one.
_BATTERY_WORDS = ("accu", "batterij", "battery", "akku")
TOOL_PARTS = ("machine", "boor", "zaag", "slijp", "schroef", "schroev", "draaier", "moersleutel", "hamer", "tacker",
              "frees", "schuur", "lamp", "radio", "stofzuig", "zuiger", "blazer", "trimmer", "maaier", "combiset", "combo")
_VOLT_RE = re.compile(r"(?<![\d.,])(\d{1,2}(?:[.,]\d)?)\s?(?:v|volt)\b", re.I)


def is_battery_lot(title: str) -> bool:
    t = normalize(title)
    return any(token_in(w, t) for w in _BATTERY_WORDS) and not any(part in t for part in TOOL_PARTS)


# Cordless tools come bare ("zonder accu", "body", "solo", Makita DDF484Z/ZJ) or with batteries ("met 2 accu's",
# "5.0Ah", Makita DDF484RTJ). A bare lot is worth far less than one with batteries, so it is only compared with bare
# listings, and a lot with batteries only with listings that have them (Diede, 25 Nov 2026: a "MAKITA DDF484 zonder
# accu" lot was priced on listings with a 3Ah battery).
KIT_ITEMS = {"power tools", "garden tools"}
_NO_BATTERY = re.compile(
    r"(?<![a-z])(?:zonder|excl\.?|exclusief|excluding|geen|without|no)\s+(?:de\s+|2\s+|twee\s+)?"
    r"(?:(?:lader|oplader|charger)\s*(?:en|of|&|/|,|\+)\s*)?(?:accu|akku|batterij|batterie|batter(?:y|ies))"
    r"|(?:accu|akku|batterij|battery)(?:'?s)?(?:\s*(?:en|&|/|\+)\s*(?:op)?lader)?\s+(?:niet|not)\s+"
    r"(?:inbegrepen|meegeleverd|bijgeleverd|inclusief|included)")
_BODY = re.compile(r"(?<![a-z])(?:body|solo|naked|tool only|body only|kale machine|losse machine)(?![a-z])")
_CORDLESS = re.compile(r"(?<![a-z])(?:accu|akku|lxt|xgt|cxt|li-?ion)|(?<![0-9])(?:10\.8|12|14\.4|18|36|40)\s*v(?![a-z])")
_WITH_BATTERY = re.compile(
    r"(?:(?<![a-z])(?:met|incl\.?|inclusief|including|with|en)|\+|&)\s*(?:\d+\s*x?\s*|twee\s+|een\s+)?"
    r"(?:\d+(?:[.,]\d)?\s*ah\s+)?(?:accu|akku|batterij|batter(?:y|ies)|(?:op)?lader|charger)"
    r"|(?<![a-z0-9])\d+(?:[.,]\d)?\s*ah(?![a-z])|(?<![a-z0-9])\d\s*x\s*(?:accu|akku)|(?:accu|akku)'?s(?![a-z])")
_MAKITA_CODE = re.compile(r"(?<![a-z0-9])[a-z]{2,4}\d{3}[a-z]?(z[jk]?|r[a-z0-9]{1,3}|s[a-z][a-z0-9]{0,2})(?![a-z0-9])")

# Kit and packaging suffixes that private sellers often leave out: "Makita DGP180Z" is sold as "Makita DGP180",
# "DeWalt DWH161N" as "DeWalt DWH161". The lot's own type number with such a suffix found too few listings (funnel
# 3 Dec 2026: DGP180Z, DCL180ZB, DVC560Z, DMP180Z, DWH161N without a price). The base number matches every variant
# (model_in reads it as the start of a word); the suffix still says bare or with batteries, so the kit rule keeps
# bare and battery listings apart.
_KIT_SUFFIX = {
    "makita": re.compile(r"^([a-z]{2,4}\d{3,4}[a-z]?)(z|zj|zk|zb|zw|zjx\d?|zx\d?|j|rtj|rfj|rmj|rte|rfe|rme|rt|rf|rm"
                         r"|sfe|sfj|sae|sye|sme)$"),
    "dewalt": re.compile(r"^(d[a-z]{1,3}\d{3,4}[a-z]?)(n|nt|p1|p2|p3|m1|m2|m3|d1|d2|e1|e2|l2|h2|t2|x2|s2)(?:xj|qw|gb)?$"),
}
_BARE_SUFFIX = re.compile(r"^(?:z|zj|zk|zb|zw|zjx\d?|zx\d?|j|n|nt)$")


def split_kit_suffix(brand: str | None, squashed: str) -> tuple[str, str | None]:
    """("dgp180", "bare") for Makita "dgp180z"; ("dga504", "battery") for "dga504rtj"; (code, None) otherwise."""
    pattern = _KIT_SUFFIX.get((brand or "").split()[0] if brand else "")
    m = pattern.match(squashed) if pattern else None
    if not m:
        return squashed, None
    return m.group(1), ("bare" if _BARE_SUFFIX.match(m.group(2)) else "battery")


def _kit_from_codes(t: str) -> str | None:
    """A Makita or DeWalt type number with a kit suffix in the text: "DCL180ZB" -> bare, "DCD796P2" -> battery."""
    for brand in _KIT_SUFFIX:
        if brand in t:
            for tok in re.findall(r"[a-z0-9]+", t):
                base, kit = split_kit_suffix(brand, tok)
                if kit:
                    return kit
    return None


def battery_kit(text: str, item_name: str | None = None) -> str | None:
    """"bare" for a cordless tool without battery, "battery" for one with, None when the text doesn't say (or it's
    not a cordless tool). item_name: only for power and garden tools ("Nikon D7000 body" is a camera without lens)."""
    if item_name is not None and item_name.strip().lower() not in KIT_ITEMS:
        return None
    t = (text or "").lower()
    if _NO_BATTERY.search(t):
        return "bare"
    if _WITH_BATTERY.search(t):
        return "battery"
    if "makita" in t:  # Makita's kit code: DDF484Z / ZJ = bare, DDF484RTJ / SFE = with batteries and charger
        for m in _MAKITA_CODE.finditer(t):
            return "bare" if m.group(1).startswith("z") else "battery"
    kit = _kit_from_codes(t)  # "DCL180ZB" (Makita, black), "DWH161N" (DeWalt): bare; "DCD796P2": with batteries
    if kit:
        return kit
    if _BODY.search(t) and (_CORDLESS.search(t) or item_name):
        return "bare"
    return None


def listing_kit(title: str, desc: str = "") -> str | None:
    """A cordless-tool listing's kit: its title says it, else its description."""
    return battery_kit(title, "power tools") or battery_kit(desc or "", "power tools")


def kit_compares(lot_kit: str | None, other: str | None) -> bool:
    """A bare lot never compares with a listing that has batteries, and the other way round."""
    return not lot_kit or not other or lot_kit == other


# A listing that sells only a battery, charger or keyboard for the device: "Hilti B22 5.2 Accu", "Dell Laptop Accu",
# "Origineel Surface Pro Toetsenbord". What comes after "met", "+", a comma or a dash is what's included, so
# "Boorhamer met accu" and "Surface Pro 3 | i5 | Pen + Toetsenbord" are the device.
_PART_WORDS = ("accu", "akku", "batterij", "battery", "lader", "charger", "toetsenbord", "keyboard", "typecover",
               "koffer", "inlay")
_CASE_WORDS = ("koffer", "inlay")
_PART_TOKENS = ("type cover", "adapter", "voeding", "power supply")
_INCLUDED = re.compile(r"\([^)]*\)?|\s(?:met|incl\.?|inclusief|en|with|and|\+|&|-|\|)\s.*$|[,|].*$", re.I)
_WITHOUT_RE = re.compile(r"(?<![a-z0-9])(?:zonder|excl|exclusief|geen|without|excluding)\s+[a-z0-9]+")


def is_part_listing(title: str, battery_ok: bool = False) -> bool:
    """battery_ok: the listing names the tool's own model ("Makita DTM52ZJX2 18V accu LXT Multitool"), so a battery
    or charger in it comes with the tool; an empty case ("Gereedschapskoffer - DTM52ZJX2") still doesn't count."""
    head = _WITHOUT_RE.sub(" ", normalize(_INCLUDED.sub(" ", title or "")))
    # "Accu vetspuit", "accu boormachine": accu says how the tool works ("Accu Makita 18V" is a battery)
    head = re.sub(r"(?<![a-z0-9])(?:accu|akku)\s+([a-z]{4,})", lambda m: m.group(0) if m.group(1) in _BRANDS
                  or m.group(1) in NOISE or any(w in m.group(1) for w in _PART_WORDS) else " ", head)
    if any(part in head for part in TOOL_PARTS):
        return False
    words = _CASE_WORDS if battery_ok else _PART_WORDS
    return any(w in head for w in words) or (not battery_ok and any(token_in(w, head) for w in _PART_TOKENS))


# "| Nieuw", "nieuw in doos", "sealed": a new item in a shop, not a used one. "Zo goed als nieuw" and "met nieuwe accu"
# are used.
_NEW_WORDS = {"nieuw", "new", "sealed", "geseald", "ongeopend", "nib"}
_NOT_NEW_BEFORE = {"als", "as", "like", "bijna", "zo", "nagenoeg", "vrijwel"}
_NOT_NEW_AFTER = {"staat", "condition", "prijs", "accu", "accus", "batterij", "battery", "lader", "scherm", "display",
                  "model", "versie", "version"}


def says_new(title_norm: str) -> bool:
    toks = title_norm.split()
    for i, t in enumerate(toks):
        if t in _NEW_WORDS and (not i or toks[i - 1] not in _NOT_NEW_BEFORE) \
                and (i + 1 == len(toks) or toks[i + 1] not in _NOT_NEW_AFTER):
            return True
    return False


def voltage(title: str) -> tuple[str, ...] | None:
    """"Accu Makita 12V 1.9Ah" -> ways a listing writes 12 V: ("12v", "12 volt", "12 v")."""
    m = _VOLT_RE.search(title or "")
    if not m:
        return None
    value = m.group(1).replace(",", ".")
    try:
        if not 3 <= float(value) <= 60:  # tool batteries, not "230V"
            return None
    except ValueError:
        return None
    v = value.replace(".", " ")
    return (f"{v}v", f"{v} volt", f"{v} v")


def brand_in(title: str, before: int | None = None) -> str | None:
    """The brand named in the title; with `before`, the one closest before that token position
    ("HP COMPAQ LA2306x" -> "compaq")."""
    tokens = normalize(title).split()
    found: list[tuple[int, str]] = []
    for i, tok in enumerate(tokens):
        if tok in _BRANDS:
            found.append((i, tok))
    text = " ".join(tokens)
    for b in MULTI_BRANDS:
        m = re.search(rf"(?<![a-z0-9]){re.escape(b)}(?![a-z0-9])", text)
        if m:
            found.append((text[:m.start()].count(" "), b))
    if not found:
        return None
    if before is not None:
        earlier = [f for f in found if f[0] < before]
        if earlier:
            return max(earlier)[1]
    return min(found)[1]


def _cpu_skip(tokens: list[str]) -> set[int]:
    """Positions of processor/graphics specs: "i5 8250u", "ryzen 3 7320u", "gtx 1650"."""
    out, skip = set(), 0
    for i, tok in enumerate(tokens):
        if tok in _CPU_WORDS:
            out.add(i)
            skip = 3
        elif skip and (tok.isdigit() or _mixed(tok)):
            out.add(i)
            skip -= 1
        else:
            skip = 0
    return out


_PLATFORMS = {"m12", "m18", "m28"}
# Versions of one model that sell for different prices: "L10s Ultra" is not an "L10s Pro Ultra"
# a brand's other products: "Sonos One" is not a "Sonos Play:1", a "One SL" or a "2x One + Sub" bundle
_PRODUCT_LINES = {
    "sonos": ("one", "sl", "play", "sub", "beam", "arc", "five", "era", "move", "roam", "ray", "port", "amp",
              "connect", "playbar", "playbase", "symfonisk", "ace"),
}
_VARIANTS = ("pro", "ultra", "plus", "max", "mini", "air", "omni", "heat", "complete", "lite", "slim", "combo")  # Milwaukee: "M18" alone is every tool, battery and case of the 18 V range


# Bosch Professional series: the letters, then the voltage or power class and a number ("GCM 18V-216", "GWS 7-125")
_BOSCH_SERIES = {"gab", "gal", "gas", "gba", "gbh", "gcb", "gcl", "gcm", "gde", "gdr", "gds", "gdx", "ghg", "gho", "gkf",
                 "gkm", "gks", "gks", "gkt", "gli", "gll", "glm", "gml", "gmf", "gnh", "gof", "gop", "gpb", "gpl", "gro",
                 "gsa", "gsb", "gsr", "gst", "gta", "gtb", "gts", "gvs", "gws", "gxc", "gcy", "gsh", "gwx", "gex",
                 "gss", "gus", "gpo", "gdb", "gcg", "gmb", "gco"}


def model_code(title: str) -> tuple[str, int] | None:
    """(model as written, token position), e.g. ("jr 3030t", 1) for "Makita JR 3030T reciprozaag"."""
    tokens = normalize(_INCH_RE.sub(lambda m: f" {m.group(1)}inch ", title or "")).split()  # 16” is a size
    cpu = _cpu_skip(tokens)
    for i, tok in enumerate(tokens[:-2]):  # Bosch Professional: "GCM 18V-216 DC", "GBH 7-45 DE", "GSR 12V-35 HX"
        if tok in _BOSCH_SERIES and re.fullmatch(r"\d{1,2}v?", tokens[i + 1]) and re.fullmatch(r"\d{2,3}", tokens[i + 2]):
            return f"{tok} {tokens[i + 1]} {tokens[i + 2]}", i
    for i, tok in enumerate(tokens):
        prev = tokens[i - 1] if i else ""
        if (prev in _BRANDS or prev in _CATEGORY_OF) and i not in cpu and re.fullmatch(r"[a-z]\d{1,3}[a-z]?", tok) and tok not in _PLATFORMS:
            return tok, i  # right after the brand: "Dyson V8", "Xiaomi X20", "Sonos S5"
        if i in cpu or tok in _BRANDS or tok in NOISE or is_spec(tok):
            continue
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        short_prefix = (prev.isalpha() and 2 <= len(prev) <= 3 and prev not in NOISE and prev not in _BRANDS
                        and prev not in _CPU_WORDS and prev not in _CATEGORY_OF)
        if tok in _PLATFORMS:  # "M18 GG", "M18 FPD2": M18 is the battery range, the letters are the model
            if re.fullmatch(r"[a-z][a-z0-9]{1,5}", nxt) and nxt not in NOISE and nxt not in _BRANDS and not is_spec(nxt):
                return f"{tok} {nxt}", i
            continue
        if _mixed(tok) and len(tok) >= 3:
            if short_prefix and tok[0].isdigit():  # "JR 3030T"
                return f"{prev} {tok}", i - 1
            return tok, i
        if tok.isdigit() and len(tok) >= 2 and short_prefix and nxt not in _UNIT_WORDS:
            return f"{prev} {tok}", i - 1  # "DX 460", "PUA 25"
    return None


def distinctive(code: str) -> bool:
    """Long enough to identify the product without the brand ("s27c366eau" yes, "v277" no)."""
    squashed = code.replace(" ", "")
    return len(squashed) >= 5 and sum(c.isdigit() for c in squashed) >= 3 and any(c.isalpha() for c in squashed)


_UNIT_WORDS = {"inch", "cm", "mm", "m", "meter", "kg", "gr", "g", "gb", "tb", "mb", "v", "w", "watt", "x", "stuks",
               "st", "stk", "liter", "ltr", "l", "ml", "hz", "bar", "ah", "mah", "pk", "jaar", "dagen", "uur",
               "lumen", "lm"}

_WINE_LOT = re.compile(r"(?<![a-z])(?:wijn|wijnen|wine|vin|vins|cava|prosecco|champagne|flessen|fles)(?![a-z])")
_NUM_WORDS = {"twee": 2, "drie": 3, "vier": 4, "vijf": 5, "zes": 6, "zeven": 7, "acht": 8, "negen": 9, "tien": 10}


def _trailing_count(raw: str):
    """ "Colberts 40x" -> match for 40; None when the word before is a brand ("Robotmaaier Husqvarna, 415x"
    is the Automower 415X model, not 415 mowers)."""
    m = re.search(r"(?:^|\s)(\d{1,4})x\s*$", raw, re.I)
    if not m:
        return None
    before = normalize(raw[:m.start()]).split()
    return None if before and before[-1] in _BRANDS else m


def quantity(title: str) -> int:
    """How many items the lot title says it holds: "40x Colbert" -> 40, "2 x Kunstplant" -> 2,
    "Twee beeldschermen" -> 2, "Makita koffers - 2 stuks" -> 2, "Colberts (40x)" or "Colberts x40" -> 40,
    "Doos met 6 flessen Merlot" or "Merlot 6 x 75 cl" -> 6.
    Sizes such as "Tafel 180 x 90 cm" don't count. 1 when the title doesn't say."""
    t = normalize(title)
    if _WINE_LOT.search(t):  # "4x cava 4x wijn" is 8 bottles
        counts = [int(n) for n in re.findall(r"(?<![0-9a-z])(\d{1,3}) ?x (?!\d)", t)]
        if len(counts) > 1:
            return max(1, sum(counts))
    m = re.match(r"(?:ca |circa )?(\d{1,4}) ?x\b", t) or re.match(r"(?:ca |circa )?(\d{1,4}) (?:stuks|st|stk)\b", t)
    if m:
        return max(1, int(m.group(1)))
    m = re.match(r"(\d{1,2}) ([a-z]+)\b", t)
    if m and m.group(2) in _BRANDS and int(m.group(1)) > 1:
        return int(m.group(1))  # "2 Sonos One Gen 2 speakers"
    first = t.split(" ", 1)[0] if t else ""
    if first in _NUM_WORDS:
        return _NUM_WORDS[first]
    m = re.search(r"(?<![0-9a-z])(\d{1,4}|twee|drie|vier|vijf|zes|zeven|acht|negen|tien) (?:flessen|fles|fl|bottles"
                  r"|bouteilles)\b", t) \
        or re.search(r"(?<![0-9])(\d{1,4}) ?x ?(?:75|70|50|37 5|375|150) ?cl\b", t)
    if m:  # wine: "Doos met 6 flessen Merlot", "Kist met twee flessen wijn", "Merlot 6 x 75 cl"
        return _NUM_WORDS.get(m.group(1)) or max(1, int(m.group(1)))
    raw = title or ""
    m = (re.search(r"\((?:ca\.?\s*)?(\d{1,4})\s*(?:x|stuks|st\.?|stk)\s*\)", raw, re.I)  # "(40x)", "(40 stuks)"
         or re.search(r"(?:^|\s)x(\d{1,4})\s*$", raw, re.I)  # "Colberts x40"
         or _trailing_count(raw)  # "Colberts 40x", but not "Husqvarna, 415x" (a model)
         or re.search(r"\b(\d{1,4}) ?(?:stuks|stk)\b", t))
    if m:
        return max(1, int(m.group(1)))
    return 1


def category(word: str) -> tuple[str, ...] | None:
    return _CATEGORY_OF.get(normalize(word))


def useful_tokens(title: str) -> list[tuple[int, str]]:
    """Distinctive words of a lot title with their position (for general searches)."""
    raw = normalize(title).split()
    out, seen = [], set()
    for i, tok in enumerate(raw):
        if tok in NOISE or tok in seen or re.fullmatch(r"\d+x|x\d+", tok):  # "3x" = quantity
            continue
        if tok.isdigit():
            prev = raw[i - 1] if i else ""
            nxt = raw[i + 1] if i + 1 < len(raw) else ""
            # keep "iphone 13" / "ts 55", drop quantities and sizes like "2 x", "60 cm", "15,3"
            if nxt in NOISE or (len(tok) < 3 and not (prev.isalpha() and prev not in NOISE)):
                continue
        elif len(tok) < 2:
            continue
        seen.add(tok)
        out.append((i, tok))
    return out


# ---------------------------------------------------------------- the plan


def matched_keyword(item: WatchItem, title: str) -> str:
    text = normalize(title)
    return next((k for k in item.keywords if phrase_in(k, text)), item.keywords[0])


def plan_for(item: WatchItem, lot: Lot, extra_words: int = 3) -> SearchPlan | None:
    """How to look this lot up on Marktplaats. None when the title gives nothing to go on."""
    if item.marktplaats_query:
        q = normalize(item.marktplaats_query)
        rule = Rule([(w,) for w in q.split()], label=q)
        return SearchPlan("custom", [q], [rule], note="your own Marktplaats search (watchlist)")

    plan = _plan_for(item, lot, extra_words)
    if plan and plan.kind != "custom" and is_battery_lot(lot.title):
        for rule in plan.rules:
            rule.without_parts = tuple(dict.fromkeys(rule.without_parts + TOOL_PARTS))
    if plan:
        plan = with_options(plan, lot, item)
        parts_ok, new_ok = is_part_listing(lot.title), says_new(normalize(lot.title))
        toks = normalize(lot.title).split()
        others = tuple(w for b, words in _PRODUCT_LINES.items() if b in toks for w in words if w not in toks
                       and not (w == "one" and "play" in toks))  # "Play One" is the Play:1
        kit = battery_kit(lot.title, item.name) or battery_kit(getattr(lot, "description", "") or "", item.name)
        specs = lot_specs(lot, item)
        for rule in plan.rules:
            rule.parts_ok, rule.new_ok, rule.kit, rule.specs = parts_ok, new_ok, kit, specs
            if others:  # "Sonos One": no "Play One", "One SL" or "2x One + Sub" bundle
                rule.without = tuple(dict.fromkeys(tuple(rule.without) + others))
    return plan


# What a lot says about its version, in the title or else in the lot's own description: storage for phones and
# tablets ("64 GB, Scherm beschadigd"), memory for laptops and Macs ("16 GB RAM"), 5G for phones. Listings that
# say the same are tried first (then without), and the first Marktplaats search includes it ("galaxy a12 64gb").
_STORAGE_KIND = re.compile(r"(?<![a-z0-9])(?:iphone|ipad|galaxy(?! book)|pixel|oneplus|smartphones?|telefoons?|gsm"
                           r"|phones?|tablets?|tab|xiaomi|redmi|huawei|nokia|motorola|oppo|fairphone)(?![a-z0-9])")
_RAM_KIND = re.compile(r"(?<![a-z0-9])(?:macbook|imac|mac mini|mac studio|laptops?|notebooks?|thinkpad|thinkbook"
                       r"|ideapad|elitebook|probook|zbook|latitude|xps|inspiron|vostro|precision|surface|vivobook"
                       r"|zenbook|expertbook|travelmate|aspire|chromebook|ultrabook|galaxy book)(?![a-z0-9])")
_PHONE_KIND = re.compile(r"(?<![a-z0-9])(?:iphone|galaxy|pixel|oneplus|smartphones?|telefoons?|gsm|phones?|xiaomi"
                         r"|redmi|huawei|nokia|motorola|oppo|fairphone)(?![a-z0-9])")
_GB_RE = re.compile(r"(?<![0-9])(\d{1,4}) ?gb(?![a-z0-9])(?=((?: [a-z0-9]+){0,2}))")
_RAM_WORDS = re.compile(r"^ (?:ram|werkgeheugen|memory|unified|ddr\d?|lpddr\d?)\b")
_DISK_WORDS = re.compile(r"^ (?:opslag|storage|rom|intern|interne|ssd|hdd|emmc|flash|nvme|m 2|schijf|harde)\b")
# a label before the number: "Werkgeheugen: 16 GB", "Opslag: 512 GB" (not "8 GB RAM 256 GB": that RAM is the 8's)
_LABEL_BEFORE = re.compile(r"(?<!gb )(?<![a-z0-9])(?:(?P<ram>ram|werkgeheugen|memory|geheugen)|(?P<disk>opslag|opslagcapaciteit"
                           r"|storage|ssd|hdd|schijf|harde schijf|intern geheugen|interne opslag|rom)) $")
# graphics memory ("Radeon Pro 5300M 4GB", "RTX 3070 8 GB"), memory cards and maximums are not the device's own
_GPU_BEFORE = re.compile(r"(?<![a-z0-9])(?:(?:radeon|geforce|gtx|rtx|quadro|gpu|graphics|grafische kaart|videokaart|nvidia|arc)"
                         r"(?: (?![0-9]+ ?gb)[a-z0-9]+){0,3}|[0-9]{3,4}[mx]) $")
_GPU_AFTER = re.compile(r"^ (?:gddr\d?|vram|video|gpu)\b")
_CARD_BEFORE = re.compile(r"(?<![a-z0-9])(?:sd|micro ?sd|kaart|geheugenkaart|card|uitbreidbaar(?: tot)?|tot|usb"
                          r"|stick)(?: [a-z0-9]+)? $|(?<![a-z0-9])(?:maximaal|maximum|max(?:imaal|imum)? (?:ram|geheugen"
                          r"|werkgeheugen|memory|opslag)) $")
_CARD_AFTER = re.compile(r"^ (?:micro|sd|microsd|kaart|geheugenkaart|card|usb|stick)\b")
_STORAGE_SIZES = (16, 32, 64, 128, 256, 512)
_RAM_SIZES = (4, 8, 12, 16, 18, 24, 32, 36, 48, 64, 96)


def _gb_values(text_norm: str) -> list[tuple[int, str]]:
    """[(value, "ram" | "disk" | "mem" | "")] for every "NN GB" that is the device's own memory or storage.
    "mem" is "geheugen", which is memory in a laptop and storage in a phone."""
    out = []
    for m in _GB_RE.finditer(text_norm):
        before, after = text_norm[max(0, m.start() - 40):m.start()], m.group(2) or ""
        if _GPU_BEFORE.search(before) or _GPU_AFTER.match(after) or _CARD_BEFORE.search(before) \
                or _CARD_AFTER.match(after):
            continue
        label = _LABEL_BEFORE.search(before)
        if label:
            kind = "disk" if label.group("disk") else "mem" if label.group("ram") == "geheugen" else "ram"
        elif re.match(r"^ [a-z]+(?: [a-z]+)? \d", after):
            kind = ""  # "16 GB opslag 512 GB": that label belongs to the next number
        else:
            kind = "ram" if _RAM_WORDS.match(after) else "disk" if _DISK_WORDS.match(after) else ""
        out.append((int(m.group(1)), kind))
    return out


def storage_gb(text_norm: str) -> str | None:
    """Storage of a phone or tablet: "4GB RAM, 64GB" -> "64", "6/128GB" -> "128". None when the lot names more
    than one size ("Partij iPhone 8 64GB / 256GB") or none."""
    values = _gb_values(text_norm)
    said = {v for v, kind in values if kind == "disk" and v in _STORAGE_SIZES}
    rest = {v for v, kind in values if kind in ("", "mem") and v in _STORAGE_SIZES}
    best = said or rest
    return str(best.pop()) if len(best) == 1 else None


def ram_gb(text_norm: str) -> str | None:
    """Memory of a laptop: "8GB RAM, 256GB SSD" -> "8", "i5, 16GB, 512GB" -> "16" (memory comes first),
    "Radeon Pro 5300M 4GB, 16GB" -> "16" (the 4 GB is the graphics card's)."""
    values = _gb_values(text_norm)
    said = [v for v, kind in values if kind in ("ram", "mem") and v in _RAM_SIZES]
    if said:
        return str(said[0])
    rest = [v for v, kind in values if kind == "" and v in _RAM_SIZES]
    return str(rest[0]) if rest else None


# Laptops and Macs: a listing that names other memory or storage than the lot is another machine (Diede, 10 Dec
# 2026: a MacBook Pro 16 M1 Pro 16 GB / 500 GB was compared with 1 TB and 2 TB listings). "500 GB" and "512 GB" are
# the same disk, so storage is rounded to the size it is sold as; 1 TB = 1024 GB.
_DISK_SIZES = (128, 256, 512, 1024, 2048, 4096, 8192)
_TB_RE = re.compile(r"(?<![0-9])([1248]) ?tb(?![a-z0-9])")


def _disk_size(gb: int) -> int | None:
    for size in _DISK_SIZES:
        if size * 0.9 <= gb <= size * 1.05:
            return size
    return None


def laptop_specs(text_norm: str) -> tuple[str | None, str | None]:
    """("16", "512") for "16 GB RAM, 500 GB NVMe", ("16", "2048") for "16GB 2TB", (None, None) when it says nothing.
    A side is None when the text names two different values ("8GB / 16GB")."""
    rams, disks = set(), set()
    for v, kind in _gb_values(text_norm):
        if kind in ("ram", "mem") and v in _RAM_SIZES:
            rams.add(v)
        elif kind == "disk" or (kind == "" and v >= 120):
            size = _disk_size(v)
            if size:
                disks.add(size)
        elif kind == "" and v in _RAM_SIZES:
            rams.add(v)
    for m in _TB_RE.finditer(text_norm):
        disks.add(int(m.group(1)) * 1024)
    return (str(rams.pop()) if len(rams) == 1 else None), (str(disks.pop()) if len(disks) == 1 else None)


def lot_specs(lot: Lot, item: WatchItem | None = None) -> tuple | None:
    """The lot's (memory, storage) for a laptop or Mac, from its title or else its own description; None otherwise."""
    from .condition import lot_text
    kinds = f"{normalize(matched_keyword(item, lot.title))} {normalize(item.name)}" if item else ""
    return specs_from_text(lot.title, kinds, lot_text(getattr(lot, "description", "") or "", 300))


def specs_from_text(title: str, kinds: str = "", desc: str = "") -> tuple | None:
    """specs for a lot given as text (the advice step has the lot as a dict)."""
    if not _RAM_KIND.search(normalize(f"{kinds} {title}")):
        return None
    ram, disk = laptop_specs(normalize(title))
    if not (ram and disk) and desc:
        r2, d2 = laptop_specs(normalize(desc[:300]))
        ram, disk = ram or r2, disk or d2
    return (ram, disk) if ram or disk else None


def specs_compare(lot: tuple | None, title: str, desc: str = "") -> bool:
    """False when the listing names other memory or storage than the lot (in its title, or else its description)."""
    if not lot:
        return True
    ram, disk = laptop_specs(normalize(title))
    if desc and not (ram and disk):
        r2, d2 = laptop_specs(normalize(desc))
        ram, disk = ram or r2, disk or d2
    return not ((lot[0] and ram and ram != lot[0]) or (lot[1] and disk and disk != lot[1]))


def lot_options(lot: Lot, item: WatchItem | None = None) -> tuple[str, ...]:
    """("5g", "64gb") for a "Samsung Galaxy A13 5G" with description "64 GB"; () when it says nothing."""
    from .condition import lot_text  # the lot's own part of the description, not the auction house's text
    title = normalize((lot.title or "").replace("+", " plus "))
    desc = normalize(lot_text(lot.description, 300))
    # what the lot was found as: a laptop bundled with a monitor on the Monitor item is priced as a monitor
    kinds = f"{normalize(matched_keyword(item, lot.title))} {normalize(item.name)}" if item else title
    opts: list[str] = []
    if _RAM_KIND.search(kinds):
        gb = ram_gb(title) or ram_gb(desc)
    elif _STORAGE_KIND.search(kinds):
        if _PHONE_KIND.search(kinds) and re.search(r"(?<![a-z0-9])5g(?![a-z0-9])", f"{title} {desc}"):
            opts.append("5g")
        gb = storage_gb(title) or storage_gb(desc)
    else:
        return ()
    if gb:
        opts.append(f"{gb}gb")
    return tuple(opts)


def with_options(plan: SearchPlan, lot: Lot, item: WatchItem | None = None) -> SearchPlan:
    """Each rule is first tried with the lot's options, then without: "galaxy a13 5g 64gb", "galaxy a13 64gb",
    "galaxy a13 5g", "galaxy a13". The first search names them too; the plan's own searches follow."""
    opts = lot_options(lot, item)
    if plan.kind == "custom" or not opts:
        return plan
    gb = next((o[:-2] for o in opts if o.endswith("gb")), None)
    words = [o for o in opts if not o.endswith("gb")]
    base, seen = [], set()
    for r in plan.rules:  # the plan's own memory rules (mac_plan) are rebuilt from the options
        if r.ram:
            continue
        if r.label not in seen:
            seen.add(r.label)
            base.append(r)
    # all options, then storage or memory alone, then 5G alone, then none: a 5G phone with 128 GB is compared
    # with 128 GB listings before 5G listings of any size
    subs = list(dict.fromkeys([opts] + ([(f"{gb}gb",)] if gb and words else []) + ([tuple(words)] if words else [])))
    rules = []
    for r in base:
        for sub in subs:
            ram = gb if f"{gb}gb" in sub else None
            extra = [(w,) for w in words if w in sub]
            rules.append(Rule(r.groups + extra, model=r.model, label=f"{r.label} {' '.join(sub)}", size=r.size,
                              without=r.without, without_parts=r.without_parts, gen_norm=r.gen_norm, ram=ram))
        rules.append(r)
    first = plan.searches[0]
    named = " ".join(o for o in opts if o not in first.split())
    searches = list(dict.fromkeys(([f"{first} {named}"] if named else []) + plan.searches))
    note = re.sub(r" \(\d+ GB if enough listings say so\)", "", plan.note)  # mac_plan's own memory, rebuilt here
    note += f" ({' + '.join(o.upper() if o == '5g' else o[:-2] + ' GB' for o in opts)} if enough listings say so)"
    return SearchPlan(plan.kind, searches, rules, model=plan.model, brand=plan.brand, note=note, rough=plan.rough,
                      options=opts)


def model_words(title: str) -> list[str]:
    """A model name without numbers, written in capitals: "Bouwstofzuiger Festool, CTL Midi" -> ["ctl", "midi"],
    "Excentrische schuurmachine Festool, RO FEQ" -> ["ro", "feq"]. Not when the whole title is in capitals."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9]*", title or "")
    if sum(w.isupper() for w in words) * 2 > len(words):
        return []
    out = []
    for i, w in enumerate(words):
        n = normalize(w)
        if w.isupper() and 2 <= len(w) <= 5 and n not in _BRANDS and n not in NOISE and not is_spec(n) \
                and n not in _CPU_WORDS:
            out.append(n)
            nxt = words[i + 1] if i + 1 < len(words) else ""
            if nxt[:1].isupper() and nxt[1:].islower() and 3 <= len(nxt) <= 5 and normalize(nxt) not in NOISE \
                    and normalize(nxt) not in _BRANDS:
                out.append(normalize(nxt))  # "CTL Midi": a Midi, not a Mini
    # "Grasmaaier Husqvarna, Royal 53 s": a line name with its number is the model
    for m in re.finditer(r"(?<![A-Za-z0-9])([A-Z][a-z]{2,8}) (\d{2,4})(?![\d,.]|\s?(?:[Cc][Mm]|[Mm][Mm]|inch|[VvLlWw]|kg|x)\b)", title or ""):
        n = normalize(m.group(1))
        if n not in _BRANDS and n not in NOISE and n not in _WEAK and not category(n) and not is_spec(n):
            out += [n, m.group(2)]
    return list(dict.fromkeys(out))


# what a tool or device is called: "afkortzaag", "boorhamer", "snellader", "bouwradio", "combopack"
_PRODUCT_NOUN = re.compile(r"(?:zaag|slijper|slijpmachine|machine|frees|hamer|lader|lamp|radio|pomp|spuit|zuiger"
                           r"|boor|schuurder|schaaf|tacker|nietmachine|meter|laser|pack|kit|blazer|trimmer|maaier"
                           r"|reiniger|schroevendraaier|moersleutel|compressor|stofzuiger|speaker|blender)$")


def _plan_for(item: WatchItem, lot: Lot, extra_words: int = 3) -> SearchPlan | None:
    mac = (mac_plan(lot.title) or ipad_plan(lot.title) or phone_plan(lot.title)
           or generation_plan(lot.title, lot.description))
    if mac:
        return mac
    keyword = normalize(matched_keyword(item, lot.title))
    generic = category(keyword) is not None
    found = model_code(lot.title)
    source, from_description = lot.title, False
    if not found and lot.description:
        # "2 x Dell 24 inch monitor" + description "... monitor type U2419 HC": use the type in the description,
        # if it clearly belongs to this lot (a long type number, or the title's brand is named with it)
        desc = lot.description[:200]
        in_desc = model_code(desc)
        title_brand = brand_in(lot.title)
        if in_desc and (distinctive(in_desc[0]) or (title_brand and title_brand in normalize(desc).split())):
            found, source, from_description = in_desc, desc, True
    if found:
        written, pos = found
        brand = None if generic else keyword
        parts = written.split()
        if brand and len(parts) == 2 and parts[0] in brand.split():
            written = parts[1]  # keyword "surface pro" + "Pro 1796" -> model "1796"
        squashed = written.replace(" ", "")
        brand = brand or brand_in(source, before=pos) or brand_in(lot.title)
        if brand == "bosch professional" and written.split()[0] in _BOSCH_SERIES:
            brand = "bosch"  # sellers mostly write "Bosch GCM 18V-216": "professional" would leave them out
        groups: list[tuple[str, ...]] = []
        prefix = brand
        if brand and (not distinctive(written) or len(squashed) < 8):
            groups.append((brand,))  # "FS800" is also a Kawai keyboard and a STAR sink drain: Festool FS800 only
        elif not brand and not distinctive(written) and generic:
            groups.append(category(keyword))  # "Beeldscherm V277": at least a monitor called V277
            prefix = category(keyword)[0]
        search = " ".join(x for x in (prefix, written) if x)
        searches = [search]
        spaced = " ".join(re.findall(r"[a-z]+|\d+", squashed))
        if " " in written:
            searches.append(" ".join(x for x in (prefix, squashed) if x))  # "jr 3030t" -> "jr3030t"
        elif len(spaced.split()) == 3 and squashed[0].isalpha() and len(squashed) < 8:
            searches.append(" ".join(x for x in (prefix, spaced) if x))  # "bs105e" -> "BS 105 E" listings too
        elif brand and distinctive(written):
            searches.append(squashed)  # Marktplaats' search also finds "Acer" listings this way
        # "Bandschuurmachine Festool, BS105E": "festool bandschuurmachine bs105e" finds more listings (tip from Diede): searched first, and the dashboard links to it
        toks = normalize(lot.title).split()
        what = next((category(t)[0] for t in toks if category(t) and t not in _WEAK), None)  # "beeldscherm" -> "monitor"
        if not what:  # the first word names the product: "Geleiderail Festool", "Accu vetspuit"
            first = next((t for t in toks if t not in _WEAK and t not in _BRANDS
                          and not re.fullmatch(r"\d+x?|x\d+", t)), "")
            # or the word right after the type: "Makita LS1214L Afkortzaag"
            last = written.split()[-1]
            i = next((i for i, t in enumerate(toks[:-1]) if t == last), None)
            after = toks[i + 1] if i is not None else ""
            if after == "haakse" and i + 2 < len(toks):
                after = f"haakse {toks[i + 2]}"  # "haakse slijper"
            if not _PRODUCT_NOUN.search(after):
                after = ""  # "Dyson V8 Cyclone", "UHE 22 Multi": a name, not what it is
            what = next((w for w in (first, after) if w.replace(" ", "").isalpha() and len(w) >= 5 and w not in NOISE
                         and w not in _BRANDS and w not in _WEAK and w not in (brand or "").split()), None)
        if what and prefix and what not in prefix.split():
            searches.insert(0, f"{prefix} {what} {written}")
        base, _ = split_kit_suffix(brand, squashed)
        if base != squashed:  # "makita dgp180z": search and compare the base number, also the lot's own spelling
            head = " ".join(x for x in (prefix, what if what and prefix and what not in prefix.split() else None, base)
                            if x)
            searches = list(dict.fromkeys([head, " ".join(x for x in (prefix, written) if x),
                                           " ".join(x for x in (prefix, base) if x)]))
        label = " ".join(x for x in (brand, written) if x)
        # "DREAME L10s Pro Ultra Heat": first listings of the same variant, then the model without other variants
        toks = normalize(source).split()
        start = next((i for i, t in enumerate(toks) if squashed.startswith(t) and t), len(toks))
        lot_variants = tuple(dict.fromkeys(t for t in toks[start:start + 6] if t in _VARIANTS))
        rules = ([Rule(groups + [(v,) for v in lot_variants], model=base, label=f"{label} {' '.join(lot_variants)}")]
                 if lot_variants else []) + \
            [Rule(groups, model=base, label=label,
                  without=(tuple(v for v in _VARIANTS if v not in lot_variants) if lot_variants else ()))]
        return SearchPlan("exact", searches, rules,
                          model=written.upper(), brand=brand,
                          note=(f"exact model {(brand or '').title()} {written.upper()}".replace("  ", " ").strip()
                                + (" (type number from the lot description)" if from_description else "")))

    # general: no type number in the title, so compare with similar things (a rough price)
    if generic:
        brand = brand_in(lot.title)
        fixed: list[tuple[str, ...]] = [category(keyword)] + ([(brand,)] if brand else [])
        # "monitor lenovo" is fine, "monitor" alone is not; "laptop dell" isn't either (€ 50 to € 1.000)
        lowest = 0 if brand and category(keyword) not in _NEEDS_MODEL else 1
    else:
        brand = None
        fixed = [(keyword,)]
        # a brand or product line alone ("hilti", "ipad") is not a product, unless it names a model ("ps5")
        lowest = 0 if any(ch.isdigit() for ch in keyword) else 1
    raw = normalize(lot.title).split()
    kw_tokens = keyword.split()
    pos = next((i for i, t in enumerate(raw) if kw_tokens and t.startswith(kw_tokens[0])), -1)
    named = model_words(lot.title)  # "CTL Midi", "RO FEQ": every listing must name these
    used = set(kw_tokens) | set((brand or "").split()) | set(named)
    cpu = _cpu_skip(raw)
    tokens = []
    for i, t in useful_tokens(lot.title):
        year = re.fullmatch(r"(?:19|20)\d{2}", t) is not None  # "macbook pro 2020" is useful here
        if i in cpu or t in used or (is_spec(t) and not year) or t in _BRANDS:  # "surface pro microsoft" = "surface pro"
            continue
        if category(t) and (category(t) == category(keyword) or (generic and t in _BUNDLE_WORDS)):
            continue  # "desktop" in a monitor lot says nothing about the monitor
        tokens.append((i, t))
    after = [t for i, t in tokens if i > pos]
    before = [t for i, t in tokens if i <= pos]
    # The first word of a title is often the product type ("Bouwradio MAKITA zonder accu"): keep it longest.
    first = tokens[0] if tokens and tokens[0][0] < pos and tokens[0][1].isalpha() and len(tokens[0][1]) >= 5 else None
    ordered = ([first[1]] if first else []) + [t for t in after + before if not first or t != first[1]]
    weak = set() if is_battery_lot(lot.title) else _WEAK  # in "Accu Makita 12V" the accu is the product
    if keyword in _WINE_STYLE or category(keyword) == category("wijn"):
        weak = weak | _WINE_STYLE  # "4x cava 4x wijn" names no wine: "cava wijn" is € 4 or € 40, so no price
    ordered = [t for t in ordered if t not in weak] + [t for t in ordered if t in weak]  # "accu" last
    extras = ordered[:extra_words]
    volt = voltage(lot.title)  # "Accu Makita 12V": a 12 V battery, not an 18 V one
    rules, labels = [], []
    for n in range(len(extras), -1, -1):
        words = extras[:n]
        if len(named) + sum(w not in weak for w in words) < lowest:
            continue
        groups = fixed + [(w,) for w in named] + [category(w) or (w,) for w in words] + ([volt] if volt else [])
        shown = [_SPELLING.get(w, w) for w in words]  # "slagschoevendraaier" is searched spelled right
        label = " ".join([fixed[0][0]] + ([brand] if brand else []) + named + shown + ([volt[0]] if volt else []))
        rules.append(Rule(groups, label=label))
        labels.append(label)
    if not rules:
        if not (generic or lowest):
            return None
        # "Laptop - Dell Inc.", "Microsoft Surface Pro", "Accu Hilti": which model it is decides the price
        what = " ".join([fixed[0][0]] + ([brand] if brand else []))
        return SearchPlan("unknown", [what], [], brand=brand,
                          note="model unknown: the lot title doesn't say which model, so no Marktplaats price")
    searches = [labels[0]] + ([labels[-1]] if len(labels) > 1 else [])
    return SearchPlan("general", searches, rules, brand=brand,
                      note="no type number in the lot title, so this is a rough price for similar items")
