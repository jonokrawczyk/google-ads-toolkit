"""negative_cannibalization — keyword blocked by shared negative list detector.

Flags ENABLED keywords that appear in a shared negative keyword set attached
to the same campaign, meaning the keyword is actively blocked from serving.

Joins: keywords x campaign_shared_sets x shared_criteria (type=KEYWORD,
match_type EXACT or PHRASE).

DETECTOR: negative_cannibalization
"""

from __future__ import annotations

import sqlite3

from google_ads_toolkit.diagnose.base import HIGH, Finding, write_finding

DETECTOR = "negative_cannibalization"

DEFAULT_THRESHOLDS: dict = {
    # Match types in shared_criteria to check against
    "negative_match_types": ["EXACT", "PHRASE"],
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect keywords blocked by a shared negative keyword list.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    placeholders = ",".join("?" * len(t["negative_match_types"]))
    rows = conn.execute(
        f"""
        SELECT
            k.ad_group_id,
            k.criterion_id,
            k.campaign_id,
            k.text          AS keyword_text,
            k.match_type    AS keyword_match_type,
            sc.text         AS negative_text,
            sc.match_type   AS negative_match_type,
            sc.shared_set_id,
            ss.name         AS shared_set_name,
            c.name          AS campaign_name
        FROM keywords k
        JOIN campaign_shared_sets css ON css.campaign_id = k.campaign_id
        JOIN shared_sets ss           ON ss.shared_set_id = css.shared_set_id
                                     AND ss.type = 'NEGATIVE_KEYWORDS'
        JOIN shared_criteria sc       ON sc.shared_set_id = css.shared_set_id
                                     AND sc.type = 'KEYWORD'
                                     AND sc.match_type IN ({placeholders})
                                     AND LOWER(sc.text) = LOWER(k.text)
        JOIN campaigns c              ON c.campaign_id = k.campaign_id
        WHERE k.customer_id = ?
          AND k.status = 'ENABLED'
          AND (css.status IS NULL OR css.status != 'REMOVED')
        """,
        [*t["negative_match_types"], customer_id],
    ).fetchall()

    findings: list[dict] = []
    for row in rows:
        entity_id = f"{row['ad_group_id']}:{row['criterion_id']}"
        entity_name = f"{row['keyword_text']} [{row['keyword_match_type']}]"

        summary = (
            f"{entity_name} in campaign {row['campaign_name']} is blocked by "
            f"shared negative list '{row['shared_set_name']}' "
            f"(negative match: {row['negative_match_type']})"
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
                "keyword_text": row["keyword_text"],
                "keyword_match_type": row["keyword_match_type"],
                "negative_text": row["negative_text"],
                "negative_match_type": row["negative_match_type"],
                "shared_set_id": row["shared_set_id"],
                "shared_set_name": row["shared_set_name"],
                "campaign_id": row["campaign_id"],
                "campaign_name": row["campaign_name"],
                "ad_group_id": row["ad_group_id"],
                "criterion_id": row["criterion_id"],
            },
            recommended_action={
                "action": "investigate",
                "target": {
                    "ad_group_id": row["ad_group_id"],
                    "criterion_id": row["criterion_id"],
                    "keyword_text": row["keyword_text"],
                    "shared_set_id": row["shared_set_id"],
                },
                "params": {
                    "options": [
                        "Remove the keyword from the positive list",
                        "Remove the term from the shared negative list",
                        "Create a campaign-level negative exclusion instead",
                    ]
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
