"""Tests for gaql/recommendations.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.recommendations import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "recommendations.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "recommendation"
    assert DIMENSION_TABLE is None
    assert FACT_TABLE is None


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_format_query_no_params(fixture):
    filled = format_query(**fixture["query_template_args"])
    assert filled.strip()
    assert "recommendation" in filled.lower()


def test_parse_row_returns_dict(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, dict)


def test_parse_row_keyword_recommendation(fixture):
    """KEYWORD recommendation → medium severity, ad_group entity."""
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["detector"] == "recommendations"
    assert result["severity"] == "medium"
    assert result["entity_type"] == "ad_group"
    assert result["entity_id"] == "2222000001"
    assert result["customer_id"] == "9999999"
    assert result["status"] == "new"


def test_parse_row_keyword_details(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    details = json.loads(result["details"])
    assert details["recommendation_type"] == "KEYWORD"
    assert details["keyword_text"] == "widget automation software"
    assert details["keyword_match_type"] == "EXACT"


def test_parse_row_keyword_summary_contains_text(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert "widget automation software" in result["summary"]


def test_parse_row_keyword_recommended_action(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["recommended_action"] is not None
    action = json.loads(result["recommended_action"])
    assert action["writer"] == "keywords"
    assert action["args"]["keyword_text"] == "widget automation software"


def test_parse_row_target_cpa_recommendation(fixture):
    """TARGET_CPA_OPT_IN → high severity, campaign entity."""
    row = make_fake_row(fixture["mock_rows"][1])
    result = parse_row(row)
    assert result["severity"] == "high"
    assert result["entity_type"] == "campaign"
    assert result["entity_id"] == "1111000001"
    details = json.loads(result["details"])
    assert details["target_cpa_micros"] == 45000000


def test_parse_row_target_cpa_summary(fixture):
    row = make_fake_row(fixture["mock_rows"][1])
    result = parse_row(row)
    assert "45.00" in result["summary"]


def test_parse_row_target_cpa_recommended_action(fixture):
    row = make_fake_row(fixture["mock_rows"][1])
    result = parse_row(row)
    assert result["recommended_action"] is not None
    action = json.loads(result["recommended_action"])
    assert action["writer"] == "bid_strategy"
    assert action["args"]["target_cpa_micros"] == 45000000


def test_parse_row_sitelink_recommendation(fixture):
    """SITELINK_EXTENSION → low severity."""
    row = make_fake_row(fixture["mock_rows"][2])
    result = parse_row(row)
    assert result["severity"] == "low"
    assert result["detector"] == "recommendations"
    # No specific recommended_action for sitelinks
    assert result["recommended_action"] is None


def test_parse_row_findings_shape(fixture):
    """Result dict must contain all required findings columns."""
    required_keys = {
        "detected_at", "detector", "severity", "scope",
        "entity_type", "entity_id", "entity_name", "customer_id",
        "summary", "details", "recommended_action", "status",
        "acknowledged_at", "applied_mutation_plan_id", "dismissed_reason",
    }
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert required_keys.issubset(result.keys()), (
            f"Missing keys: {required_keys - result.keys()}"
        )


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert result["status"] == "new"
