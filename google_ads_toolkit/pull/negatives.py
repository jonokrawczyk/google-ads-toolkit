"""Negatives pull orchestrator.

Runs all 6 negative-related GAQL queries in a single transaction and upserts
results into the corresponding dimension tables:

    customer_negative_criteria   ← customer_negatives.QUERY
    shared_sets                  ← shared_negatives.SHARED_SETS_QUERY
    shared_criteria              ← shared_negatives.SHARED_CRITERIA_QUERY
    campaign_shared_sets         ← shared_negatives.CAMPAIGN_SHARED_SETS_QUERY
    campaign_negative_criteria   ← campaign_ad_group_negatives.CAMPAIGN_NEGATIVES_QUERY
    ad_group_negative_criteria   ← campaign_ad_group_negatives.AD_GROUP_NEGATIVES_QUERY

Usage:
    from google_ads_toolkit.pull.negatives import run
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

# Ordered list of (label, query_constant, parse_fn_name, target_table)
# Populated inside run() to avoid circular imports at module load time.

_TABLES = [
    "customer_negative_criteria",
    "shared_sets",
    "shared_criteria",
    "campaign_shared_sets",
    "campaign_negative_criteria",
    "ad_group_negative_criteria",
]


def run(cfg: ToolkitConfig) -> PullSummary:  # noqa: C901
    """Pull all negative-criteria resources for the active account.

    Args:
        cfg: loaded ToolkitConfig

    Returns:
        PullSummary with rows_by_module keyed by table name and overall status.
    """
    from google_ads_toolkit.client import build_client
    from google_ads_toolkit.db.snapshot import upsert_dim_generic
    from google_ads_toolkit.gaql import campaign_ad_group_negatives as cagn
    from google_ads_toolkit.gaql import customer_negatives as cn
    from google_ads_toolkit.gaql import shared_negatives as sn
    from google_ads_toolkit.pull.base import (
        PullContext,
        begin_run,
        finalize_run,
        run_query,
    )

    started_at = datetime.now(UTC)
    today = started_at.strftime("%Y-%m-%d")

    summary = PullSummary(run_id="", date=today, started_at=started_at)

    conn, run_id = begin_run(
        cfg.db_path,
        puller_name="negatives",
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

    # 6-query plan: (label, query_str, parse_fn, target_table)
    plan = [
        (
            "customer_negative_criteria",
            cn.QUERY,
            cn.parse_row,
            "customer_negative_criteria",
        ),
        (
            "shared_sets",
            sn.SHARED_SETS_QUERY,
            sn.parse_shared_set_row,
            "shared_sets",
        ),
        (
            "shared_criteria",
            sn.SHARED_CRITERIA_QUERY,
            sn.parse_shared_criterion_row,
            "shared_criteria",
        ),
        (
            "campaign_shared_sets",
            sn.CAMPAIGN_SHARED_SETS_QUERY,
            sn.parse_campaign_shared_set_row,
            "campaign_shared_sets",
        ),
        (
            "campaign_negative_criteria",
            cagn.CAMPAIGN_NEGATIVES_QUERY,
            cagn.parse_campaign_negative_row,
            "campaign_negative_criteria",
        ),
        (
            "ad_group_negative_criteria",
            cagn.AD_GROUP_NEGATIVES_QUERY,
            cagn.parse_ad_group_negative_row,
            "ad_group_negative_criteria",
        ),
    ]

    total_rows = 0
    tables_touched: list[str] = []
    any_partial = False
    hard_error: str | None = None

    for label, query, parse_fn, table in plan:
        rows_written = 0
        mod_status = "ok"
        mod_error: str | None = None

        try:
            for api_row in run_query(ctx, query):
                parsed = parse_fn(api_row)
                upsert_dim_generic(conn, table, parsed)
                rows_written += 1
        except Exception as exc:  # noqa: BLE001
            is_google_ads_exc = type(exc).__name__ in (
                "GoogleAdsException",
                "GoogleAdsFailure",
            ) or hasattr(exc, "failure")

            if is_google_ads_exc:
                mod_error = redact(str(exc))
                logger.warning("GoogleAdsException in negatives/%s: %s", label, mod_error)
                mod_status = "partial_failure"
                any_partial = True
            else:
                # Non-google-ads hard failure: roll back entire transaction
                hard_error = redact(str(exc))
                logger.error("hard failure in negatives/%s: %s", label, hard_error)
                conn.rollback()
                conn.close()
                summary.status = "failed"
                summary.error = hard_error
                summary.ended_at = datetime.now(UTC)
                _print_summary_table(summary)
                return summary

        summary.rows_by_module[label] = rows_written
        summary.status_by_module[label] = mod_status
        total_rows += rows_written

        if mod_status == "partial_failure":
            any_partial = True

        if table not in tables_touched:
            tables_touched.append(table)

    overall_status = "partial" if any_partial else "ok"
    summary.status = overall_status
    summary.ended_at = datetime.now(UTC)

    finalize_run(
        conn,
        run_id,
        status=overall_status,
        rows_written=total_rows,
        tables_touched=tables_touched,
        started_at=started_at,
    )

    _print_summary_table(summary)
    return summary


def _print_summary_table(summary: PullSummary) -> None:
    """Render a compact rich Table with one row per negative table."""
    t = Table(title="pull negatives")
    t.add_column("Table", style="cyan")
    t.add_column("Rows", justify="right")
    t.add_column("Status")

    for label in _TABLES:
        rows = summary.rows_by_module.get(label, 0)
        mod_status = summary.status_by_module.get(label, summary.status)
        colour = {
            "ok": "green",
            "skipped": "yellow",
            "partial_failure": "red",
            "failed": "red",
        }.get(mod_status, "white")
        t.add_row(label, str(rows), f"[{colour}]{mod_status}[/{colour}]")

    console.print(t)
    overall_colour = {"ok": "green", "partial": "yellow", "failed": "red"}.get(
        summary.status, "white"
    )
    console.print(
        f"[{overall_colour}]overall status: {summary.status}[/{overall_colour}]  "
        f"run_id={summary.run_id}"
    )
