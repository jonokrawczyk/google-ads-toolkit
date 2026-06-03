"""ad_strength — RSA ad strength detector.

Flags ENABLED RSA ads with ad_strength of POOR or AVERAGE in ENABLED ad groups.

DETECTOR: ad_strength
"""

from __future__ import annotations

import sqlite3

from google_ads_toolkit.diagnose.base import MEDIUM, Finding, write_finding

DETECTOR = "ad_strength"

DEFAULT_THRESHOLDS: dict = {
    # Ad strength values to flag (case matches schema values)
    "flagged_strengths": ["POOR", "AVERAGE"],
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect RSA ads with below-target ad strength.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    placeholders = ",".join("?" * len(t["flagged_strengths"]))
    rows = conn.execute(
        f"""
        SELECT
            a.ad_group_id,
            a.ad_id,
            a.campaign_id,
            a.ad_strength,
            a.type AS ad_type,
            ag.name AS ag_name,
            ag.status AS ag_status,
            c.name AS campaign_name,
            c.status AS campaign_status
        FROM ads a
        JOIN ad_groups ag ON ag.ad_group_id = a.ad_group_id
        JOIN campaigns c  ON c.campaign_id  = a.campaign_id
        WHERE a.customer_id = ?
          AND a.type = 'RESPONSIVE_SEARCH_AD'
          AND a.status = 'ENABLED'
          AND ag.status = 'ENABLED'
          AND a.ad_strength IN ({placeholders})
        """,
        [customer_id, *t["flagged_strengths"]],
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        entity_id = f"{row['ad_group_id']}:{row['ad_id']}"
        entity_name = f"ad {row['ad_id']} in [{row['ag_name']}]"

        summary = (
            f"{entity_name}: RSA ad strength is {row['ad_strength']} "
            f"in campaign {row['campaign_name']}"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=MEDIUM,
            scope=None,
            entity_type="ad",
            entity_id=entity_id,
            entity_name=entity_name,
            customer_id=customer_id,
            summary=summary,
            details={
                "ad_strength": row["ad_strength"],
                "ad_type": row["ad_type"],
                "campaign_id": row["campaign_id"],
                "campaign_name": row["campaign_name"],
                "campaign_status": row["campaign_status"],
                "ad_group_id": row["ad_group_id"],
                "ad_group_name": row["ag_name"],
                "ad_group_status": row["ag_status"],
            },
            recommended_action={
                "action": "investigate",
                "target": {"ad_group_id": row["ad_group_id"], "ad_id": row["ad_id"]},
                "params": {
                    "checklist": [
                        "add_unique_headlines",
                        "avoid_keyword_stuffing",
                        "add_pinned_headlines",
                        "diversify_descriptions",
                    ]
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
