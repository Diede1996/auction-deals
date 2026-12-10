"""Morning mail on a closing day (Diede, 2 Dec 2026: time to set max bids before lots close)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from scanner import morning_mail, reminders

ROOT = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((ROOT / "config.yml").read_text())
SETTINGS = {"min_lot_profit": 40.0, "min_margin": 0.25, "min_profit": 25.0, "resale_factor": 0.75,
            "selling_costs": 0.0, "margin_tiers": []}
MORNING = datetime(2026, 12, 2, 6, 30, tzinfo=timezone.utc)  # 07:30 in Amsterdam


def lot(key, title, closes, bid=10, place="Veenendaal", minutes=60, **kw):
    return dict({"key": key, "title": title, "url": f"https://www.troostwijkauctions.com/nl/l/{key}",
                 "site": "troostwijk", "siteName": "Troostwijk", "auction": "Wegens verhuizing", "location": place,
                 "closes": closes.isoformat(), "bid": bid, "nextBid": bid + 5, "premium": 0.18, "vat": 0.21,
                 "units": 1, "trip": {"km": 63, "min": minutes, "cost": 14}}, **kw)


def kopen(price=300):
    return {"verdict": "kopen", "price": price}


def test_lists_claude_buys_and_favorites_closing_today_only():
    tonight = MORNING + timedelta(hours=12)
    lots = [lot("t:1", "DeWalt DCN660 Tacker", tonight), lot("t:2", "DeWalt DW770", tonight),
            lot("t:3", "Bosch GBH 2-23", tonight + timedelta(minutes=10)),
            lot("t:4", "Makita tomorrow", tonight + timedelta(days=1)),
            lot("t:5", "Claude says no", tonight), lot("t:6", "Too dear", tonight, bid=900)]
    advice = {"lots": {"t:1": kopen(), "t:2": kopen(), "t:3": kopen(), "t:4": kopen(),
                       "t:5": {"verdict": "niet", "price": None}, "t:6": kopen()}}
    favs = [{"key": "hnvi:9", "title": "Festool favorite", "url": "https://www.hnvi.nl/k/9",
             "closes": (MORNING + timedelta(hours=4)).isoformat(), "maxBid": 120}]
    rows = morning_mail.pick(favs, lots, advice, None, SETTINGS, CONFIG["driving"], MORNING)
    keys = [r["f"]["key"] for r in rows]
    assert keys == ["hnvi:9", "t:1", "t:2", "t:3"]
    subject, text = morning_mail.build(favs, {"settings": SETTINGS}, lots, advice, None, CONFIG, MORNING, "https://d/")
    assert subject.startswith("☀️ Vandaag sluiten 4 kavels (eerste om 11:30)")
    assert "Veenendaal" in text and "max bod" in text and "Claude: kopen" in text and "⭐" in text
    assert "Makita tomorrow" not in text and "Too dear" not in text and "Claude says no" not in text


def test_far_pickup_with_too_few_lots_is_left_out_but_favorites_stay():
    tonight = MORNING + timedelta(hours=12)
    lots = [lot("t:1", "One lot far away", tonight, place="Groningen", minutes=80)]
    advice = {"lots": {"t:1": kopen()}}
    driving = dict(CONFIG["driving"], trip_rules=[[30, 1], [90, 3], [120, 6]])  # 1.5 h only for 3+ lots
    assert morning_mail.pick([], lots, advice, None, SETTINGS, driving, MORNING) == []
    fav = [{"key": "t:1", "title": "One lot far away", "url": lots[0]["url"]}]
    assert len(morning_mail.pick(fav, lots, advice, None, SETTINGS, driving, MORNING)) == 1


def test_one_lot_up_to_an_hour_and_a_half_is_worth_the_drive():
    """Diede (10 Dec 2026): any lot up to 1.5 hours one way is fine."""
    tonight = MORNING + timedelta(hours=12)
    lots = [lot("t:1", "One lot 80 min away", tonight, place="Groningen", minutes=80)]
    assert len(morning_mail.pick([], lots, {"lots": {"t:1": kopen()}}, None, SETTINGS, CONFIG["driving"], MORNING)) == 1


def test_hidden_lots_and_wine_are_left_out():
    tonight = MORNING + timedelta(hours=12)
    lots = [lot("t:1", "Hidden", tonight, minutes=20), lot("t:2", "Wine", tonight, minutes=20, item="Wine")]
    advice = {"lots": {"t:1": kopen(), "t:2": kopen()}}
    hidden = {"items": {"t:1": {"h": 1}}}
    assert morning_mail.pick([], lots, advice, hidden, SETTINGS, CONFIG["driving"], MORNING) == []


def test_no_lots_no_mail():
    assert morning_mail.build([], {"settings": SETTINGS}, [], {"lots": {}}, None, CONFIG, MORNING) is None


def test_due_once_a_day_after_the_send_time():
    cfg = {"at": "07:30"}
    assert not morning_mail.due(MORNING - timedelta(minutes=1), cfg, {})
    assert morning_mail.due(MORNING, cfg, {})
    assert not morning_mail.due(MORNING + timedelta(hours=3), cfg, {"morning": "2026-12-02"})
    assert not morning_mail.due(MORNING, {"enabled": False}, {})


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += timedelta(seconds=seconds)


class Src:
    def __init__(self, lots, advice):
        self.lots, self.advice = lots, advice

    def load(self):
        return [], {x["key"]: x for x in self.lots}

    def morning(self):
        return {"settings": SETTINGS}, self.lots, self.advice, None


class Mail:
    is_mail = True

    def __init__(self, clock):
        self.clock, self.sent = clock, []

    def send(self, text, subject=None, **kw):
        self.sent.append((self.clock(), subject, text))


def test_watcher_sends_the_morning_mail_once_at_half_past_seven(tmp_path):
    (tmp_path / "config.yml").write_text((ROOT / "config.yml").read_text())
    (tmp_path / "data").mkdir()
    start = MORNING - timedelta(hours=3)  # 04:30 in Amsterdam, nothing closes within 48 h except tonight's lot
    tonight = MORNING + timedelta(hours=12)
    src = Src([lot("t:1", "DeWalt DCN660 Tacker", tonight, minutes=20)], {"lots": {"t:1": kopen()}})
    clock = Clock(start)
    mail = Mail(clock)
    again = reminders.run(tmp_path, minutes=345, sources=src, sender=mail, clock=clock, sleep=clock.sleep)
    assert len(mail.sent) == 1
    at, subject, text = mail.sent[0]
    assert MORNING <= at <= MORNING + timedelta(minutes=6)
    assert "Vandaag sluit 1 kavel" in subject and "DeWalt DCN660" in text
    assert '"morning": "2026-12-02"' in (tmp_path / "data" / "reminders.json").read_text()
    assert again  # the job keeps going every day for the next morning mail
