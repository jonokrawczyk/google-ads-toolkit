"""Tests for gaql/keywords.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.keywords import (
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

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "keywords.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "keyword_view"
    assert DIMENSION_TABLE == "keywords"
    assert FACT_TABLE == "keyword_daily"


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_format_query_fills_placeholders(fixture):
    args = fixture["query_template_args"]
    filled = format_query(**args)
    assert "{start_date}" not in filled
    assert "{end_date}" not in filled


def test_parse_row_returns_tuple(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, tuple)


def test_parse_row_dim_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    assert dim["ad_group_id"] == "2222000001"
    assert dim["criterion_id"] == "3333000001"
    assert dim["campaign_id"] == "1111000001"
    assert dim["customer_id"] == "9999999"
    assert dim["text"] == "widget automation software"
    assert dim["match_type"] == "EXACT"
    assert dim["status"] == "ENABLED"
    assert dim["cpc_bid_micros"] == 2500000
    assert dim["final_urls"] == '["https://example.com/widgets"]'


def test_parse_row_fact_quality_score(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    _, fact = parse_row(row)
    assert fact["historical_quality_score"] == 8
    assert fact["historical_creative_quality_score"] == 2
    assert fact["historical_landing_page_quality_score"] == 3
    assert fact["historical_search_predicted_ctr"] == 2


def test_parse_row_fact_impression_share(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    _, fact = parse_row(row)
    assert fact["search_impression_share"] == 0.55
    assert fact["search_rank_lost_impression_share"] == 0.05


def test_null_qs_for_paused_keyword(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    _, fact = parse_row(row)
    assert fact["historical_quality_score"] is None
    assert fact["search_impression_share"] is None


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, tuple)


def test_dim_query_smoke_check():
    assert_gaql_valid(DIM_QUERY)


def test_dim_query_has_no_segments_or_metrics():
    assert "segments.date" not in DIM_QUERY
    assert "metrics." not in DIM_QUERY
    assert "ad_group_criterion.status != 'REMOVED'" in DIM_QUERY
    assert "ad_group_criterion.type = 'KEYWORD'" in DIM_QUERY
    # Uses ad_group_criterion (not keyword_view) for pure dim queries
    assert "FROM ad_group_criterion" in DIM_QUERY


def test_format_dim_query_is_parameterless():
    assert format_dim_query() == DIM_QUERY


def test_parse_dim_row_returns_dim_dict_only(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim = parse_dim_row(row)
    assert isinstance(dim, dict)
    assert "criterion_id" in dim
