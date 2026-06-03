"""Tests for gaql/shared_negatives.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.shared_negatives import (
    CAMPAIGN_SHARED_SETS_QUERY,
    CAMPAIGN_SHARED_SETS_RESOURCE,
    CAMPAIGN_SHARED_SETS_TABLE,
    DIMENSION_TABLE,
    FACT_TABLE,
    RESOURCE,
    SHARED_CRITERIA_QUERY,
    SHARED_CRITERIA_RESOURCE,
    SHARED_CRITERIA_TABLE,
    SHARED_SETS_QUERY,
    SHARED_SETS_RESOURCE,
    SHARED_SETS_TABLE,
    parse_campaign_shared_set_row,
    parse_shared_criterion_row,
    parse_shared_set_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURES = Path(__file__).parent / "fixtures" / "gaql_mocks"


@pytest.fixture()
def shared_set_fixture():
    return json.loads((FIXTURES / "shared_set.json").read_text())


@pytest.fixture()
def shared_criterion_fixture():
    return json.loads((FIXTURES / "shared_criterion.json").read_text())


@pytest.fixture()
def campaign_shared_set_fixture():
    return json.loads((FIXTURES / "campaign_shared_set.json").read_text())


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


def test_module_constants():
    assert RESOURCE == "shared_set"
    assert DIMENSION_TABLE == "shared_sets"
    assert FACT_TABLE is None


def test_query1_constants():
    assert SHARED_SETS_RESOURCE == "shared_set"
    assert SHARED_SETS_TABLE == "shared_sets"


def test_query2_constants():
    assert SHARED_CRITERIA_RESOURCE == "shared_criterion"
    assert SHARED_CRITERIA_TABLE == "shared_criteria"


def test_query3_constants():
    assert CAMPAIGN_SHARED_SETS_RESOURCE == "campaign_shared_set"
    assert CAMPAIGN_SHARED_SETS_TABLE == "campaign_shared_sets"


# ---------------------------------------------------------------------------
# GAQL lint checks
# ---------------------------------------------------------------------------


def test_shared_sets_query_gaql_valid():
    assert_gaql_valid(SHARED_SETS_QUERY)


def test_shared_criteria_query_gaql_valid():
    assert_gaql_valid(SHARED_CRITERIA_QUERY)


def test_campaign_shared_sets_query_gaql_valid():
    assert_gaql_valid(CAMPAIGN_SHARED_SETS_QUERY)


# ---------------------------------------------------------------------------
# parse_shared_set_row
# ---------------------------------------------------------------------------


def test_parse_shared_set_row_fields(shared_set_fixture):
    row = make_fake_row(shared_set_fixture["mock_rows"][0])
    result = parse_shared_set_row(row)
    assert result["shared_set_id"] == "111000001"
    assert result["customer_id"] == "9999999"
    assert result["name"] == "Brand Negative Keywords"
    assert result["type"] == "NEGATIVE_KEYWORDS"
    assert result["status"] == "ACTIVE"
    assert result["member_count"] == 42
    assert result["reference_count"] == 3
    assert result["first_seen_at"] == "1970-01-01T00:00:00Z"
    assert result["last_seen_at"] == "1970-01-01T00:00:00Z"


def test_parse_shared_set_row_placement_type(shared_set_fixture):
    row = make_fake_row(shared_set_fixture["mock_rows"][2])
    result = parse_shared_set_row(row)
    assert result["shared_set_id"] == "111000003"
    assert result["type"] == "NEGATIVE_PLACEMENTS"


def test_parse_shared_set_row_returns_dict(shared_set_fixture):
    for mock_row in shared_set_fixture["mock_rows"]:
        result = parse_shared_set_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert "shared_set_id" in result


# ---------------------------------------------------------------------------
# parse_shared_criterion_row
# ---------------------------------------------------------------------------


def test_parse_shared_criterion_row_keyword(shared_criterion_fixture):
    row = make_fake_row(shared_criterion_fixture["mock_rows"][0])
    result = parse_shared_criterion_row(row)
    assert result["shared_set_id"] == "111000001"
    assert result["criterion_id"] == "222000001"
    assert result["type"] == "KEYWORD"
    assert result["text"] == "free widget tool"
    assert result["match_type"] == "BROAD"


def test_parse_shared_criterion_row_phrase_match(shared_criterion_fixture):
    row = make_fake_row(shared_criterion_fixture["mock_rows"][1])
    result = parse_shared_criterion_row(row)
    assert result["shared_set_id"] == "111000001"
    assert result["criterion_id"] == "222000002"
    assert result["text"] == "widget software free trial"
    assert result["match_type"] == "PHRASE"


def test_parse_shared_criterion_row_placement(shared_criterion_fixture):
    row = make_fake_row(shared_criterion_fixture["mock_rows"][2])
    result = parse_shared_criterion_row(row)
    assert result["shared_set_id"] == "111000003"
    assert result["criterion_id"] == "222000003"
    assert result["type"] == "PLACEMENT"
    assert result["text"] == "www.example-spam-site.com"
    assert result["match_type"] is None


def test_parse_shared_criterion_row_extracts_shared_set_id_from_resource_name(
    shared_criterion_fixture,
):
    """shared_criterion.shared_set is a resource name; shared_set_id must be extracted."""
    row = make_fake_row(shared_criterion_fixture["mock_rows"][0])
    result = parse_shared_criterion_row(row)
    # The fixture has resource name "customers/9999999/sharedSets/111000001"
    assert result["shared_set_id"] == "111000001"


def test_parse_shared_criterion_row_returns_dict(shared_criterion_fixture):
    for mock_row in shared_criterion_fixture["mock_rows"]:
        result = parse_shared_criterion_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert "shared_set_id" in result
        assert "criterion_id" in result


# ---------------------------------------------------------------------------
# parse_campaign_shared_set_row
# ---------------------------------------------------------------------------


def test_parse_campaign_shared_set_row_fields(campaign_shared_set_fixture):
    row = make_fake_row(campaign_shared_set_fixture["mock_rows"][0])
    result = parse_campaign_shared_set_row(row)
    assert result["campaign_id"] == "1111000001"
    assert result["shared_set_id"] == "111000001"
    assert result["status"] == "ENABLED"
    assert result["first_seen_at"] == "1970-01-01T00:00:00Z"
    assert result["last_seen_at"] == "1970-01-01T00:00:00Z"


def test_parse_campaign_shared_set_row_second_campaign(campaign_shared_set_fixture):
    row = make_fake_row(campaign_shared_set_fixture["mock_rows"][1])
    result = parse_campaign_shared_set_row(row)
    assert result["campaign_id"] == "1111000002"
    assert result["shared_set_id"] == "111000001"


def test_parse_campaign_shared_set_row_returns_dict(campaign_shared_set_fixture):
    for mock_row in campaign_shared_set_fixture["mock_rows"]:
        result = parse_campaign_shared_set_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert "campaign_id" in result
        assert "shared_set_id" in result


# ---------------------------------------------------------------------------
# Query structural checks
# ---------------------------------------------------------------------------


def test_shared_sets_query_has_where_status():
    assert "shared_set.status != 'REMOVED'" in SHARED_SETS_QUERY


def test_shared_sets_query_from_shared_set():
    assert "FROM shared_set" in SHARED_SETS_QUERY


def test_shared_criteria_query_from_shared_criterion():
    assert "FROM shared_criterion" in SHARED_CRITERIA_QUERY


def test_campaign_shared_sets_query_has_where_status():
    assert "campaign_shared_set.status != 'REMOVED'" in CAMPAIGN_SHARED_SETS_QUERY


def test_campaign_shared_sets_query_from_campaign_shared_set():
    assert "FROM campaign_shared_set" in CAMPAIGN_SHARED_SETS_QUERY
