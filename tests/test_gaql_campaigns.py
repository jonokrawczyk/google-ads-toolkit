"""Tests for gaql/campaigns.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.campaigns import (
    DIM_QUERY,
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_dim_query,
    format_query,
    parse_dim_row,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "campaigns.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "campaign"
    assert DIMENSION_TABLE == "campaigns"
    assert FACT_TABLE == "campaign_daily"


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_format_query_fills_placeholders(fixture):
    args = fixture["query_template_args"]
    filled = format_query(**args)
    assert "{start_date}" not in filled
    assert "{end_date}" not in filled
    assert filled.strip()
    # Verify dates appear in the query
    assert args["start_date"] in filled
    assert args["end_date"] in filled


def test_format_query_missing_arg():
    with pytest.raises(KeyError):
        format_query(start_date="2026-04-01")  # missing end_date


def test_parse_row_returns_tuple(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, tuple)
    assert len(result) == 2
    dim, fact = result
    assert isinstance(dim, dict)
    assert isinstance(fact, dict)


def test_parse_row_dim_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    assert dim["campaign_id"] == "1111000001"
    assert dim["customer_id"] == "9999999"
    assert dim["name"] == "GOOG | Campaign A"
    assert dim["status"] == "ENABLED"
    assert dim["advertising_channel_type"] == "SEARCH"
    assert dim["bidding_strategy_type"] == "TARGET_CPA"
    assert dim["budget_id"] == "8888000001"
    assert dim["target_cpa_micros"] == 50000000
    assert dim["start_date"] == "2026-01-01"
    assert "first_seen_at" in dim
    assert "last_seen_at" in dim


def test_parse_row_fact_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    _, fact = parse_row(row)
    assert fact["date"] == "2026-04-01"
    assert fact["campaign_id"] == "1111000001"
    assert fact["impressions"] == 1500
    assert fact["clicks"] == 75
    assert fact["cost_micros"] == 45000000
    assert fact["conversions"] == 3.0
    assert fact["ctr"] == 0.05
    assert fact["average_cpc_micros"] == 600000
    assert fact["search_impression_share"] == 0.42
    assert fact["search_budget_lost_impression_share"] == 0.12
    assert fact["search_rank_lost_impression_share"] == 0.08


def test_manual_cpc_enhanced_flag(fixture):
    # Row 1 has manual_cpc.enhanced_cpc_enabled = True
    row = make_fake_row(fixture["mock_rows"][1])
    dim, _ = parse_row(row)
    assert dim["manual_cpc_enhanced"] == 1


def test_paused_campaign_zero_metrics(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    dim, fact = parse_row(row)
    assert dim["status"] == "PAUSED"
    assert fact["impressions"] == 0
    assert fact["cost_micros"] == 0
    # Impression share is None when withheld
    assert fact["search_impression_share"] is None


def test_non_ascii_campaign_name(fixture):
    """Campaign name with non-ASCII characters should be preserved."""
    row = make_fake_row(fixture["mock_rows"][2])
    dim, _ = parse_row(row)
    assert "Compétiteurs" in dim["name"]


def test_maximize_conversions_target_cpa(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    dim, _ = parse_row(row)
    assert dim["maximize_conversions_target_cpa_micros"] == 60000000


def test_all_three_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        row = make_fake_row(mock_row)
        result = parse_row(row)
        assert isinstance(result, tuple)


def test_dim_query_smoke_check():
    assert_gaql_valid(DIM_QUERY)


def test_dim_query_has_no_segments_or_metrics():
    # Dim-refresh query must not reference segments.date or metrics.*
    assert "segments.date" not in DIM_QUERY
    assert "metrics." not in DIM_QUERY
    # Must also filter out REMOVED campaigns
    assert "campaign.status != 'REMOVED'" in DIM_QUERY


def test_format_dim_query_is_parameterless():
    # Should not raise — no {placeholders}
    q = format_dim_query()
    assert q == DIM_QUERY


def test_parse_dim_row_returns_dim_dict_only(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim = parse_dim_row(row)
    assert isinstance(dim, dict)
    assert dim["campaign_id"] == "1111000001"
    assert dim["name"] == "GOOG | Campaign A"
    # campaign.start_date is a DATE string in 'YYYY-MM-DD' form
    assert dim["start_date"] == "2026-01-01"


def test_parse_dim_row_reads_date_fields(fixture):
    # Row 2 (index 2) has end_date = '2026-12-31'
    row = make_fake_row(fixture["mock_rows"][2])
    dim = parse_dim_row(row)
    assert dim["start_date"] == "2026-03-01"
    assert dim["end_date"] == "2026-12-31"
