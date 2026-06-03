"""Tests for gaql/audiences.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.audiences import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    USER_LIST_QUERY,
    format_query,
    parse_row,
    parse_user_list_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "audiences.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "ad_group_audience_view"
    assert DIMENSION_TABLE == "user_lists"
    assert FACT_TABLE == "audience_daily"


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_user_list_query_smoke_check():
    assert_gaql_valid(USER_LIST_QUERY)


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


def test_parse_row_fact_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    _, fact = parse_row(row)
    assert fact["date"] == "2026-04-01"
    assert fact["criterion_id"] == "3333000010"
    assert fact["ad_group_id"] == "2222000001"
    assert fact["campaign_id"] == "1111000001"
    assert fact["customer_id"] == "9999999"
    assert fact["user_list_id"] == "9000000001"
    assert fact["bid_modifier"] == 1.3
    assert fact["impressions"] == 250
    assert fact["clicks"] == 18
    assert fact["cost_micros"] == 10800000
    assert fact["conversions"] == 2.0


def test_parse_user_list_row(fixture):
    row = make_fake_row(fixture["user_list_mock_rows"][0])
    result = parse_user_list_row(row)
    assert isinstance(result, dict)
    assert result["user_list_id"] == "9000000001"
    assert result["customer_id"] == "9999999"
    assert result["name"] == "Acme - Customer Match - Demo Leads"
    assert result["type"] == "CRM_BASED"
    assert result["membership_status"] == "OPEN"
    assert result["size_for_search"] == 1200
    assert result["match_rate_percentage"] == 62.5
    assert result["upload_key_type"] == "CONTACT_INFO"


def test_parse_user_list_row_remarketing(fixture):
    row = make_fake_row(fixture["user_list_mock_rows"][1])
    result = parse_user_list_row(row)
    assert result["type"] == "REMARKETING"
    assert result["match_rate_percentage"] is None
    assert result["upload_key_type"] is None


def test_all_criterion_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, tuple)
