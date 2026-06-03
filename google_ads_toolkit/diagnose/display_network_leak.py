"""display_network_leak — display network delivery check for Search campaigns.

Flags Search campaigns where the content network setting is enabled, which
causes ads to serve on the Display Network against the plan's intent.

Schema note: the column network_settings_target_content_network (INTEGER 0/1)
is present in the campaigns table in the v1 schema. No schema gap.

DETECTOR: display_network_leak
"""

from __future__ import annotations

import sqlite3

from google_ads_toolkit.diagnose.base import HIGH, Finding, write_finding

DETECTOR = "display_network_leak"

DEFAULT_THRESHOLDS: dict = {
    # Channel type to check (we only care about Search campaigns bleeding to Display)
    "search_channel_type": "SEARCH",
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect Search campaigns with Display Network delivery enabled.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    rows = conn.execute(
        """
        SELECT
            campaign_id,
            name,
            network_settings_target_content_network,
            network_settings_target_partner_search_network
        FROM campaigns
        WHERE customer_id = :customer_id
          AND status = 'ENABLED'
          AND advertising_channel_type = :channel_type
          AND (
                network_settings_target_content_network = 1
             OR network_settings_target_partner_search_network = 1
          )
        """,
        {
            "customer_id": customer_id,
            "channel_type": t["search_channel_type"],
        },
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        enabled_networks = []
        if row["network_settings_target_content_network"]:
            enabled_networks.append("Display Network (content)")
        if row["network_settings_target_partner_search_network"]:
            enabled_networks.append("Partner Search Network")

        networks_str = " + ".join(enabled_networks)
        summary = (
            f"{row['name']}: SEARCH campaign has {networks_str} enabled "
            f"(ads may serve outside Google Search)"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=HIGH,
            scope=None,
            entity_type="campaign",
            entity_id=row["campaign_id"],
            entity_name=row["name"],
            customer_id=customer_id,
            summary=summary,
            details={
                "advertising_channel_type": t["search_channel_type"],
                "content_network_enabled": bool(row["network_settings_target_content_network"]),
                "partner_search_enabled": bool(row["network_settings_target_partner_search_network"]),
                "enabled_networks": enabled_networks,
            },
            recommended_action={
                "action": "investigate",
                "target": {"campaign_id": row["campaign_id"], "campaign_name": row["name"]},
                "params": {
                    "disable_content_network": bool(
                        row["network_settings_target_content_network"]
                    ),
                    "disable_partner_search": bool(
                        row["network_settings_target_partner_search_network"]
                    ),
                    "note": "Per v2 plan: Display expansion off for all Search campaigns",
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
