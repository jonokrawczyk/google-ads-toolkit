"""Tests for pull/backfill.py."""
from __future__ import annotations

import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.pull.daily_snapshot import PullSummary


def _tmp_db() -> Path:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    p = Path(tmp.name)
    apply_schema(p)
    return p


def _make_fake_cfg(db_path: Path) -> MagicMock:
    cfg = MagicMock()
    cfg.db_path = db_path
    cfg.customer_id = "9999999"
    cfg.api_version = "v21"
    return cfg


# ---------------------------------------------------------------------------
# test_backfill_iterates_days_descending
# ---------------------------------------------------------------------------


def test_backfill_iterates_days_descending():
    """3 days backfilled, 3 pull_runs rows, dates are yesterday / yesterday-1 / yesterday-2."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    yesterday = date.today() - timedelta(days=1)
    expected_dates = [
        (yesterday - timedelta(days=i)).isoformat() for i in range(3)
    ]

    called_dates: list[str] = []

    def _fake_daily_run(cfg_arg: object, date: str) -> PullSummary:  # noqa: A002
        called_dates.append(date)
        return PullSummary(run_id="abc", date=date, status="ok")

    with patch("google_ads_toolkit.pull.backfill.daily_run", side_effect=_fake_daily_run):
        from google_ads_toolkit.pull.backfill import run

        summaries = run(cfg, days=3)

    assert len(summaries) == 3
    assert called_dates == expected_dates, (
        f"Expected dates {expected_dates}, got {called_dates}"
    )
    for s in summaries:
        assert s.status == "ok"

    db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_backfill_continues_on_per_day_failure
# ---------------------------------------------------------------------------


def test_backfill_continues_on_per_day_failure():
    """Day 2 raises an exception; days 1 and 3 still succeed."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    yesterday = date.today() - timedelta(days=1)
    day0 = yesterday.isoformat()
    day1 = (yesterday - timedelta(days=1)).isoformat()
    day2 = (yesterday - timedelta(days=2)).isoformat()

    call_count = {"n": 0}

    def _fake_daily_run(cfg_arg: object, date: str) -> PullSummary:  # noqa: A002
        call_count["n"] += 1
        if date == day1:
            raise RuntimeError("simulated day-2 failure")
        return PullSummary(run_id="ok", date=date, status="ok")

    with patch("google_ads_toolkit.pull.backfill.daily_run", side_effect=_fake_daily_run):
        from google_ads_toolkit.pull.backfill import run

        summaries = run(cfg, days=3)

    assert len(summaries) == 3
    statuses = {s.date: s.status for s in summaries}
    assert statuses[day0] == "ok"
    assert statuses[day1] == "failed"
    assert statuses[day2] == "ok"

    db_path.unlink(missing_ok=True)
