"""Tests for gaql/quality_score.py (thin alias of keywords.py for keyword_view)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.quality_score import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "quality_score.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "keyword_view"
    # Thin alias: no dimension table (doesn't upsert keywords dim)
    assert DIMENSION_TABLE is None
    assert FACT_TABLE == "keyword_daily"


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_query_targets_keyword_view():
    assert "FROM keyword_view" in QUERY


def test_format_query_fills_placeholders(fixture):
    args = fixture["query_template_args"]
    filled = format_query(**args)
    assert "{start_date}" not in filled
    assert "{end_date}" not in filled
    assert args["start_date"] in filled
    assert args["end_date"] in filled


def test_format_query_missing_arg():
    with pytest.raises(KeyError):
        format_query(start_date="2026-04-01")


def test_parse_row_returns_dict(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, dict)


def test_parse_row_core_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["date"] == "2026-04-01"
    assert result["ad_group_id"] == "2222000001"
    assert result["criterion_id"] == "3333000001"
    assert result["campaign_id"] == "1111000001"
    assert result["customer_id"] == "9999999"
    assert result["impressions"] == 300
    assert result["clicks"] == 25
    assert result["cost_micros"] == 15000000


def test_parse_row_quality_score_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["historical_quality_score"] == 8
    assert result["historical_creative_quality_score"] == 2
    assert result["historical_landing_page_quality_score"] == 3
    assert result["historical_search_predicted_ctr"] == 2


def test_parse_row_impression_share_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["search_impression_share"] == 0.55
    assert result["search_rank_lost_impression_share"] == 0.05


def test_parse_row_low_quality_keyword(fixture):
    row = make_fake_row(fixture["mock_rows"][1])
    result = parse_row(row)
    assert result["historical_quality_score"] == 4
    assert result["historical_creative_quality_score"] == 1
    assert result["historical_landing_page_quality_score"] == 1
    assert result["historical_search_predicted_ctr"] == 1


def test_parse_row_shapes_for_keyword_daily(fixture):
    """Result dict must match keyword_daily schema columns."""
    required_keys = {
        "date", "ad_group_id", "criterion_id", "campaign_id", "customer_id",
        "impressions", "clicks", "cost_micros", "conversions",
        "ctr", "average_cpc_micros",
        "historical_quality_score",
        "historical_creative_quality_score",
        "historical_landing_page_quality_score",
        "historical_search_predicted_ctr",
        "search_impression_share",
        "search_rank_lost_impression_share",
    }
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert required_keys.issubset(result.keys()), (
        f"Missing keyword_daily columns: {required_keys - result.keys()}"
    )


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert result["historical_quality_score"] is not None
