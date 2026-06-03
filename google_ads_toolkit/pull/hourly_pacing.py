"""Hourly pacing puller.

Light pull: campaigns + campaign_budgets for today only. Writes a
pacing_events row per campaign.

Usage:
    from google_ads_toolkit.pull.hourly_pacing import run
    summary = run(cfg)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from rich.console import Console
from rich.table import Table

from google_ads_toolkit.config import ToolkitConfig
from google_ads_toolkit.util.secrets import redact

logger = logging.getLogger(__name__)
console = Console(stderr=True)


@dataclass
class PacingSummary:
    """Return value from hourly_pacing.run()."""

    run_id: str
    pacing_rows: int = 0
    status: str = "ok"  # 'ok' | 'failed'
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    ended_at: datetime | None = None
    error: str | None = None


def run(cfg: ToolkitConfig) -> PacingSummary:
    """Pull today's campaign spend + budgets and write pacing_events rows.

    Returns a PacingSummary.
    """
    from google_ads_toolkit.client import build_client
    from google_ads_toolkit.db.snapshot import upsert_dim_generic, upsert_fact_generic
    from google_ads_toolkit.gaql import budgets as budgets_mod
    from google_ads_toolkit.gaql import campaigns as campaigns_mod
    from google_ads_toolkit.pull.base import (
        PullContext,
        begin_run,
        finalize_run,
        run_query,
    )

    today = date.today().isoformat()
    started_at = datetime.now(UTC)
    summary = PacingSummary(run_id="", started_at=started_at)

    conn, run_id = begin_run(
        cfg.db_path,
        puller_name="hourly_pacing",
        customer_id=cfg.customer_id,
        api_version=cfg.api_version,
        date_range_start=today,
        date_range_end=today,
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

    try:
        # 1. Pull campaign_budgets (dim only, no date kwargs)
        budget_query = budgets_mod.format_query()
        budget_by_id: dict[str, dict] = {}
        for api_row in run_query(ctx, budget_query):
            dim = budgets_mod.parse_row(api_row)
            upsert_dim_generic(conn, "campaign_budgets", dim)
            budget_by_id[dim["budget_id"]] = dim

        # 2. Pull campaigns for today only
        campaign_query = campaigns_mod.format_query(start_date=today, end_date=today)
        captured_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        pacing_rows = 0
        for api_row in run_query(ctx, campaign_query):
            dim, fact = campaigns_mod.parse_row(api_row)
            upsert_dim_generic(conn, "campaigns", dim)
            upsert_fact_generic(conn, "campaign_daily", fact)

            campaign_id = dim["campaign_id"]
            budget_id = dim.get("budget_id")
            cost_today_micros = fact.get("cost_micros") or 0

            # Look up budget amount
            budget_info = budget_by_id.get(budget_id or "", {})
            daily_budget_micros = budget_info.get("amount_micros")

            # Pacing ratio: cost_today / expected_spend_by_now
            # Expected = daily_budget * (hours_elapsed / 24)
            pacing_ratio: float | None = None
            if daily_budget_micros and daily_budget_micros > 0:
                now_utc = datetime.now(UTC)
                hours_elapsed = now_utc.hour + now_utc.minute / 60.0
                if hours_elapsed > 0:
                    expected = daily_budget_micros * (hours_elapsed / 24.0)
                    pacing_ratio = cost_today_micros / expected if expected > 0 else None

            # TODO(wave-6): add campaign.serving_status / delivery_status if
            # a dedicated delivery_status field is surfaced by the API.
            # For now store campaign status as a proxy.
            delivery_status = dim.get("serving_status") or dim.get("status")

            pacing_row = {
                "captured_at": captured_at,
                "campaign_id": campaign_id,
                "customer_id": dim["customer_id"],
                "budget_id": budget_id,
                "daily_budget_micros": daily_budget_micros,
                "cost_today_micros": cost_today_micros,
                "pacing_ratio": pacing_ratio,
                "delivery_status": delivery_status,
            }
            upsert_fact_generic(conn, "pacing_events", pacing_row)
            pacing_rows += 1

        summary.pacing_rows = pacing_rows
        summary.ended_at = datetime.now(UTC)

        finalize_run(
            conn,
            run_id,
            status="ok",
            rows_written=pacing_rows,
            tables_touched=["campaign_budgets", "campaigns", "campaign_daily", "pacing_events"],
            started_at=started_at,
        )

        _print_summary(summary)
        return summary

    except Exception as exc:  # noqa: BLE001
        err = redact(str(exc))
        logger.error("hourly_pacing failed: %s", err)
        conn.rollback()
        conn.close()
        summary.status = "failed"
        summary.error = err
        summary.ended_at = datetime.now(UTC)
        return summary


def _print_summary(summary: PacingSummary) -> None:
    t = Table(title="hourly_pacing")
    t.add_column("Metric", style="cyan")
    t.add_column("Value", justify="right")
    t.add_row("pacing_events written", str(summary.pacing_rows))
    t.add_row("status", summary.status)
    console.print(t)
