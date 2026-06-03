"""Daily snapshot puller.

Orchestrates a full account pull for a single date. Pulls every GAQL module
in parent-first order so dimension tables are populated before fact tables
that reference them.

Usage:
    from google_ads_toolkit.pull.daily_snapshot import run, PullSummary
    summary = run(cfg)          # defaults to yesterday UTC
    summary = run(cfg, date="2026-04-01")
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from rich.console import Console
from rich.table import Table

from google_ads_toolkit.config import ToolkitConfig
from google_ads_toolkit.util.secrets import redact

logger = logging.getLogger(__name__)
console = Console(stderr=True)


@dataclass
class PullSummary:
    """Return value from a daily_snapshot.run() call."""

    run_id: str
    date: str
    rows_by_module: dict[str, int] = field(default_factory=dict)
    # Status per module: 'ok', 'skipped', 'partial_failure'
    status_by_module: dict[str, str] = field(default_factory=dict)
    status: str = "ok"  # 'ok' | 'partial' | 'failed'
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    ended_at: datetime | None = None
    error: str | None = None


# Ordered pull sequence: parents before children for FK-ish integrity.
# Tuples of (module_attr_name, query_kwargs_builder).
# query_kwargs_builder receives (pull_date: str) and returns a dict.
#
# NOTE: 'negatives' is NOT in this list — it is a multi-query pull orchestrator
# (pull/negatives.py) that runs its own transaction. It is invoked as a
# dedicated sub-run in daily_snapshot.run() immediately after the dim-refresh
# pass, before the fact-heavy modules.
_MODULE_ORDER: list[tuple[str, Any]] = [
    ("campaigns", lambda d: {"start_date": d, "end_date": d}),
    ("budgets", lambda d: {}),
    ("ad_groups", lambda d: {"start_date": d, "end_date": d}),
    ("keywords", lambda d: {"start_date": d, "end_date": d}),
    ("ads", lambda d: {"start_date": d, "end_date": d}),
    ("extensions", lambda d: {"start_date": d, "end_date": d}),
    ("conversions", lambda d: {}),
    ("audiences", lambda d: {"start_date": d, "end_date": d}),
    (
        "auction_insights",
        lambda d: {"start_date": d, "end_date": d},
    ),  # will raise NotImplementedError → skipped
    (
        "change_history",
        lambda d: {
            "start_datetime": f"{d} 00:00:00",
            "end_datetime": f"{d} 23:59:59",
        },
    ),
    ("recommendations", lambda d: {}),
    ("quality_score", lambda d: {"start_date": d, "end_date": d}),
    ("search_terms", lambda d: {"start_date": d, "end_date": d}),
]


def _yesterday_utc() -> str:
    return (date.today() - timedelta(days=1)).isoformat()


def run(cfg: ToolkitConfig, date: str | None = None) -> PullSummary:  # noqa: A002
    """Pull all GAQL modules for a single date.

    Args:
        cfg: loaded ToolkitConfig
        date: ISO date string 'YYYY-MM-DD'. Defaults to yesterday UTC.

    Returns:
        PullSummary with per-module row counts and overall status.
    """
    import importlib

    from google_ads_toolkit.client import build_client
    from google_ads_toolkit.pull.base import (
        PullContext,
        begin_run,
        finalize_run,
        run_dim_refresh_module,
        run_puller_module,
    )

    pull_date = date or _yesterday_utc()
    started_at = datetime.now(UTC)

    summary = PullSummary(run_id="", date=pull_date, started_at=started_at)

    # Open connection + begin transaction
    conn, run_id = begin_run(
        cfg.db_path,
        puller_name="daily_snapshot",
        customer_id=cfg.customer_id,
        api_version=cfg.api_version,
        date_range_start=pull_date,
        date_range_end=pull_date,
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

    total_rows = 0
    tables_touched: list[str] = []
    any_partial = False
    hard_error: str | None = None

    # ---- Dim-refresh pass ----
    # Before the fact loop, run a dim-only pull for every module that has a
    # DIM_QUERY. This guarantees dim tables contain every non-REMOVED entity
    # regardless of activity on the pull date. Without this, new campaigns/
    # ad_groups/keywords/ads/extensions with zero activity never appear in
    # the dim tables and downstream diagnose/report queries cannot see them.
    dim_refresh_modules = ["campaigns", "ad_groups", "ads", "keywords", "extensions"]
    for module_name in dim_refresh_modules:
        gaql_module = importlib.import_module(
            f"google_ads_toolkit.gaql.{module_name}"
        )
        try:
            rows, mod_status, err = run_dim_refresh_module(ctx, gaql_module)
        except Exception as exc:  # noqa: BLE001
            hard_error = redact(str(exc))
            logger.error("hard failure in dim-refresh %s: %s", module_name, hard_error)
            conn.rollback()
            conn.close()
            summary.status = "failed"
            summary.error = hard_error
            summary.ended_at = datetime.now(UTC)
            return summary

        key = f"{module_name}_dim"
        summary.rows_by_module[key] = rows
        summary.status_by_module[key] = mod_status
        total_rows += rows

        if mod_status == "partial_failure":
            any_partial = True

        dim_table = getattr(gaql_module, "DIMENSION_TABLE", None)
        if dim_table and dim_table not in tables_touched:
            tables_touched.append(dim_table)

    # ---- Negatives inline pass ----
    # Run all 6 negative-criteria queries inside the existing transaction (ctx.conn).
    # We import the individual gaql modules directly rather than calling
    # negatives.run() — that would open a second connection and deadlock SQLite.
    try:
        from google_ads_toolkit.db.snapshot import upsert_dim_generic
        from google_ads_toolkit.gaql import campaign_ad_group_negatives as cagn
        from google_ads_toolkit.gaql import customer_negatives as cn
        from google_ads_toolkit.gaql import shared_negatives as sn
        from google_ads_toolkit.pull.base import run_query

        _neg_plan = [
            ("neg_customer_negative_criteria", cn.QUERY,
             cn.parse_row, "customer_negative_criteria"),
            ("neg_shared_sets", sn.SHARED_SETS_QUERY,
             sn.parse_shared_set_row, "shared_sets"),
            ("neg_shared_criteria", sn.SHARED_CRITERIA_QUERY,
             sn.parse_shared_criterion_row, "shared_criteria"),
            ("neg_campaign_shared_sets", sn.CAMPAIGN_SHARED_SETS_QUERY,
             sn.parse_campaign_shared_set_row, "campaign_shared_sets"),
            ("neg_campaign_negative_criteria", cagn.CAMPAIGN_NEGATIVES_QUERY,
             cagn.parse_campaign_negative_row, "campaign_negative_criteria"),
            ("neg_ad_group_negative_criteria", cagn.AD_GROUP_NEGATIVES_QUERY,
             cagn.parse_ad_group_negative_row, "ad_group_negative_criteria"),
        ]

        for label, query, parse_fn, table in _neg_plan:
            neg_rows = 0
            neg_status = "ok"
            try:
                for api_row in run_query(ctx, query):
                    upsert_dim_generic(conn, table, parse_fn(api_row))
                    neg_rows += 1
            except Exception as exc:  # noqa: BLE001
                is_gae = type(exc).__name__ in (
                    "GoogleAdsException", "GoogleAdsFailure"
                ) or hasattr(exc, "failure")
                if is_gae:
                    neg_status = "partial_failure"
                    any_partial = True
                    logger.warning(
                        "GoogleAdsException in daily negatives/%s: %s",
                        label, redact(str(exc)),
                    )
                else:
                    raise

            summary.rows_by_module[label] = neg_rows
            summary.status_by_module[label] = neg_status
            total_rows += neg_rows
            if table not in tables_touched:
                tables_touched.append(table)

    except Exception as exc:  # noqa: BLE001
        hard_error = redact(str(exc))
        logger.error("hard failure in daily negatives pass: %s", hard_error)
        conn.rollback()
        conn.close()
        summary.status = "failed"
        summary.error = hard_error
        summary.ended_at = datetime.now(UTC)
        return summary

    # ---- Fact pass (existing behaviour) ----
    for module_name, kwargs_fn in _MODULE_ORDER:
        gaql_module = importlib.import_module(
            f"google_ads_toolkit.gaql.{module_name}"
        )
        query_kwargs = kwargs_fn(pull_date)

        try:
            rows, mod_status, err = run_puller_module(ctx, gaql_module, query_kwargs)
        except Exception as exc:  # noqa: BLE001
            # Hard (non-google-ads) exception: roll back entire transaction
            hard_error = redact(str(exc))
            logger.error("hard failure in %s: %s", module_name, hard_error)
            conn.rollback()
            conn.close()
            summary.status = "failed"
            summary.error = hard_error
            summary.ended_at = datetime.now(UTC)
            return summary

        summary.rows_by_module[module_name] = rows
        summary.status_by_module[module_name] = mod_status
        total_rows += rows

        if mod_status in ("skipped", "partial_failure"):
            any_partial = True

        # Track tables touched
        dim_table = getattr(gaql_module, "DIMENSION_TABLE", None)
        fact_table = getattr(gaql_module, "FACT_TABLE", None)
        if dim_table and dim_table not in tables_touched:
            tables_touched.append(dim_table)
        if fact_table and fact_table not in tables_touched:
            tables_touched.append(fact_table)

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
    """Render a rich table summarising the run."""
    t = Table(title=f"daily_snapshot {summary.date}")
    t.add_column("Module", style="cyan")
    t.add_column("Rows", justify="right")
    t.add_column("Status")

    for module_name, rows in summary.rows_by_module.items():
        mod_status = summary.status_by_module.get(module_name, "ok")
        colour = {
            "ok": "green",
            "skipped": "yellow",
            "partial_failure": "red",
        }.get(mod_status, "white")
        t.add_row(module_name, str(rows), f"[{colour}]{mod_status}[/{colour}]")

    console.print(t)
    colour = {"ok": "green", "partial": "yellow", "failed": "red"}.get(
        summary.status, "white"
    )
    console.print(
        f"[{colour}]overall status: {summary.status}[/{colour}]  "
        f"run_id={summary.run_id}"
    )
