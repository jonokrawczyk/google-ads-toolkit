"""sqr_negatives — search query report negative candidates detector.

Flags search terms with high impressions, zero conversions, and low CTR
that are not already exact negatives in the campaign.

DETECTOR: sqr_negatives
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import HIGH, Finding, write_finding

DETECTOR = "sqr_negatives"

DEFAULT_THRESHOLDS: dict = {
    # Minimum impressions over the window to consider a term worth flagging
    "min_impressions": 50,
    # CTR below this threshold (0.01 = 1%) with zero conversions = candidate
    "max_ctr": 0.01,
    # Look-back window in days
    "window_days": 14,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect search terms that should be added as negatives.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_start = (anchor - timedelta(days=t["window_days"] - 1)).isoformat()
    window_end = anchor.isoformat()

    rows = conn.execute(
        """
        SELECT
            std.campaign_id,
            std.ad_group_id,
            std.search_term,
            SUM(std.impressions)  AS total_impressions,
            SUM(std.conversions)  AS total_conversions,
            SUM(std.clicks)       AS total_clicks,
            SUM(std.cost_micros)  AS total_cost
        FROM search_term_daily std
        WHERE std.customer_id = :customer_id
          AND std.date BETWEEN :window_start AND :window_end
        GROUP BY std.campaign_id, std.ad_group_id, std.search_term
        HAVING total_impressions >= :min_impressions
           AND total_conversions = 0
           AND (CAST(total_clicks AS REAL) / total_impressions) < :max_ctr
        """,
        {
            "customer_id": customer_id,
            "window_start": window_start,
            "window_end": window_end,
            "min_impressions": t["min_impressions"],
            "max_ctr": t["max_ctr"],
        },
    ).fetchall()

    # Build set of existing exact negative keywords per campaign for dedup
    existing_negatives: dict[str, set[str]] = {}
    neg_rows = conn.execute(
        """
        SELECT campaign_id, LOWER(text) AS text
        FROM keywords
        WHERE customer_id = :customer_id
          AND match_type = 'NEGATIVE'
          AND status != 'REMOVED'
        """,
        {"customer_id": customer_id},
    ).fetchall()
    for nr in neg_rows:
        existing_negatives.setdefault(nr["campaign_id"], set()).add(nr["text"])

    # Group candidates by campaign for a single finding per campaign
    by_campaign: dict[str, list[dict]] = {}
    for row in rows:
        cid = row["campaign_id"]
        term = row["search_term"].lower()
        if term in existing_negatives.get(cid, set()):
            continue
        by_campaign.setdefault(cid, []).append(
            {
                "search_term": row["search_term"],
                "impressions": int(row["total_impressions"]),
                "clicks": int(row["total_clicks"]),
                "conversions": float(row["total_conversions"]),
                "cost_micros": int(row["total_cost"]),
                "ctr": (
                    round(row["total_clicks"] / row["total_impressions"], 4)
                    if row["total_impressions"]
                    else 0.0
                ),
            }
        )

    # Fetch campaign names for entity labels
    campaign_ids = list(by_campaign.keys())
    if not campaign_ids:
        return []

    name_map: dict[str, str] = {}
    if campaign_ids:
        placeholders = ",".join("?" * len(campaign_ids))
        name_rows = conn.execute(
            f"SELECT campaign_id, name FROM campaigns WHERE campaign_id IN ({placeholders})",
            campaign_ids,
        ).fetchall()
        name_map = {r["campaign_id"]: r["name"] for r in name_rows}

    findings: list[dict] = []
    for cid, candidates in by_campaign.items():
        cname = name_map.get(cid, cid)
        n = len(candidates)
        total_wasted = sum(c["cost_micros"] for c in candidates)
        wasted_usd = total_wasted / 1_000_000

        summary = (
            f"{cname}: {n} search term(s) with >= {t['min_impressions']} impressions, "
            f"0 conversions, CTR < {t['max_ctr'] * 100:.0f}% — ${wasted_usd:.2f} wasted spend"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=HIGH,
            scope=None,
            entity_type="campaign",
            entity_id=cid,
            entity_name=cname,
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {window_end}",
                "candidate_count": n,
                "wasted_spend_micros": total_wasted,
                "terms": candidates,
            },
            recommended_action={
                "action": "add_negatives",
                "target": {"campaign_id": cid, "campaign_name": cname},
                "params": {
                    "terms": [c["search_term"] for c in candidates],
                    "match_type": "EXACT",
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
