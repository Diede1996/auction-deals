"""The daily scan starts in the morning, once a day (Diede, 3 Dec 2026)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scanner import morning_scan, reminders

ROOT = Path(__file__).resolve().parents[1]
CFG = {"at": "05:00", "until": "12:00"}
# 3 Dec 2026, winter time: Amsterdam = UTC+1
AT_0500 = datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)


class Resp:
    def __init__(self, data=None):
        self.data = data or {}

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class Session:
    def __init__(self, runs):
        self.runs, self.posts = runs, []

    def get(self, url, **kw):
        return Resp({"workflow_runs": self.runs})

    def post(self, url, **kw):
        self.posts.append((url, kw.get("json")))
        return Resp()


def run(created, status="completed", conclusion="success"):
    return {"created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": status, "conclusion": conclusion}


def ensure(now, runs, state=None):
    state = {} if state is None else state
    s = Session(runs)
    result = morning_scan.ensure(now, CFG, state, session=s, repo="x/y", token="t", ref="main")
    return result, s.posts, state


def test_starts_the_scan_at_five_when_none_ran_yet():
    yesterday = run(AT_0500 - timedelta(hours=14))  # GitHub's late start yesterday afternoon
    result, posts, state = ensure(AT_0500 + timedelta(minutes=3), [yesterday])
    assert result == "started" and len(posts) == 1 and posts[0][0].endswith("/scan.yml/dispatches")
    assert state["scan"] == "2026-12-03"
    # once a day: the next check doesn't start another one
    assert ensure(AT_0500 + timedelta(minutes=8), [], state)[:2] == ("not due", [])


def test_not_before_five_nor_after_noon():
    assert ensure(AT_0500 - timedelta(minutes=5), [])[0] == "not due"
    assert ensure(AT_0500 + timedelta(hours=7), [])[0] == "not due"


def test_no_second_scan_when_github_started_one_this_morning():
    early = run(AT_0500 - timedelta(minutes=15), status="in_progress", conclusion=None)  # 04:45
    result, posts, state = ensure(AT_0500 + timedelta(minutes=2), [early])
    assert result == "already" and posts == [] and state["scan"] == "2026-12-03"


def test_a_night_run_or_a_failed_one_does_not_count():
    night = run(AT_0500 - timedelta(hours=4))  # 01:00 Dutch time
    failed = run(AT_0500 - timedelta(minutes=30), conclusion="failure")
    assert ensure(AT_0500 + timedelta(minutes=2), [night, failed])[0] == "started"


def write(tmp_path, generated):
    (tmp_path / "config.yml").write_text((ROOT / "config.yml").read_text())
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "lots.json").write_text(json.dumps({"generated": generated.isoformat()}))


def test_guard_skips_githubs_late_afternoon_start_after_the_morning_scan(tmp_path):
    write(tmp_path, AT_0500 + timedelta(minutes=70))  # done 06:10
    afternoon = AT_0500 + timedelta(hours=9)
    assert morning_scan.guard(tmp_path, "schedule", afternoon) is False
    assert morning_scan.guard(tmp_path, "workflow_dispatch", afternoon) is True  # manual / morning start: always


def test_guard_still_scans_in_the_afternoon_when_the_morning_start_failed(tmp_path):
    write(tmp_path, AT_0500 - timedelta(hours=20))  # yesterday
    assert morning_scan.guard(tmp_path, "schedule", AT_0500 + timedelta(hours=9)) is True


def test_guard_skips_a_scheduled_start_in_the_night(tmp_path):
    write(tmp_path, AT_0500 - timedelta(hours=20))
    assert morning_scan.guard(tmp_path, "schedule", AT_0500 - timedelta(hours=4)) is False


def test_reminders_job_starts_the_scan(tmp_path, monkeypatch):
    (tmp_path / "config.yml").write_text((ROOT / "config.yml").read_text())
    (tmp_path / "data").mkdir()
    calls = []
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(reminders, "save_state", lambda root, state, commit: None)
    monkeypatch.setattr(morning_scan, "ensure", lambda now, cfg, state, **kw: calls.append(now) or state.update(scan=now.astimezone(morning_scan.AMS).date().isoformat()) or "started")
    monkeypatch.setattr(reminders, "send_morning", lambda *a, **k: "nothing")

    class Clock:
        t = AT_0500 - timedelta(minutes=30)

        def __call__(self):
            return self.t

        def sleep(self, s):
            self.t += timedelta(seconds=s)

    class Src:
        def load(self):
            return [], {}

    clock = Clock()
    reminders.run(tmp_path, minutes=120, sources=Src(), sender=object(), clock=clock, sleep=clock.sleep)
    assert len(calls) == 1 and AT_0500 <= calls[0] <= AT_0500 + timedelta(minutes=6)
