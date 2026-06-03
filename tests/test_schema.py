"""Schema round-trip sanity test.

Verifies:
- schema.sql applies cleanly to a fresh DB
- every expected table is present
- schema_versions seed row exists
- running migrate twice is a no-op
- upsert helpers work against the live schema
"""

from __future__ import annotations

from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import (
    apply_schema,
    current_schema_version,
    get_connection,
)
from google_ads_toolkit.db.snapshot import (
    finish_pull_run,
    insert_finding,
    log_mutation_plan,
    start_pull_run,
    upsert_campaign,
    upsert_campaign_daily,
)

EXPECTED_TABLES = {
    "accounts",
    "campaigns",
    "campaign_budgets",
    "ad_groups",
    "keywords",
    "ads",
    "extensions",
    "conversion_actions",
    "user_lists",
    "shared_sets",
    "shared_criteria",
    "campaign_shared_sets",
    "campaign_daily",
    "ad_group_daily",
    "keyword_daily",
    "ad_daily",
    "search_term_daily",
    "extension_daily",
    "audience_daily",
    "campaign_segmented_daily",
    "change_events",
    "disapproval_events",
    "pacing_events",
    "findings",
    "pull_runs",
    "mutation_plans",
    "schema_versions",
}


@pytest.fixture()
def fresh_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "ads.db"
    apply_schema(db_path)
    return db_path


def test_schema_applies_cleanly(fresh_db: Path) -> None:
    assert fresh_db.exists()
    assert current_schema_version(fresh_db) >= 1


def test_all_expected_tables_exist(fresh_db: Path) -> None:
    conn = get_connection(fresh_db)
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    tables = {r["name"] for r in rows}
    missing = EXPECTED_TABLES - tables
    assert not missing, f"missing tables: {missing}"


def test_apply_schema_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "ads.db"
    apply_schema(db_path)
    v1 = current_schema_version(db_path)
    apply_schema(db_path)
    v2 = current_schema_version(db_path)
    assert v1 == v2


def test_campaign_upsert_round_trip(fresh_db: Path) -> None:
    conn = get_connection(fresh_db)
    row = {
        "campaign_id": "111",
        "customer_id": "222",
        "name": "GOOG | Campaign A",
        "status": "ENABLED",
        "serving_status": "SERVING",
        "advertising_channel_type": "SEARCH",
        "advertising_channel_sub_type": None,
        "bidding_strategy_type": "MANUAL_CPC",
        "bidding_strategy_id": None,
        "target_cpa_micros": None,
        "target_roas": None,
        "maximize_conversions_target_cpa_micros": None,
        "manual_cpc_enhanced": 0,
        "budget_id": "333",
        "start_date": "2026-04-21",
        "end_date": None,
        "optimization_score": 0.72,
        "network_settings_target_google_search": 1,
        "network_settings_target_search_network": 1,
        "network_settings_target_content_network": 0,
        "network_settings_target_partner_search_network": 0,
        "labels": "[]",
    }
    upsert_campaign(conn, row)
    conn.commit()

    fetched = conn.execute(
        "SELECT * FROM campaigns WHERE campaign_id = ?", ("111",)
    ).fetchone()
    assert fetched is not None
    assert fetched["name"] == "GOOG | Campaign A"
    assert fetched["status"] == "ENABLED"

    # Upsert again with new name → row updated, not duplicated
    row["name"] = "GOOG | Campaign A (renamed)"
    upsert_campaign(conn, row)
    conn.commit()
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM campaigns WHERE campaign_id = ?", ("111",)
    ).fetchone()
    assert count["n"] == 1
    renamed = conn.execute(
        "SELECT name FROM campaigns WHERE campaign_id = ?", ("111",)
    ).fetchone()
    assert renamed["name"] == "GOOG | Campaign A (renamed)"


def test_campaign_daily_upsert_idempotent(fresh_db: Path) -> None:
    conn = get_connection(fresh_db)
    base = {
        "date": "2026-04-14",
        "campaign_id": "111",
        "customer_id": "222",
        "impressions": 1000,
        "clicks": 50,
        "cost_micros": 30_000_000,
        "conversions": 2.0,
        "conversions_value_micros": 0,
        "all_conversions": 2.0,
        "view_through_conversions": 0.0,
        "ctr": 0.05,
        "average_cpc_micros": 600_000,
        "average_cpm_micros": None,
        "search_impression_share": 0.42,
        "search_budget_lost_impression_share": 0.11,
        "search_rank_lost_impression_share": 0.05,
        "search_top_impression_share": 0.30,
        "search_absolute_top_impression_share": 0.10,
        "interactions": 50,
        "interaction_rate": 0.05,
        "cost_per_conversion_micros": 15_000_000,
    }
    upsert_campaign_daily(conn, base)
    upsert_campaign_daily(conn, {**base, "impressions": 1500})  # corrected pull
    conn.commit()
    rows = conn.execute("SELECT impressions FROM campaign_daily").fetchall()
    assert len(rows) == 1
    assert rows[0]["impressions"] == 1500


def test_pull_run_lifecycle(fresh_db: Path) -> None:
    conn = get_connection(fresh_db)
    run_id = start_pull_run(
        conn,
        puller="test_harness",
        customer_id="222",
        api_version="v21",
        date_range_start="2026-04-14",
        date_range_end="2026-04-14",
    )
    assert run_id > 0
    finish_pull_run(
        conn,
        run_id,
        status="success",
        rows_written=42,
        tables_touched=["campaigns", "campaign_daily"],
        duration_ms=1234,
    )
    conn.commit()
    row = conn.execute("SELECT * FROM pull_runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "success"
    assert row["rows_written"] == 42


def test_mutation_plan_dry_run_logged(fresh_db: Path) -> None:
    conn = get_connection(fresh_db)
    plan_id = log_mutation_plan(
        conn,
        writer="negatives",
        customer_id="222",
        plan_yaml="writer: negatives\nnegatives:\n  - free\n",
        plan_hash="abc123",
        source_finding_id=None,
        source_spec_path="specs/negatives-shared.yaml",
        validate_only_status="passed",
        validate_only_errors=None,
        apply_status="dry_run",
        api_version="v21",
        operator="test",
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM mutation_plans WHERE id = ?", (plan_id,)
    ).fetchone()
    assert row["apply_status"] == "dry_run"
    assert row["applied"] == 0
    assert row["writer"] == "negatives"


def test_finding_insert(fresh_db: Path) -> None:
    conn = get_connection(fresh_db)
    finding_id = insert_finding(
        conn,
        detector="spend_collapse",
        severity="critical",
        scope="Generic",
        entity_type="campaign",
        entity_id="111",
        entity_name="GOOG | Campaign B",
        customer_id="222",
        summary="Week-over-week spend dropped 98% ($200 → $5)",
        details='{"prev_week_spend_micros": 200000000, "this_week_spend_micros": 5000000}',
        recommended_action='{"writer": "diagnose_only", "args": {}}',
    )
    conn.commit()
    row = conn.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    assert row["status"] == "new"
    assert row["severity"] == "critical"
    assert row["detector"] == "spend_collapse"
