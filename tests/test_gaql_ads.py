"""Tests for gaql/ads.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.ads import (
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

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "ads.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "ad_group_ad"
    assert DIMENSION_TABLE == "ads"
    assert FACT_TABLE == "ad_daily"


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
    assert len(result) == 2


def test_parse_row_dim_basic_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    assert dim["ad_id"] == "4444000001"
    assert dim["ad_group_id"] == "2222000001"
    assert dim["campaign_id"] == "1111000001"
    assert dim["customer_id"] == "9999999"
    assert dim["type"] == "RESPONSIVE_SEARCH_AD"
    assert dim["status"] == "ENABLED"
    assert dim["ad_strength"] == "GOOD"
    assert dim["approval_status"] == "APPROVED"


def test_parse_row_rsa_path_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    assert dim["rsa_path1"] == "widgets"
    assert dim["rsa_path2"] == "software"


def test_parse_row_rsa_headlines_serialized(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    assert dim["rsa_headlines"] is not None
    headlines = json.loads(dim["rsa_headlines"])
    assert isinstance(headlines, list)
    assert len(headlines) >= 1
    assert headlines[0]["text"] == "Insurance Example Sitelink"


def test_parse_row_policy_topics_empty(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    # No policy topics → None
    assert dim["policy_topics"] is None


def test_parse_row_policy_topics_present(fixture):
    row = make_fake_row(fixture["mock_rows"][1])
    dim, _ = parse_row(row)
    assert dim["approval_status"] == "APPROVED_LIMITED"
    assert dim["policy_topics"] is not None
    topics = json.loads(dim["policy_topics"])
    assert isinstance(topics, list)
    assert topics[0]["topic"] == "HEALTHCARE"


def test_parse_row_fact_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    _, fact = parse_row(row)
    assert fact["date"] == "2026-04-01"
    assert fact["ad_id"] == "4444000001"
    assert fact["impressions"] == 500
    assert fact["clicks"] == 30
    assert fact["cost_micros"] == 18000000
    assert fact["ctr"] == 0.06


def test_non_rsa_ad_no_rsa_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    dim, _ = parse_row(row)
    assert dim["type"] == "EXPANDED_TEXT_AD"
    assert dim["rsa_path1"] is None
    assert dim["rsa_path2"] is None


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, tuple)


def test_dim_query_smoke_check():
    assert_gaql_valid(DIM_QUERY)


def test_dim_query_has_no_segments_or_metrics():
    assert "segments.date" not in DIM_QUERY
    assert "metrics." not in DIM_QUERY
    assert "ad_group_ad.status != 'REMOVED'" in DIM_QUERY


def test_format_dim_query_is_parameterless():
    assert format_dim_query() == DIM_QUERY


def test_parse_dim_row_returns_dim_dict_only(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim = parse_dim_row(row)
    assert isinstance(dim, dict)
    assert "ad_id" in dim
