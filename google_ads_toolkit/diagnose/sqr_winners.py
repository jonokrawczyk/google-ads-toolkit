"""sqr_winners — search query report keyword expansion detector.

Flags search terms that drove conversions in the trailing 14 days but are
not yet added as keywords in any ad group of that campaign.

DETECTOR: sqr_winners
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import HIGH, Finding, write_finding

DETECTOR = "sqr_winners"

DEFAULT_THRESHOLDS: dict = {
    # Minimum conversions over the window to qualify as a "winner"
    "min_conversions": 1,
    # Look-back window in days
    "window_days": 14,
    # Default match type to suggest when promoting a term
    "suggested_match_type": "PHRASE",
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect converting search terms not yet promoted to keywords.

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
            std.search_term,
            SUM(std.conversions)  AS total_conversions,
            SUM(std.impressions)  AS total_impressions,
            SUM(std.clicks)       AS total_clicks,
            SUM(std.cost_micros)  AS total_cost
        FROM search_term_daily std
        WHERE std.customer_id = :customer_id
          AND std.date BETWEEN :window_start AND :window_end
        GROUP BY std.campaign_id, std.search_term
        HAVING total_conversions >= :min_conversions
        """,
        {
            "customer_id": customer_id,
            "window_start": window_start,
            "window_end": window_end,
            "min_conversions": t["min_conversions"],
        },
    ).fetchall()

    # Build set of existing positive (non-negative) keywords per campaign
    existing_kws: dict[str, set[str]] = {}
    kw_rows = conn.execute(
        """
        SELECT campaign_id, LOWER(text) AS text
        FROM keywords
        WHERE customer_id = :customer_id
          AND (match_type != 'NEGATIVE' OR match_type IS NULL)
          AND status != 'REMOVED'
        """,
        {"customer_id": customer_id},
    ).fetchall()
    for kr in kw_rows:
        existing_kws.setdefault(kr["campaign_id"], set()).add(kr["text"])

    # Group winning terms by campaign
    by_campaign: dict[str, list[dict]] = {}
    for row in rows:
        cid = row["campaign_id"]
        term = row["search_term"].lower()
        if term in existing_kws.get(cid, set()):
            continue
        by_campaign.setdefault(cid, []).append(
            {
                "search_term": row["search_term"],
                "conversions": float(row["total_conversions"]),
                "impressions": int(row["total_impressions"]),
                "clicks": int(row["total_clicks"]),
                "cost_micros": int(row["total_cost"]),
            }
        )

    if not by_campaign:
        return []

    campaign_ids = list(by_campaign.keys())
    placeholders = ",".join("?" * len(campaign_ids))
    name_rows = conn.execute(
        f"SELECT campaign_id, name FROM campaigns WHERE campaign_id IN ({placeholders})",
        campaign_ids,
    ).fetchall()
    name_map = {r["campaign_id"]: r["name"] for r in name_rows}

    findings: list[dict] = []
    for cid, winners in by_campaign.items():
        cname = name_map.get(cid, cid)
        n = len(winners)
        total_convs = sum(w["conversions"] for w in winners)

        summary = (
            f"{cname}: {n} search term(s) with {total_convs:.0f} total conversions "
            f"not yet added as keywords"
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
                "winner_count": n,
                "total_conversions": total_convs,
                "terms": winners,
            },
            recommended_action={
                "action": "add_keywords",
                "target": {"campaign_id": cid, "campaign_name": cname},
                "params": {
                    "terms": [w["search_term"] for w in winners],
                    "match_type": t["suggested_match_type"],
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
