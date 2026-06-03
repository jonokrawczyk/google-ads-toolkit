"""bidding_health — tCPA drift detector.

For tCPA campaigns, flags when the actual 7-day CPA drifts > 50% above target.
Target CPA is read from campaigns.target_cpa_micros or
campaigns.maximize_conversions_target_cpa_micros.

If neither field is populated for a campaign that uses a tCPA-like strategy,
emits an INFO finding documenting the data gap.

Schema gap note: campaigns table has target_cpa_micros and
maximize_conversions_target_cpa_micros — both are present in the v1 schema.
No schema change required.

DETECTOR: bidding_health
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import HIGH, INFO, Finding, write_finding

DETECTOR = "bidding_health"

DEFAULT_THRESHOLDS: dict = {
    # Fraction above target CPA that triggers a HIGH finding (0.5 = 50%)
    "max_cpa_overshoot_fraction": 0.50,
    # Bidding strategy types considered tCPA-like
    "tcpa_strategy_types": ["TARGET_CPA", "MAXIMIZE_CONVERSIONS"],
    # Look-back window in days
    "window_days": 7,
    # Minimum conversions to compute a meaningful actual CPA
    "min_conversions": 1,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect tCPA campaigns where actual CPA drifts above target.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_start = (anchor - timedelta(days=t["window_days"] - 1)).isoformat()
    window_end = anchor.isoformat()

    placeholders = ",".join("?" * len(t["tcpa_strategy_types"]))
    campaign_rows = conn.execute(
        f"""
        SELECT
            c.campaign_id,
            c.name,
            c.bidding_strategy_type,
            c.target_cpa_micros,
            c.maximize_conversions_target_cpa_micros
        FROM campaigns c
        WHERE c.customer_id = ?
          AND c.status = 'ENABLED'
          AND c.bidding_strategy_type IN ({placeholders})
        """,
        [customer_id, *t["tcpa_strategy_types"]],
    ).fetchall()

    findings: list[dict] = []
    for camp in campaign_rows:
        target_micros = camp["target_cpa_micros"] or camp["maximize_conversions_target_cpa_micros"]

        if not target_micros:
            # Data gap: tCPA campaign with no target stored
            summary = (
                f"{camp['name']}: bidding strategy is {camp['bidding_strategy_type']} "
                f"but target_cpa_micros is not populated in the DB"
            )
            finding = Finding(
                detector=DETECTOR,
                severity=INFO,
                scope=None,
                entity_type="campaign",
                entity_id=camp["campaign_id"],
                entity_name=camp["name"],
                customer_id=customer_id,
                summary=summary,
                details={
                    "schema_gap": (
                        "campaigns.target_cpa_micros and "
                        "maximize_conversions_target_cpa_micros are both NULL. "
                        "Puller must fetch target_cpa from bidding_strategy resource."
                    ),
                    "bidding_strategy_type": camp["bidding_strategy_type"],
                },
                recommended_action={
                    "action": "investigate",
                    "target": {"campaign_id": camp["campaign_id"]},
                    "params": {"note": "Populate target_cpa_micros in puller"},
                },
            )
            findings.append(write_finding(conn, finding))
            continue

        perf = conn.execute(
            """
            SELECT
                SUM(cost_micros)  AS total_cost,
                SUM(conversions)  AS total_convs
            FROM campaign_daily
            WHERE campaign_id = :cid
              AND date BETWEEN :window_start AND :window_end
            """,
            {"cid": camp["campaign_id"], "window_start": window_start, "window_end": window_end},
        ).fetchone()

        total_cost = int(perf["total_cost"] or 0)
        total_convs = float(perf["total_convs"] or 0)

        if total_convs < t["min_conversions"]:
            continue

        actual_cpa_micros = int(total_cost / total_convs)
        overshoot = (actual_cpa_micros - target_micros) / target_micros

        if overshoot <= t["max_cpa_overshoot_fraction"]:
            continue

        target_usd = target_micros / 1_000_000
        actual_usd = actual_cpa_micros / 1_000_000
        pct_over = round(overshoot * 100, 1)

        summary = (
            f"{camp['name']}: actual CPA ${actual_usd:.2f} is {pct_over}% above "
            f"target ${target_usd:.2f} over {t['window_days']} days "
            f"({total_convs:.0f} conversions)"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=HIGH,
            scope=None,
            entity_type="campaign",
            entity_id=camp["campaign_id"],
            entity_name=camp["name"],
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {window_end}",
                "target_cpa_micros": target_micros,
                "target_cpa_usd": target_usd,
                "actual_cpa_micros": actual_cpa_micros,
                "actual_cpa_usd": round(actual_usd, 2),
                "overshoot_fraction": round(overshoot, 4),
                "total_cost_micros": total_cost,
                "total_conversions": total_convs,
                "bidding_strategy_type": camp["bidding_strategy_type"],
            },
            recommended_action={
                "action": "investigate",
                "target": {"campaign_id": camp["campaign_id"], "campaign_name": camp["name"]},
                "params": {
                    "checklist": [
                        "bid_landscape_review",
                        "landing_page_quality",
                        "conversion_action_health",
                        "audience_exclusions",
                    ]
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
