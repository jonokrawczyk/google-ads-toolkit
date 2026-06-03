"""Tests for gaql/ad_groups.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.ad_groups import (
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

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "ad_groups.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "ad_group"
    assert DIMENSION_TABLE == "ad_groups"
    assert FACT_TABLE == "ad_group_daily"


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
    dim, fact = result
    assert isinstance(dim, dict)
    assert isinstance(fact, dict)


def test_parse_row_dim_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    assert dim["ad_group_id"] == "2222000001"
    assert dim["campaign_id"] == "1111000001"
    assert dim["customer_id"] == "9999999"
    assert dim["name"] == "Brand | Exact | Generic"
    assert dim["status"] == "ENABLED"
    assert dim["cpc_bid_micros"] == 2000000


def test_parse_row_fact_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    _, fact = parse_row(row)
    assert fact["date"] == "2026-04-01"
    assert fact["ad_group_id"] == "2222000001"
    assert fact["impressions"] == 500
    assert fact["clicks"] == 30
    assert fact["cost_micros"] == 18000000
    assert fact["conversions"] == 2.0
    assert fact["average_cpc_micros"] == 600000


def test_paused_ad_group_zero_metrics(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    dim, fact = parse_row(row)
    assert dim["status"] == "PAUSED"
    assert fact["impressions"] == 0
    assert fact["cost_micros"] == 0


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, tuple)


def test_dim_query_smoke_check():
    assert_gaql_valid(DIM_QUERY)


def test_dim_query_has_no_segments_or_metrics():
    assert "segments.date" not in DIM_QUERY
    assert "metrics." not in DIM_QUERY
    assert "ad_group.status != 'REMOVED'" in DIM_QUERY


def test_format_dim_query_is_parameterless():
    assert format_dim_query() == DIM_QUERY


def test_parse_dim_row_returns_dim_dict_only(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim = parse_dim_row(row)
    assert isinstance(dim, dict)
    assert "ad_group_id" in dim
