"""spend_collapse — week-over-week spend drop detector.

Flags ENABLED campaigns that lost >= 80% of spend between the prior 7-day
window and the current 7-day window. A 100% drop on an ENABLED campaign is
CRITICAL (an example campaign scenario where an active campaign suddenly stops spending).

DETECTOR: spend_collapse
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import CRITICAL, HIGH, Finding, write_finding

DETECTOR = "spend_collapse"

DEFAULT_THRESHOLDS: dict = {
    # Minimum drop fraction to emit a finding (0.8 = 80%)
    "min_drop_fraction": 0.80,
    # Prior window must have at least this much spend (micros) to count
    "min_prior_spend_micros": 1_000_000,  # $1
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect campaigns with a >= 80% week-over-week spend collapse.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    # Current window: [anchor-6 .. anchor]
    cur_end = anchor
    cur_start = anchor - timedelta(days=6)
    # Prior window: [anchor-13 .. anchor-7]
    prior_end = anchor - timedelta(days=7)
    prior_start = anchor - timedelta(days=13)

    rows = conn.execute(
        """
        SELECT
            c.campaign_id,
            c.name            AS campaign_name,
            c.status,
            COALESCE(SUM(CASE WHEN cd.date BETWEEN :prior_start AND :prior_end
                              THEN cd.cost_micros ELSE 0 END), 0) AS prior_spend,
            COALESCE(SUM(CASE WHEN cd.date BETWEEN :cur_start AND :cur_end
                              THEN cd.cost_micros ELSE 0 END), 0) AS cur_spend
        FROM campaigns c
        LEFT JOIN campaign_daily cd
               ON cd.campaign_id = c.campaign_id
              AND cd.customer_id  = c.customer_id
        WHERE c.customer_id = :customer_id
          AND c.status = 'ENABLED'
        GROUP BY c.campaign_id, c.name, c.status
        """,
        {
            "customer_id": customer_id,
            "prior_start": prior_start.isoformat(),
            "prior_end": prior_end.isoformat(),
            "cur_start": cur_start.isoformat(),
            "cur_end": cur_end.isoformat(),
        },
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        prior = int(row["prior_spend"])
        cur = int(row["cur_spend"])

        if prior < t["min_prior_spend_micros"]:
            continue

        if prior == 0:
            continue

        drop_fraction = (prior - cur) / prior
        if drop_fraction < t["min_drop_fraction"]:
            continue

        severity = CRITICAL if drop_fraction == 1.0 else HIGH

        # 14-day daily trend for details
        trend_rows = conn.execute(
            """
            SELECT date, cost_micros
            FROM campaign_daily
            WHERE campaign_id = :cid
              AND date BETWEEN :start AND :end
            ORDER BY date
            """,
            {
                "cid": row["campaign_id"],
                "start": prior_start.isoformat(),
                "end": cur_end.isoformat(),
            },
        ).fetchall()
        trend = {r["date"]: r["cost_micros"] for r in trend_rows}

        prior_usd = prior / 1_000_000
        cur_usd = cur / 1_000_000
        pct = round(drop_fraction * 100, 1)
        summary = (
            f"{row['campaign_name']}: spend dropped {pct}% "
            f"(${prior_usd:.2f} prior week -> ${cur_usd:.2f} this week)"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=severity,
            scope=None,
            entity_type="campaign",
            entity_id=row["campaign_id"],
            entity_name=row["campaign_name"],
            customer_id=customer_id,
            summary=summary,
            details={
                "prior_window": f"{prior_start} to {prior_end}",
                "current_window": f"{cur_start} to {cur_end}",
                "prior_spend_micros": prior,
                "current_spend_micros": cur,
                "drop_fraction": round(drop_fraction, 4),
                "trailing_14d_daily_spend": trend,
                "campaign_status": row["status"],
            },
            recommended_action={
                "action": "investigate",
                "target": {
                    "campaign_id": row["campaign_id"],
                    "campaign_name": row["campaign_name"],
                },
                "params": {
                    "checklist": [
                        "bidding_strategy",
                        "quality_score",
                        "landing_page_url",
                        "disapproved_ads",
                        "negative_cannibalization",
                        "conversion_tracking",
                        "budget",
                    ]
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
