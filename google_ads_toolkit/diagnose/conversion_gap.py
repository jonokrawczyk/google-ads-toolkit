"""conversion_gap — spend-with-zero-conversions detector.

Flags campaigns that spent above threshold in a trailing 48-hour window
but recorded zero conversions, while at least one tracked conversion_action
for this customer is ENABLED and has a recent last_conversion_date.

This catches broken tracking — the 2.0 relaunch hypothesis.

DETECTOR: conversion_gap
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import CRITICAL, Finding, write_finding

DETECTOR = "conversion_gap"

DEFAULT_THRESHOLDS: dict = {
    # Minimum spend in micros over the 48h window to trigger check
    "min_spend_micros": 200_000_000,  # $200
    # Conversion action last_conversion_date must be within this many days
    "max_conversion_action_staleness_days": 7,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect campaigns spending with zero conversions while tracking looks healthy.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_end = anchor.isoformat()
    window_start = (anchor - timedelta(days=1)).isoformat()  # 48h = 2 days

    # Check whether any ENABLED conversion action has fired recently
    staleness_cutoff = (
        anchor - timedelta(days=t["max_conversion_action_staleness_days"])
    ).isoformat()

    healthy_actions = conn.execute(
        """
        SELECT COUNT(*) AS n
        FROM conversion_actions
        WHERE customer_id = :customer_id
          AND status = 'ENABLED'
          AND last_conversion_date >= :cutoff
        """,
        {"customer_id": customer_id, "cutoff": staleness_cutoff},
    ).fetchone()

    has_healthy_tracking = (healthy_actions["n"] or 0) > 0

    if not has_healthy_tracking:
        # Tracking is stale across the board — not a campaign-level issue
        return []

    rows = conn.execute(
        """
        SELECT
            c.campaign_id,
            c.name,
            SUM(cd.cost_micros)   AS total_spend,
            SUM(cd.conversions)   AS total_conversions
        FROM campaigns c
        JOIN campaign_daily cd
          ON cd.campaign_id = c.campaign_id
         AND cd.customer_id = c.customer_id
        WHERE c.customer_id = :customer_id
          AND c.status = 'ENABLED'
          AND cd.date BETWEEN :window_start AND :window_end
        GROUP BY c.campaign_id, c.name
        """,
        {
            "customer_id": customer_id,
            "window_start": window_start,
            "window_end": window_end,
        },
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        spend = int(row["total_spend"] or 0)
        convs = float(row["total_conversions"] or 0)

        if spend < t["min_spend_micros"]:
            continue
        if convs > 0:
            continue

        spend_usd = spend / 1_000_000
        summary = (
            f"{row['name']}: ${spend_usd:.2f} spend over 48h with 0 conversions "
            f"while account conversion tracking appears healthy"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=CRITICAL,
            scope=None,
            entity_type="campaign",
            entity_id=row["campaign_id"],
            entity_name=row["name"],
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {window_end}",
                "spend_micros": spend,
                "conversions": convs,
                "threshold_spend_micros": t["min_spend_micros"],
                "healthy_conversion_actions": int(healthy_actions["n"] or 0),
                "staleness_cutoff": staleness_cutoff,
            },
            recommended_action={
                "action": "investigate",
                "target": {"campaign_id": row["campaign_id"], "campaign_name": row["name"]},
                "params": {
                    "checklist": [
                        "conversion_tag_firing",
                        "ga4_events",
                        "hubspot_form_tracking",
                        "landing_page_form_url",
                    ]
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
