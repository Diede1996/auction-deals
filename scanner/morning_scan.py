"""Start the daily scan in the morning (Diede, 3 Dec 2026: "kunnen we de scan altijd in de ochtend doen?").

GitHub starts the scan's schedule (scan.yml, cron 04:17 UTC) hours late on most days, often only at 13:00-15:00,
so new lots for the same day turned up in the afternoon. The 'Favorite reminders' job is awake all day anyway
(it restarts itself every ~5¾ h, see reminders.py), so it starts the scan itself: from morning_scan.at (05:00
Amsterdam time) it looks whether a scan already started today; if not, it starts one (workflow_dispatch). Once
per day, so Claude's check of the lots (part of the scan) doesn't run more often than before.

scan.yml itself skips a scheduled run when today's scan has already been done (`python -m scanner.morning_scan
--guard schedule`), so GitHub's late afternoon start no longer scans a second time.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, time, timezone
from pathlib import Path

import requests

from .storage import github_output
from .util import AMS

log = logging.getLogger(__name__)
API = "https://api.github.com"
WORKFLOW = "scan.yml"


def _hhmm(value, default: time) -> time:
    try:
        h, m = str(value).split(":")
        return time(int(h), int(m))
    except (TypeError, ValueError):
        return default


def window(cfg: dict) -> tuple[time, time]:
    return _hhmm(cfg.get("at"), time(5, 0)), _hhmm(cfg.get("until"), time(12, 0))


def due(now: datetime, cfg: dict, state: dict) -> bool:
    """Between `at` and `until` (Amsterdam) and not yet started (or seen started) today."""
    if cfg.get("enabled", True) is False:
        return False
    local = now.astimezone(AMS)
    start, until = window(cfg)
    return start <= local.time() < until and state.get("scan") != local.date().isoformat()


def _earliest(cfg: dict) -> time:
    """A scan from this time on counts as today's morning scan (2 h before `at`: GitHub's schedule may fire early)."""
    return time(max(0, window(cfg)[0].hour - 2), window(cfg)[0].minute)


def _local(iso) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(AMS)


def started_today(runs: list[dict], now: datetime, cfg: dict | None = None) -> bool:
    """A scan created this morning (Amsterdam) that is running, queued or finished well."""
    local = now.astimezone(AMS)
    for r in runs:
        created = _local(r.get("created_at"))
        if not created or created.date() != local.date() or created.time() < _earliest(cfg or {}):
            continue
        if r.get("status") != "completed" or r.get("conclusion") == "success":
            return True
    return False


def ensure(now: datetime, cfg: dict, state: dict, session=None, repo: str | None = None,
           token: str | None = None, ref: str | None = None) -> str:
    """Start today's scan unless one already started. Returns 'started', 'already', 'not due' or 'error'
    (try again at the next check). Sets state['scan'] to today's date unless it's 'error'."""
    if not due(now, cfg, state):
        return "not due"
    repo = repo or os.environ.get("GITHUB_REPOSITORY", "")
    token = token or os.environ.get("GITHUB_TOKEN", "")
    if not repo or not token:
        log.info("morning scan: no GITHUB_REPOSITORY/GITHUB_TOKEN (not in GitHub Actions), so not started")
        return "error"
    ref = ref or os.environ.get("GITHUB_REF_NAME") or "main"
    session = session or requests.Session()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    today = now.astimezone(AMS).date().isoformat()
    try:
        r = session.get(f"{API}/repos/{repo}/actions/workflows/{WORKFLOW}/runs?per_page=10&exclude_pull_requests=true",
                        headers=headers, timeout=30)
        r.raise_for_status()
        if started_today(r.json().get("workflow_runs") or [], now, cfg):
            state["scan"] = today
            log.info("morning scan: today's scan already started")
            return "already"
        r = session.post(f"{API}/repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", headers=headers,
                         json={"ref": ref}, timeout=30)
        r.raise_for_status()
    except (requests.RequestException, ValueError) as e:
        log.warning("morning scan: could not check or start the scan: %s", e)
        return "error"
    state["scan"] = today
    log.info("morning scan: started today's scan")
    return "started"


def scanned_today(lots: dict, now: datetime, cfg: dict) -> bool:
    """data/lots.json was written this morning or later (Amsterdam): today's scan is done."""
    done = _local(lots.get("generated"))
    return bool(done) and done.date() == now.astimezone(AMS).date() and done.time() >= _earliest(cfg)


def guard(root: Path, event: str, now: datetime | None = None) -> bool:
    """For scan.yml: whether a start should scan. Manual starts and the morning start always run. GitHub's schedule
    runs only from the morning on (a start in the night would be an extra scan) and only while today's scan isn't
    done yet (a late afternoon start then still scans when the morning start failed)."""
    from .storage import load_yaml
    if event != "schedule":
        return True
    cfg = (load_yaml(root / "config.yml") or {}).get("morning_scan") or {}
    if cfg.get("enabled", True) is False:
        return True
    now = now or datetime.now(timezone.utc)
    if now.astimezone(AMS).time() < _earliest(cfg):
        return False
    try:
        lots = json.loads((root / "data" / "lots.json").read_text())
    except (OSError, ValueError):
        return True
    return not scanned_today(lots, now, cfg)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--guard", metavar="EVENT", help="scan.yml: print run=true/false for this event")
    p.add_argument("--root", default=".")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if a.guard is not None:
        run = guard(Path(a.root), a.guard)
        print("run" if run else "skip: night start, or today's scan is already done (GitHub starts the schedule late)")
        github_output("run", "true" if run else "false")
        return 0
    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
