"""quality_score — keyword quality score detector.

Flags keywords with QS < 5 or a QS drop >= 2 vs their 30-day trailing median.
Head terms (impressions > 100 over the trailing 30 days) get HIGH severity;
all others get MEDIUM.

DETECTOR: quality_score
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import HIGH, MEDIUM, Finding, write_finding

DETECTOR = "quality_score"

DEFAULT_THRESHOLDS: dict = {
    # QS below this is always flagged
    "min_qs": 5,
    # Drop vs 30-day trailing median that triggers a finding
    "drop_threshold": 2,
    # Impressions above this = "head term" (high severity)
    "head_term_impressions": 100,
    # Look-back window for median QS and impression count
    "lookback_days": 30,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect low or dropping keyword quality scores.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_start = (anchor - timedelta(days=t["lookback_days"] - 1)).isoformat()
    window_end = anchor.isoformat()

    rows = conn.execute(
        """
        SELECT
            kd.ad_group_id,
            kd.criterion_id,
            kd.campaign_id,
            k.text,
            k.match_type,
            SUM(kd.impressions) AS total_impressions,
            AVG(kd.historical_quality_score) AS avg_qs,
            MIN(kd.historical_quality_score) AS min_qs,
            MAX(kd.historical_quality_score) AS max_qs
        FROM keyword_daily kd
        JOIN keywords k
          ON k.ad_group_id = kd.ad_group_id
         AND k.criterion_id = kd.criterion_id
        WHERE kd.customer_id = :customer_id
          AND kd.date BETWEEN :window_start AND :window_end
          AND kd.historical_quality_score IS NOT NULL
        GROUP BY kd.ad_group_id, kd.criterion_id, kd.campaign_id, k.text, k.match_type
        """,
        {
            "customer_id": customer_id,
            "window_start": window_start,
            "window_end": window_end,
        },
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        avg_qs = row["avg_qs"]
        min_qs = row["min_qs"]
        max_qs = row["max_qs"]
        impressions = row["total_impressions"] or 0
        drop = (max_qs - min_qs) if max_qs and min_qs else 0

        low_qs = avg_qs is not None and avg_qs < t["min_qs"]
        big_drop = drop >= t["drop_threshold"]

        if not (low_qs or big_drop):
            continue

        is_head = impressions > t["head_term_impressions"]
        severity = HIGH if is_head else MEDIUM

        entity_id = f"{row['ad_group_id']}:{row['criterion_id']}"
        entity_name = f"{row['text']} [{row['match_type']}]"

        if low_qs and big_drop:
            reason = f"QS avg {avg_qs:.1f} (below {t['min_qs']}) and dropped {drop} pts over 30 days"
        elif low_qs:
            reason = f"QS avg {avg_qs:.1f} is below minimum {t['min_qs']}"
        else:
            reason = f"QS dropped {drop} pts (max {max_qs} to min {min_qs}) over 30 days"

        summary = f"{entity_name}: {reason} ({impressions:,} impressions)"

        finding = Finding(
            detector=DETECTOR,
            severity=severity,
            scope=None,
            entity_type="keyword",
            entity_id=entity_id,
            entity_name=entity_name,
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {window_end}",
                "avg_qs": round(avg_qs, 2) if avg_qs else None,
                "min_qs": min_qs,
                "max_qs": max_qs,
                "drop": drop,
                "total_impressions": impressions,
                "is_head_term": is_head,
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
                    "checklist": ["landing_page_relevance", "ad_copy_relevance", "expected_ctr"]
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
