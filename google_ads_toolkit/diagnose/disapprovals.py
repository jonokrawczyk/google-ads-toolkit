"""disapprovals — ad disapproval and limited approval detector.

Flags ads currently in DISAPPROVED or APPROVED_LIMITED status.
CRITICAL when the ad sits in an ENABLED ad group inside an ENABLED campaign.

DETECTOR: disapprovals
"""

from __future__ import annotations

import sqlite3

from google_ads_toolkit.diagnose.base import CRITICAL, MEDIUM, Finding, write_finding

DETECTOR = "disapprovals"

DEFAULT_THRESHOLDS: dict = {
    # Approval statuses to flag
    "flagged_statuses": ["DISAPPROVED", "APPROVED_LIMITED"],
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect disapproved or limited ads.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    placeholders = ",".join("?" * len(t["flagged_statuses"]))
    rows = conn.execute(
        f"""
        SELECT
            a.ad_group_id,
            a.ad_id,
            a.campaign_id,
            a.approval_status,
            a.policy_topics,
            a.type          AS ad_type,
            ag.status       AS ag_status,
            c.status        AS campaign_status,
            c.name          AS campaign_name,
            ag.name         AS ag_name
        FROM ads a
        JOIN ad_groups ag ON ag.ad_group_id = a.ad_group_id
        JOIN campaigns c  ON c.campaign_id  = a.campaign_id
        WHERE a.customer_id = ?
          AND a.approval_status IN ({placeholders})
        """,
        [customer_id, *t["flagged_statuses"]],
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        fully_active = row["ag_status"] == "ENABLED" and row["campaign_status"] == "ENABLED"
        severity = CRITICAL if fully_active else MEDIUM

        entity_id = f"{row['ad_group_id']}:{row['ad_id']}"
        entity_name = f"ad {row['ad_id']} in [{row['ag_name']}]"

        status_label = row["approval_status"]
        summary = (
            f"{entity_name}: {status_label} in campaign {row['campaign_name']} "
            f"(campaign={row['campaign_status']}, ad_group={row['ag_status']})"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=severity,
            scope=None,
            entity_type="ad",
            entity_id=entity_id,
            entity_name=entity_name,
            customer_id=customer_id,
            summary=summary,
            details={
                "approval_status": status_label,
                "ad_type": row["ad_type"],
                "policy_topics": row["policy_topics"],
                "campaign_id": row["campaign_id"],
                "campaign_name": row["campaign_name"],
                "campaign_status": row["campaign_status"],
                "ad_group_id": row["ad_group_id"],
                "ad_group_name": row["ag_name"],
                "ad_group_status": row["ag_status"],
            },
            recommended_action={
                "action": "investigate",
                "target": {
                    "ad_group_id": row["ad_group_id"],
                    "ad_id": row["ad_id"],
                },
                "params": {
                    "approval_status": status_label,
                    "policy_topics": row["policy_topics"],
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
