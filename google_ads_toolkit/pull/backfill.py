"""Backfill puller.

Iterates daily_snapshot.run() over N days descending from yesterday.
One pull_runs row per day, one PullSummary per day.

Usage:
    from google_ads_toolkit.pull.backfill import run
    summaries = run(cfg, days=90)
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from rich.console import Console

from google_ads_toolkit.config import ToolkitConfig
from google_ads_toolkit.pull.daily_snapshot import PullSummary
from google_ads_toolkit.pull.daily_snapshot import run as daily_run

logger = logging.getLogger(__name__)
console = Console(stderr=True)


def run(cfg: ToolkitConfig, days: int, start_date: str | None = None) -> list[PullSummary]:
    """Pull N days of history, descending from a starting point.

    Each day is an independent pull_runs transaction — a failure on one day
    does not abort the rest of the backfill.

    Args:
        cfg: loaded ToolkitConfig
        days: number of days to backfill (e.g. 90)
        start_date: ISO date string (YYYY-MM-DD) to start counting back from.
                    Defaults to yesterday when None.

    Returns:
        list of PullSummary, one per day (may include 'failed' entries)
    """

    anchor = date.fromisoformat(start_date) if start_date else date.today() - timedelta(days=1)
    summaries: list[PullSummary] = []

    for i in range(days):
        pull_date = (anchor - timedelta(days=i)).isoformat()
        console.print(f"[dim]backfill day {i + 1}/{days}: {pull_date}[/dim]")
        try:
            summary = daily_run(cfg, date=pull_date)
        except Exception as exc:  # noqa: BLE001
            # Unexpected error: log and continue with next day
            logger.error("backfill day %s failed unexpectedly: %s", pull_date, exc)
            summary = PullSummary(
                run_id="",
                date=pull_date,
                status="failed",
                error=str(exc),
            )
        summaries.append(summary)

    ok = sum(1 for s in summaries if s.status == "ok")
    partial = sum(1 for s in summaries if s.status == "partial")
    failed = sum(1 for s in summaries if s.status == "failed")
    console.print(
        f"backfill complete: {days} days — "
        f"[green]{ok} ok[/green] / "
        f"[yellow]{partial} partial[/yellow] / "
        f"[red]{failed} failed[/red]"
    )
    return summaries
