"""Tests for gaql/search_terms.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.search_terms import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "search_terms.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "search_term_view"
    assert DIMENSION_TABLE is None
    assert FACT_TABLE == "search_term_daily"


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_format_query_fills_placeholders(fixture):
    args = fixture["query_template_args"]
    filled = format_query(**args)
    assert "{start_date}" not in filled
    assert "{end_date}" not in filled


def test_parse_row_returns_dict(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, dict)


def test_parse_row_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["date"] == "2026-04-01"
    assert result["ad_group_id"] == "2222000001"
    assert result["search_term"] == "widget automation software"
    assert result["campaign_id"] == "1111000001"
    assert result["customer_id"] == "9999999"
    assert result["status"] == "ADDED"
    assert result["impressions"] == 120
    assert result["clicks"] == 10
    assert result["cost_micros"] == 6000000
    assert result["conversions"] == 1.0
    assert result["ctr"] == 0.083


def test_matched_keyword_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["matched_keyword_id"] == "3333000001"
    assert result["matched_keyword_text"] == "widget automation software"
    assert result["matched_keyword_match_type"] == "EXACT"


def test_excluded_search_term(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    result = parse_row(row)
    assert result["status"] == "EXCLUDED"


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
