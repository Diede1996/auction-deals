from datetime import datetime, timedelta, timezone

from scanner import health

NOW = datetime(2026, 11, 12, 14, 0, tzinfo=timezone.utc)  # 15:00 in NL


def ago(h):
    return (NOW - timedelta(hours=h)).isoformat()


def test_lots_fresh_and_sites_ok():
    lots = {"generated": ago(5), "sites": [{"name": "HNVI", "ok": True, "lots": 10}]}
    assert health.check_lots(lots, NOW) == []


def test_lots_old_site_failed_or_empty():
    lots = {"generated": ago(50), "sites": [{"name": "HNVI", "ok": False, "error": "403"},
                                            {"name": "Vlavem", "ok": True, "lots": 0},
                                            {"name": "Troostwijk", "ok": True, "lots": 5, "private": True, "privateSaved": False}]}
    p = health.check_lots(lots, NOW)
    assert len(p) == 4 and "2 days" in p[0] and "HNVI" in p[1] and "0 lots" in p[2] and "private" in p[3]


def run(conclusion, h):
    return {"status": "completed", "conclusion": conclusion, "updated_at": ago(h)}


def test_runs():
    ok = {"scan.yml": [run("success", 10)], "reminders.yml": [run("success", 1)], "commands.yml": [run("success", 1)]}
    assert health.check_runs(ok, NOW) == []
    assert health.check_runs(dict(ok, **{"reminders.yml": [run("success", 17)]}), NOW) == []
    bad = dict(ok, **{"reminders.yml": [run("failure", 0.5), run("failure", 1), run("success", 2)],
                      "scan.yml": [run("success", 40)]})
    p = health.check_runs(bad, NOW)
    assert any("Daily scan: no successful run for 40 h" in x for x in p)
    assert any("Favorite reminders: the last 2 runs failed" in x for x in p)
    assert any("Telegram commands" in x for x in health.check_runs(dict(ok, **{"commands.yml": []}), NOW))
    # the Marktplaats bargains job was stopped on 2 Dec 2026: an old run there is no alarm
    assert health.check_runs(dict(ok, **{"deals.yml": [run("success", 100)]}), NOW) == []


def test_private_and_browser():
    files = {"data/troostwijk-lots.json": {"generated": ago(3)}, "data/claude-advice.json": None}
    p = health.check_private(files, NOW)
    assert p == ["Claude advice (Wednesday and Sunday): not updated for a long time."]
    assert health.check_private({}, NOW) == []
    assert health.check_browser({"problems": []}) == []
    assert health.check_browser(None) and health.check_browser({"problems": ["x"]}) == ["Dashboard: x"]


def test_message_escapes():
    assert "&lt;b&gt;" in health.message(["<b>"])


def test_no_alarm_when_a_site_simply_has_no_auction_of_our_kind():
    # Nedveiling/BellAuction, Nov 2026: 6 running auctions, none a bankruptcy or closure: fine, not broken
    quiet = {"name": "Nedveiling", "ok": True, "lots": 0, "auctions": 6, "auctionsRead": 0}
    broken = {"name": "BellAuction", "ok": True, "lots": 0, "auctions": 6, "auctionsRead": 2}
    none_listed = {"name": "Vlavem", "ok": True, "lots": 0, "auctions": 0}
    p = health.check_lots({"generated": ago(5), "sites": [quiet, broken, none_listed]}, NOW)
    assert len(p) == 2 and "BellAuction" in p[0] and "Vlavem" in p[1]


def test_a_running_reminders_job_is_not_an_alarm():
    from datetime import datetime, timezone
    from scanner.health import check_runs
    now = datetime(2026, 11, 24, 23, 56, tzinfo=timezone.utc)
    runs = {"reminders.yml": [
        {"status": "in_progress", "run_started_at": "2026-11-24T22:06:30Z"},
        {"status": "completed", "conclusion": "cancelled", "updated_at": "2026-11-24T22:06:41Z"}]}
    assert check_runs(runs, now) == []
    runs["reminders.yml"][0]["run_started_at"] = "2026-11-24T10:00:00Z"  # stuck for 14 h: that is a problem
    assert any("Favorite reminders" in p for p in check_runs(runs, now))
