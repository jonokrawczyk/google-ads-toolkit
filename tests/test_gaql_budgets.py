"""Tests for gaql/budgets.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.budgets import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "budgets.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "campaign_budget"
    assert DIMENSION_TABLE == "campaign_budgets"
    assert FACT_TABLE is None


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_format_query_no_params(fixture):
    filled = format_query(**fixture["query_template_args"])
    assert filled.strip()
    assert "campaign_budget" in filled
    # No unfilled placeholders
    import re
    assert not re.search(r"\{[a-z_]+\}", filled)


def test_parse_row_returns_dict(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, dict)


def test_parse_row_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["budget_id"] == "8888000001"
    assert result["customer_id"] == "9999999"
    assert result["name"] == "Campaign A Budget"
    assert result["amount_micros"] == 100000000
    assert result["delivery_method"] == "STANDARD"
    assert result["period"] == "DAILY"
    assert result["explicitly_shared"] == 0
    assert result["has_recommended_budget"] == 1
    assert result["recommended_budget_amount_micros"] == 120000000
    assert "first_seen_at" in result
    assert "last_seen_at" in result


def test_no_recommended_budget(fixture):
    row = make_fake_row(fixture["mock_rows"][1])
    result = parse_row(row)
    assert result["has_recommended_budget"] == 0
    assert result["recommended_budget_amount_micros"] is None


def test_explicitly_shared_budget(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    result = parse_row(row)
    assert result["explicitly_shared"] == 1
    assert result["name"] == "Shared Budget Pool"


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
