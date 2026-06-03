"""Account metadata puller.

One-shot pull of the accounts dimension. Run on initial account setup and
on demand — NOT in the nightly loop. Account metadata is static config
(descriptive_name, currency_code, time_zone, manager flag) that rarely
changes, so it rides a dim-with-first_seen_at/last_seen_at semantic, not
a time-series semantic.

Usage:
    from google_ads_toolkit.pull.account_meta import run
    summary = run(cfg)
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from rich.console import Console
from rich.table import Table

from google_ads_toolkit.config import ToolkitConfig
from google_ads_toolkit.pull.daily_snapshot import PullSummary
from google_ads_toolkit.util.secrets import redact

logger = logging.getLogger(__name__)
console = Console(stderr=True)


def run(cfg: ToolkitConfig) -> PullSummary:
    """Pull the accounts dimension (one-shot, not in nightly loop).

    Args:
        cfg: loaded ToolkitConfig

    Returns:
        PullSummary with rows_by_module['accounts'] and overall status.
    """
    import importlib

    from google_ads_toolkit.client import build_client
    from google_ads_toolkit.pull.base import (
        PullContext,
        begin_run,
        finalize_run,
        run_puller_module,
    )

    started_at = datetime.now(UTC)
    today = started_at.strftime("%Y-%m-%d")

    summary = PullSummary(run_id="", date=today, started_at=started_at)

    conn, run_id = begin_run(
        cfg.db_path,
        puller_name="account_meta",
        customer_id=cfg.customer_id,
        api_version=cfg.api_version,
        date_range_start=None,
        date_range_end=None,
    )
    summary.run_id = str(run_id)

    client = build_client(cfg)
    ctx = PullContext(
        db_path=cfg.db_path,
        client=client,
        customer_id=cfg.customer_id,
        started_at=started_at,
        conn=conn,
    )

    gaql_module = importlib.import_module("google_ads_toolkit.gaql.accounts")

    try:
        rows, mod_status, err = run_puller_module(ctx, gaql_module, {})
    except Exception as exc:  # noqa: BLE001
        hard_error = redact(str(exc))
        logger.error("account_meta hard failure: %s", hard_error)
        conn.rollback()
        conn.close()
        summary.status = "failed"
        summary.error = hard_error
        summary.ended_at = datetime.now(UTC)
        _print_summary_table(summary)
        return summary

    summary.rows_by_module["accounts"] = rows
    summary.status_by_module["accounts"] = mod_status

    overall_status = "partial" if mod_status in ("skipped", "partial_failure") else "ok"
    summary.status = overall_status
    summary.ended_at = datetime.now(UTC)

    finalize_run(
        conn,
        run_id,
        status=overall_status,
        rows_written=rows,
        tables_touched=["accounts"] if rows else [],
        started_at=started_at,
    )

    _print_summary_table(summary)
    return summary


def _print_summary_table(summary: PullSummary) -> None:
    """Render a compact rich Table with one row for the accounts pull."""
    t = Table(title="account_meta")
    t.add_column("Module", style="cyan")
    t.add_column("Rows", justify="right")
    t.add_column("Status")

    rows = summary.rows_by_module.get("accounts", 0)
    mod_status = summary.status_by_module.get("accounts", summary.status)
    colour = {
        "ok": "green",
        "skipped": "yellow",
        "partial_failure": "red",
        "failed": "red",
    }.get(mod_status, "white")
    t.add_row("accounts", str(rows), f"[{colour}]{mod_status}[/{colour}]")

    console.print(t)
    overall_colour = {"ok": "green", "partial": "yellow", "failed": "red"}.get(
        summary.status, "white"
    )
    console.print(
        f"[{overall_colour}]overall status: {summary.status}[/{overall_colour}]  "
        f"run_id={summary.run_id}"
    )
