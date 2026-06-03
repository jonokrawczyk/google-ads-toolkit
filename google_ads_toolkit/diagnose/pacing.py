"""pacing — month-to-date spend pacing detector.

Two sub-checks per campaign:
  (a) Overpacing: MTD actual > 1.3x expected (HIGH)
  (b) Underpacing: MTD actual < 0.7x expected (MEDIUM)

Expected = daily_budget_micros * days_elapsed_in_month.
Budget is pulled from campaign_budgets via the campaign's budget_id.

DETECTOR: pacing
"""

from __future__ import annotations

import sqlite3
from datetime import date

from google_ads_toolkit.diagnose.base import HIGH, MEDIUM, Finding, write_finding

DETECTOR = "pacing"

DEFAULT_THRESHOLDS: dict = {
    # Ratio above which we flag overpacing
    "overpace_ratio": 1.30,
    # Ratio below which we flag underpacing
    "underpace_ratio": 0.70,
    # Minimum days elapsed in month before we flag anything
    "min_days_elapsed": 3,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect campaigns pacing significantly over or under budget.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    month_start = anchor.replace(day=1).isoformat()
    month_end = anchor.isoformat()
    days_elapsed = anchor.day  # day 1 = 1 day elapsed

    if days_elapsed < t["min_days_elapsed"]:
        return []

    rows = conn.execute(
        """
        SELECT
            c.campaign_id,
            c.name,
            c.budget_id,
            cb.amount_micros       AS daily_budget_micros,
            COALESCE(SUM(cd.cost_micros), 0) AS mtd_spend
        FROM campaigns c
        LEFT JOIN campaign_budgets cb ON cb.budget_id = c.budget_id
        LEFT JOIN campaign_daily cd
               ON cd.campaign_id = c.campaign_id
              AND cd.customer_id  = c.customer_id
              AND cd.date BETWEEN :month_start AND :month_end
        WHERE c.customer_id = :customer_id
          AND c.status = 'ENABLED'
        GROUP BY c.campaign_id, c.name, c.budget_id, cb.amount_micros
        """,
        {
            "customer_id": customer_id,
            "month_start": month_start,
            "month_end": month_end,
        },
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        daily_budget = row["daily_budget_micros"]
        if not daily_budget or daily_budget <= 0:
            continue

        expected = daily_budget * days_elapsed
        actual = int(row["mtd_spend"])
        if expected == 0:
            continue

        ratio = actual / expected
        is_over = ratio > t["overpace_ratio"]
        is_under = ratio < t["underpace_ratio"]

        if not (is_over or is_under):
            continue

        direction = "overpacing" if is_over else "underpacing"
        severity = HIGH if is_over else MEDIUM

        actual_usd = actual / 1_000_000
        expected_usd = expected / 1_000_000
        budget_usd = daily_budget / 1_000_000

        summary = (
            f"{row['name']}: {direction} at {ratio:.0%} of expected MTD spend "
            f"(${actual_usd:.2f} actual vs ${expected_usd:.2f} expected, "
            f"${budget_usd:.2f}/day budget, day {days_elapsed} of month)"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=severity,
            scope=None,
            entity_type="campaign",
            entity_id=row["campaign_id"],
            entity_name=row["name"],
            customer_id=customer_id,
            summary=summary,
            details={
                "month_start": month_start,
                "as_of": month_end,
                "days_elapsed": days_elapsed,
                "daily_budget_micros": int(daily_budget),
                "expected_mtd_micros": int(expected),
                "actual_mtd_micros": actual,
                "pacing_ratio": round(ratio, 4),
                "direction": direction,
            },
            recommended_action={
                "action": "investigate",
                "target": {"campaign_id": row["campaign_id"], "campaign_name": row["name"]},
                "params": {"direction": direction, "pacing_ratio": round(ratio, 4)},
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
