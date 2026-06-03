"""budget_limited — search budget lost impression share detector.

Flags ENABLED campaigns where search_budget_lost_impression_share > 20%
over a trailing 7-day window. BOF (bottom-of-funnel) campaigns (name contains
a configured marker, 'BOF' by default) get HIGH severity. All others get MEDIUM.

DETECTOR: budget_limited
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import HIGH, MEDIUM, Finding, write_finding

DETECTOR = "budget_limited"

DEFAULT_THRESHOLDS: dict = {
    # Average search_budget_lost_IS above this triggers a finding (0.20 = 20%)
    "max_budget_lost_is": 0.20,
    # Trailing window in days
    "window_days": 7,
    # Campaign name substrings that indicate a BOF campaign (case-insensitive)
    "bof_markers": ["BOF"],
}


def _is_bof(name: str, markers: list[str]) -> bool:
    name_lower = name.lower()
    return any(m.lower() in name_lower for m in markers)


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect campaigns losing impression share due to budget constraints.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_start = (anchor - timedelta(days=t["window_days"] - 1)).isoformat()
    window_end = anchor.isoformat()

    rows = conn.execute(
        """
        SELECT
            c.campaign_id,
            c.name,
            AVG(cd.search_budget_lost_impression_share) AS avg_budget_lost_is,
            COUNT(cd.date) AS days_with_data
        FROM campaigns c
        JOIN campaign_daily cd
          ON cd.campaign_id = c.campaign_id
         AND cd.customer_id = c.customer_id
        WHERE c.customer_id = :customer_id
          AND c.status = 'ENABLED'
          AND cd.date BETWEEN :window_start AND :window_end
          AND cd.search_budget_lost_impression_share IS NOT NULL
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
        avg_lost = row["avg_budget_lost_is"]
        if avg_lost is None or avg_lost <= t["max_budget_lost_is"]:
            continue

        is_bof = _is_bof(row["name"], t["bof_markers"])
        severity = HIGH if is_bof else MEDIUM

        pct = round(avg_lost * 100, 1)
        summary = (
            f"{row['name']}: avg budget-lost IS {pct}% over {t['window_days']} days "
            f"(threshold {t['max_budget_lost_is'] * 100:.0f}%)"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=severity,
            scope="BOF" if is_bof else None,
            entity_type="campaign",
            entity_id=row["campaign_id"],
            entity_name=row["name"],
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {window_end}",
                "avg_budget_lost_impression_share": round(avg_lost, 4),
                "threshold": t["max_budget_lost_is"],
                "days_with_data": row["days_with_data"],
                "is_bof": is_bof,
            },
            recommended_action={
                "action": "increase_budget",
                "target": {"campaign_id": row["campaign_id"], "campaign_name": row["name"]},
                "params": {"reason": f"Budget-lost IS averaged {pct}% over trailing 7 days"},
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
