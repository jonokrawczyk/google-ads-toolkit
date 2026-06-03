"""Tests for gaql/campaign_ad_group_negatives.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.campaign_ad_group_negatives import (
    AD_GROUP_NEGATIVES_QUERY,
    AD_GROUP_NEGATIVES_RESOURCE,
    AD_GROUP_NEGATIVES_TABLE,
    CAMPAIGN_NEGATIVES_QUERY,
    CAMPAIGN_NEGATIVES_RESOURCE,
    CAMPAIGN_NEGATIVES_TABLE,
    DIMENSION_TABLE,
    FACT_TABLE,
    RESOURCE,
    parse_ad_group_negative_row,
    parse_campaign_negative_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

CAMPAIGN_FIXTURE = (
    Path(__file__).parent / "fixtures" / "gaql_mocks" / "campaign_negative.json"
)
AD_GROUP_FIXTURE = (
    Path(__file__).parent / "fixtures" / "gaql_mocks" / "ad_group_negative.json"
)


@pytest.fixture()
def campaign_fixture():
    return json.loads(CAMPAIGN_FIXTURE.read_text())


@pytest.fixture()
def ad_group_fixture():
    return json.loads(AD_GROUP_FIXTURE.read_text())


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


def test_module_constants():
    assert RESOURCE == "campaign_criterion"
    assert DIMENSION_TABLE == "campaign_negative_criteria"
    assert FACT_TABLE is None


def test_campaign_negatives_constants():
    assert CAMPAIGN_NEGATIVES_RESOURCE == "campaign_criterion"
    assert CAMPAIGN_NEGATIVES_TABLE == "campaign_negative_criteria"


def test_ad_group_negatives_constants():
    assert AD_GROUP_NEGATIVES_RESOURCE == "ad_group_criterion"
    assert AD_GROUP_NEGATIVES_TABLE == "ad_group_negative_criteria"


# ---------------------------------------------------------------------------
# GAQL lint
# ---------------------------------------------------------------------------


def test_campaign_negatives_query_gaql_valid():
    assert_gaql_valid(CAMPAIGN_NEGATIVES_QUERY)


def test_ad_group_negatives_query_gaql_valid():
    assert_gaql_valid(AD_GROUP_NEGATIVES_QUERY)


def test_campaign_negatives_query_has_no_or():
    import re

    assert not re.search(r"\bOR\b", CAMPAIGN_NEGATIVES_QUERY, re.IGNORECASE)


def test_ad_group_negatives_query_has_no_or():
    import re

    assert not re.search(r"\bOR\b", AD_GROUP_NEGATIVES_QUERY, re.IGNORECASE)


def test_campaign_negatives_query_filters_negative_and_not_removed():
    assert "campaign_criterion.negative = TRUE" in CAMPAIGN_NEGATIVES_QUERY
    assert "campaign_criterion.status != 'REMOVED'" in CAMPAIGN_NEGATIVES_QUERY


def test_ad_group_negatives_query_filters_keyword_only():
    assert "ad_group_criterion.type = 'KEYWORD'" in AD_GROUP_NEGATIVES_QUERY
    assert "ad_group_criterion.negative = TRUE" in AD_GROUP_NEGATIVES_QUERY
    assert "ad_group_criterion.status != 'REMOVED'" in AD_GROUP_NEGATIVES_QUERY


def test_campaign_negatives_query_from_campaign_criterion():
    assert "FROM campaign_criterion" in CAMPAIGN_NEGATIVES_QUERY


def test_ad_group_negatives_query_from_ad_group_criterion():
    assert "FROM ad_group_criterion" in AD_GROUP_NEGATIVES_QUERY


# ---------------------------------------------------------------------------
# parse_campaign_negative_row
# ---------------------------------------------------------------------------


def test_parse_campaign_negative_keyword_row(campaign_fixture):
    row = make_fake_row(campaign_fixture["mock_rows"][0])
    result = parse_campaign_negative_row(row)
    assert isinstance(result, dict)
    assert result["campaign_id"] == "1111000001"
    assert result["criterion_id"] == "7771000001"
    assert result["type"] == "KEYWORD"
    assert result["text"] == "free widget management"
    assert result["match_type"] == "BROAD"


def test_parse_campaign_negative_keyword_phrase_row(campaign_fixture):
    row = make_fake_row(campaign_fixture["mock_rows"][1])
    result = parse_campaign_negative_row(row)
    assert result["type"] == "KEYWORD"
    assert result["text"] == "unrelated job listing"
    assert result["match_type"] == "PHRASE"


def test_parse_campaign_negative_placement_row(campaign_fixture):
    row = make_fake_row(campaign_fixture["mock_rows"][2])
    result = parse_campaign_negative_row(row)
    assert result["campaign_id"] == "1111000001"
    assert result["criterion_id"] == "7771000003"
    assert result["type"] == "PLACEMENT"
    assert result["text"] == "spammy-news-site.example.com"
    assert result["match_type"] is None


def test_parse_campaign_negative_keyword_has_non_null_match_type(campaign_fixture):
    for mock_row in campaign_fixture["mock_rows"]:
        row = make_fake_row(mock_row)
        result = parse_campaign_negative_row(row)
        if result["type"] == "KEYWORD":
            assert result["match_type"] is not None, (
                f"KEYWORD row {result['criterion_id']} should have non-null match_type"
            )


def test_parse_campaign_negative_placement_has_null_match_type(campaign_fixture):
    for mock_row in campaign_fixture["mock_rows"]:
        row = make_fake_row(mock_row)
        result = parse_campaign_negative_row(row)
        if result["type"] == "PLACEMENT":
            assert result["match_type"] is None


def test_all_campaign_negative_rows_parse(campaign_fixture):
    for mock_row in campaign_fixture["mock_rows"]:
        result = parse_campaign_negative_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert "campaign_id" in result
        assert "criterion_id" in result


# ---------------------------------------------------------------------------
# parse_ad_group_negative_row
# ---------------------------------------------------------------------------


def test_parse_ad_group_negative_keyword_row(ad_group_fixture):
    row = make_fake_row(ad_group_fixture["mock_rows"][0])
    result = parse_ad_group_negative_row(row)
    assert isinstance(result, dict)
    assert result["ad_group_id"] == "2222000001"
    assert result["campaign_id"] == "1111000001"
    assert result["criterion_id"] == "6661000001"
    assert result["type"] == "KEYWORD"
    assert result["text"] == "free insurance software"
    assert result["match_type"] == "BROAD"


def test_parse_ad_group_negative_exact_match_row(ad_group_fixture):
    row = make_fake_row(ad_group_fixture["mock_rows"][1])
    result = parse_ad_group_negative_row(row)
    assert result["type"] == "KEYWORD"
    assert result["text"] == "unrelated job training"
    assert result["match_type"] == "EXACT"


def test_parse_ad_group_negative_phrase_match_row(ad_group_fixture):
    row = make_fake_row(ad_group_fixture["mock_rows"][2])
    result = parse_ad_group_negative_row(row)
    assert result["ad_group_id"] == "2222000002"
    assert result["campaign_id"] == "1111000002"
    assert result["type"] == "KEYWORD"
    assert result["text"] == "unrelated training course"
    assert result["match_type"] == "PHRASE"


def test_parse_ad_group_negative_keyword_match_type_non_null(ad_group_fixture):
    """All ad-group negative rows are KEYWORD; match_type must never be null."""
    for mock_row in ad_group_fixture["mock_rows"]:
        row = make_fake_row(mock_row)
        result = parse_ad_group_negative_row(row)
        assert result["type"] == "KEYWORD"
        assert result["match_type"] is not None, (
            f"Ad-group negative KEYWORD row {result['criterion_id']} has null match_type"
        )


def test_all_ad_group_negative_rows_parse(ad_group_fixture):
    for mock_row in ad_group_fixture["mock_rows"]:
        result = parse_ad_group_negative_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert "ad_group_id" in result
        assert "criterion_id" in result


def test_ad_group_negative_result_has_all_schema_columns(ad_group_fixture):
    row = make_fake_row(ad_group_fixture["mock_rows"][0])
    result = parse_ad_group_negative_row(row)
    expected_keys = {"ad_group_id", "campaign_id", "criterion_id", "type", "text", "match_type"}
    assert set(result.keys()) == expected_keys


def test_campaign_negative_result_has_all_schema_columns(campaign_fixture):
    row = make_fake_row(campaign_fixture["mock_rows"][0])
    result = parse_campaign_negative_row(row)
    expected_keys = {"campaign_id", "criterion_id", "type", "text", "match_type"}
    assert set(result.keys()) == expected_keys
