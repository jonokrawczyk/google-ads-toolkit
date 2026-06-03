"""auction_loss — impression share decline detector.

Flags campaigns where the trailing 7-day search_impression_share has declined
> 15% vs the 28-day baseline average.

DETECTOR: auction_loss
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import MEDIUM, Finding, write_finding

DETECTOR = "auction_loss"

DEFAULT_THRESHOLDS: dict = {
    # IS decline fraction that triggers a finding (0.15 = 15%)
    "min_decline_fraction": 0.15,
    # Recent window in days for comparison
    "recent_window_days": 7,
    # Baseline window in days
    "baseline_window_days": 28,
    # Minimum baseline IS to consider meaningful (avoid noise from near-zero)
    "min_baseline_is": 0.05,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect campaigns losing impression share vs recent baseline.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    recent_end = anchor
    recent_start = anchor - timedelta(days=t["recent_window_days"] - 1)
    baseline_end = anchor - timedelta(days=t["recent_window_days"])
    baseline_start = anchor - timedelta(days=t["baseline_window_days"] - 1)

    rows = conn.execute(
        """
        SELECT
            c.campaign_id,
            c.name,
            AVG(CASE WHEN cd.date BETWEEN :baseline_start AND :baseline_end
                     THEN cd.search_impression_share END) AS baseline_is,
            AVG(CASE WHEN cd.date BETWEEN :recent_start AND :recent_end
                     THEN cd.search_impression_share END) AS recent_is
        FROM campaigns c
        JOIN campaign_daily cd
          ON cd.campaign_id = c.campaign_id
         AND cd.customer_id  = c.customer_id
        WHERE c.customer_id = :customer_id
          AND c.status = 'ENABLED'
          AND cd.search_impression_share IS NOT NULL
        GROUP BY c.campaign_id, c.name
        """,
        {
            "customer_id": customer_id,
            "baseline_start": baseline_start.isoformat(),
            "baseline_end": baseline_end.isoformat(),
            "recent_start": recent_start.isoformat(),
            "recent_end": recent_end.isoformat(),
        },
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        baseline = row["baseline_is"]
        recent = row["recent_is"]

        if baseline is None or recent is None:
            continue
        if baseline < t["min_baseline_is"]:
            continue

        decline = (baseline - recent) / baseline
        if decline <= t["min_decline_fraction"]:
            continue

        pct = round(decline * 100, 1)
        summary = (
            f"{row['name']}: search IS dropped {pct}% "
            f"({baseline:.1%} 28-day baseline -> {recent:.1%} trailing 7 days)"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=MEDIUM,
            scope=None,
            entity_type="campaign",
            entity_id=row["campaign_id"],
            entity_name=row["name"],
            customer_id=customer_id,
            summary=summary,
            details={
                "baseline_window": f"{baseline_start} to {baseline_end}",
                "recent_window": f"{recent_start} to {recent_end}",
                "baseline_impression_share": round(float(baseline), 4),
                "recent_impression_share": round(float(recent), 4),
                "decline_fraction": round(decline, 4),
            },
            recommended_action={
                "action": "investigate",
                "target": {"campaign_id": row["campaign_id"], "campaign_name": row["name"]},
                "params": {
                    "checklist": [
                        "budget_lost_is",
                        "rank_lost_is",
                        "quality_score",
                        "bid_changes",
                    ]
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
