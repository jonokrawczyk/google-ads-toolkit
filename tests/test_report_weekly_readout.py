"""Tests for google_ads_toolkit.report.weekly_readout.

Fixtures: in-memory SQLite DB with a minimal but realistic seed.
No Google Ads API calls. No network.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.db.snapshot import (
    insert_finding,
    upsert_campaign,
    upsert_campaign_daily,
)
from google_ads_toolkit.report.weekly_readout import generate_weekly_readout

CUSTOMER_ID = "1234567890"
AS_OF = "2026-04-10"

# Campaign IDs
C_CAMPAIGN_A = "campaign-a-001"
C_BRAND = "campaign-brand-002"
C_CAMPAIGN_B = "campaign-b-003"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _campaign_row(campaign_id: str, name: str, status: str = "ENABLED") -> dict:
    return {
        "campaign_id": campaign_id,
        "customer_id": CUSTOMER_ID,
        "name": name,
        "status": status,
        "serving_status": "SERVING",
        "advertising_channel_type": "SEARCH",
        "advertising_channel_sub_type": None,
        "bidding_strategy_type": "MANUAL_CPC",
        "bidding_strategy_id": None,
        "target_cpa_micros": None,
        "target_roas": None,
        "maximize_conversions_target_cpa_micros": None,
        "manual_cpc_enhanced": 0,
        "budget_id": f"budget-{campaign_id}",
        "start_date": "2026-04-01",
        "end_date": None,
        "optimization_score": 0.75,
        "network_settings_target_google_search": 1,
        "network_settings_target_search_network": 1,
        "network_settings_target_content_network": 0,
        "network_settings_target_partner_search_network": 0,
        "labels": "[]",
    }


def _daily_row(
    campaign_id: str,
    day: date,
    cost_micros: int,
    conversions: float,
    avg_cpc_micros: int,
    impressions: int = 500,
    imp_share: float = 0.45,
) -> dict:
    return {
        "date": day.isoformat(),
        "campaign_id": campaign_id,
        "customer_id": CUSTOMER_ID,
        "impressions": impressions,
        "clicks": max(1, cost_micros // avg_cpc_micros),
        "cost_micros": cost_micros,
        "conversions": conversions,
        "conversions_value_micros": 0,
        "all_conversions": conversions,
        "view_through_conversions": 0.0,
        "ctr": 0.04,
        "average_cpc_micros": avg_cpc_micros,
        "average_cpm_micros": None,
        "search_impression_share": imp_share,
        "search_budget_lost_impression_share": 0.10,
        "search_rank_lost_impression_share": 0.05,
        "search_top_impression_share": 0.30,
        "search_absolute_top_impression_share": 0.10,
        "interactions": max(1, cost_micros // avg_cpc_micros),
        "interaction_rate": 0.04,
        "cost_per_conversion_micros": (
            int(cost_micros / conversions) if conversions > 0 else 0
        ),
    }


def _seed_db(conn) -> None:  # type: ignore[type-arg]
    """Insert minimal realistic seed rows."""
    # Campaigns
    upsert_campaign(conn, _campaign_row(C_CAMPAIGN_A, "GOOG | Campaign A"))
    upsert_campaign(conn, _campaign_row(C_BRAND, "GOOG | Brand"))
    upsert_campaign(conn, _campaign_row(C_CAMPAIGN_B, "GOOG | Campaign B", "PAUSED"))

    # 14 days of campaign_daily rows ending 2026-04-10
    as_of = date.fromisoformat(AS_OF)
    for i in range(14):
        day = as_of - timedelta(days=13 - i)
        # Campaign A: CPC below $15, 1 conversion in last 7 days
        is_recent = i >= 7
        upsert_campaign_daily(
            conn,
            _daily_row(
                C_CAMPAIGN_A,
                day,
                cost_micros=12_000_000,  # $12/day
                conversions=1.0 if (is_recent and i == 10) else 0.0,
                avg_cpc_micros=12_000_000,  # $12 CPC
            ),
        )
        # Brand: cheaper, no conversions
        upsert_campaign_daily(
            conn,
            _daily_row(
                C_BRAND,
                day,
                cost_micros=3_000_000,
                conversions=0.0,
                avg_cpc_micros=2_000_000,
            ),
        )
        # Campaign B: paused, minimal spend in week 1 only for WoW delta signal
        if not is_recent:
            upsert_campaign_daily(
                conn,
                _daily_row(
                    C_CAMPAIGN_B,
                    day,
                    cost_micros=5_000_000,
                    conversions=0.0,
                    avg_cpc_micros=8_000_000,
                ),
            )

    # 2 user lists
    conn.execute(
        """
        INSERT OR IGNORE INTO user_lists (
            user_list_id, customer_id, name, type,
            membership_status, size_for_search,
            match_rate_percentage,
            first_seen_at, last_seen_at
        ) VALUES
        ('ul-tier1', :cid, 'HubSpot_Tier1_W2',  'CRM_BASED', 'OPEN', 1200, 52.0,
         '2026-04-01T00:00:00Z', '2026-04-10T00:00:00Z'),
        ('ul-tier2', :cid, 'Vector_Visitors_W3', 'CRM_BASED', 'OPEN',  600, 28.0,
         '2026-04-01T00:00:00Z', '2026-04-10T00:00:00Z')
        """,
        {"cid": CUSTOMER_ID},
    )

    # 2 conversion actions (1 healthy, 1 stale)
    conn.execute(
        """
        INSERT OR IGNORE INTO conversion_actions (
            conversion_action_id, customer_id, name, category, status, type,
            primary_for_goal, include_in_conversions_metric,
            last_conversion_date, first_seen_at, last_seen_at
        ) VALUES
        ('ca-pov',  :cid, 'POV Request', 'LEAD', 'ENABLED', 'WEBPAGE',
         1, 1, '2026-04-09', '2026-04-01T00:00:00Z', '2026-04-10T00:00:00Z'),
        ('ca-form', :cid, 'General Form Fill', 'DEFAULT', 'ENABLED', 'WEBPAGE',
         0, 1, '2026-03-02', '2026-04-01T00:00:00Z', '2026-04-10T00:00:00Z')
        """,
        {"cid": CUSTOMER_ID},
    )

    # 2 findings
    insert_finding(
        conn,
        detector="spend_collapse",
        severity="critical",
        scope="Generic",
        entity_type="campaign",
        entity_id=C_CAMPAIGN_B,
        entity_name="GOOG | Campaign B",
        customer_id=CUSTOMER_ID,
        summary="Week-over-week spend dropped 100%: Campaign B paused without review.",
        details='{"prev_week_spend_micros": 35000000, "this_week_spend_micros": 0}',
        recommended_action='{"writer": "diagnose_only", "description": "Verify pause intent, document reason."}',
    )
    insert_finding(
        conn,
        detector="quality_score_rot",
        severity="high",
        scope="Brand",
        entity_type="campaign",
        entity_id=C_CAMPAIGN_A,
        entity_name="GOOG | Campaign A",
        customer_id=CUSTOMER_ID,
        summary="3 keywords dropped to Quality Score 4 or below in the last 7 days.",
        details='{"keywords": ["widget review software", "widget automation"]}',
        recommended_action='{"writer": "diagnose_only", "description": "Review ad relevance and landing page alignment."}',
    )

    conn.commit()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def seeded_conn(tmp_path: Path):  # type: ignore[type-arg]
    db_path = tmp_path / "ads.db"
    apply_schema(db_path)
    conn = get_connection(db_path)
    _seed_db(conn)
    yield conn
    conn.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_weekly_readout_2_weeks(seeded_conn) -> None:  # type: ignore[type-arg]
    html = generate_weekly_readout(
        seeded_conn,
        customer_id=CUSTOMER_ID,
        weeks=2,
        as_of=AS_OF,
    )

    # Must be valid HTML
    assert "<html" in html
    assert "</html>" in html

    # Customer ID appears in output
    assert CUSTOMER_ID in html

    # All three campaign names appear
    assert "GOOG | Campaign A" in html
    assert "GOOG | Brand" in html
    assert "GOOG | Campaign B" in html

    # Both finding summaries appear
    assert "spend dropped 100%" in html
    assert "Quality Score 4" in html

    # Scoreboard renders a "$" (spend was rendered)
    assert "$" in html

    # Voice-guide compliance: no em dashes
    assert "\u2014" not in html  # — (em dash)

    # AI-speak blocklist
    for banned in ("delve", "seamless", "leverage", "unlock", "robust"):
        assert banned not in html.lower(), f"banned word found in output: {banned}"


def test_weekly_readout_4_weeks(seeded_conn) -> None:  # type: ignore[type-arg]
    html = generate_weekly_readout(
        seeded_conn,
        customer_id=CUSTOMER_ID,
        weeks=4,
        as_of=AS_OF,
    )
    assert "<html" in html
    assert "</html>" in html
    assert CUSTOMER_ID in html
    assert "$" in html
    assert "\u2014" not in html
