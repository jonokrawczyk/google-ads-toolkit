"""cpc_drift — keyword CPC ceiling detector.

Flags keywords whose trailing 7-day average CPC exceeds the BOF ceiling
(a configurable default target CPC, set per-campaign).

DETECTOR: cpc_drift
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import HIGH, Finding, write_finding

DETECTOR = "cpc_drift"

DEFAULT_THRESHOLDS: dict = {
    # Default BOF CPC ceiling in USD (from the v2 plan)
    "bof_cpc_ceiling_usd": 15.00,
    # Trailing window in days
    "window_days": 7,
    # Minimum clicks to compute a meaningful average
    "min_clicks": 3,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect keywords with average CPC above the BOF ceiling.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_start = (anchor - timedelta(days=t["window_days"] - 1)).isoformat()
    window_end = anchor.isoformat()

    ceiling_micros = int(t["bof_cpc_ceiling_usd"] * 1_000_000)

    rows = conn.execute(
        """
        SELECT
            kd.ad_group_id,
            kd.criterion_id,
            kd.campaign_id,
            k.text,
            k.match_type,
            SUM(kd.clicks)      AS total_clicks,
            SUM(kd.cost_micros) AS total_cost
        FROM keyword_daily kd
        JOIN keywords k
          ON k.ad_group_id = kd.ad_group_id
         AND k.criterion_id = kd.criterion_id
        WHERE kd.customer_id = :customer_id
          AND kd.date BETWEEN :window_start AND :window_end
        GROUP BY kd.ad_group_id, kd.criterion_id, kd.campaign_id, k.text, k.match_type
        HAVING total_clicks >= :min_clicks
        """,
        {
            "customer_id": customer_id,
            "window_start": window_start,
            "window_end": window_end,
            "min_clicks": t["min_clicks"],
        },
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        total_cost = int(row["total_cost"] or 0)
        total_clicks = int(row["total_clicks"] or 0)
        if total_clicks == 0:
            continue

        avg_cpc_micros = total_cost // total_clicks
        if avg_cpc_micros <= ceiling_micros:
            continue

        avg_cpc_usd = avg_cpc_micros / 1_000_000
        entity_id = f"{row['ad_group_id']}:{row['criterion_id']}"
        entity_name = f"{row['text']} [{row['match_type']}]"

        summary = (
            f"{entity_name}: avg CPC ${avg_cpc_usd:.2f} exceeds "
            f"${t['bof_cpc_ceiling_usd']:.2f} ceiling over {t['window_days']} days "
            f"({total_clicks} clicks)"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=HIGH,
            scope=None,
            entity_type="keyword",
            entity_id=entity_id,
            entity_name=entity_name,
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {window_end}",
                "avg_cpc_micros": avg_cpc_micros,
                "avg_cpc_usd": round(avg_cpc_usd, 2),
                "ceiling_usd": t["bof_cpc_ceiling_usd"],
                "ceiling_micros": ceiling_micros,
                "total_clicks": total_clicks,
                "total_cost_micros": total_cost,
                "campaign_id": row["campaign_id"],
                "ad_group_id": row["ad_group_id"],
                "criterion_id": row["criterion_id"],
            },
            recommended_action={
                "action": "investigate",
                "target": {
                    "ad_group_id": row["ad_group_id"],
                    "criterion_id": row["criterion_id"],
                    "keyword_text": row["text"],
                },
                "params": {
                    "suggested_max_cpc_usd": t["bof_cpc_ceiling_usd"],
                    "reason": "CPC exceeds BOF ceiling from v2 plan",
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
