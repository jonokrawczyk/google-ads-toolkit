"""Tests for gaql/conversions.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.conversions import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "conversions.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "conversion_action"
    assert DIMENSION_TABLE == "conversion_actions"
    assert FACT_TABLE is None


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_format_query_no_params(fixture):
    filled = format_query()
    assert filled.strip()
    assert "conversion_action" in filled


def test_parse_row_returns_dict(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, dict)


def test_parse_row_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["conversion_action_id"] == "6666000001"
    assert result["customer_id"] == "9999999"
    assert result["name"] == "Form Submit - Demo Request"
    assert result["category"] == "LEAD"
    assert result["status"] == "ENABLED"
    assert result["type"] == "WEBPAGE"
    assert result["primary_for_goal"] == 1
    assert result["include_in_conversions_metric"] == 1
    assert result["counting_type"] == "ONE_PER_CLICK"
    assert result["click_through_lookback_window_days"] == 30
    assert result["view_through_lookback_window_days"] == 1
    assert result["default_value_micros"] == 0
    assert result["default_currency_code"] == "USD"


def test_non_zero_default_value_to_micros(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    result = parse_row(row)
    # 250.0 USD → 250_000_000 micros
    assert result["default_value_micros"] == 250_000_000


def test_hidden_conversion_action(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    result = parse_row(row)
    assert result["status"] == "HIDDEN"
    assert result["include_in_conversions_metric"] == 0


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
