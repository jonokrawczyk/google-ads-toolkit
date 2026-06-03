"""Tests for gaql/extensions.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.extensions import (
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

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "extensions.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "campaign_asset"
    assert DIMENSION_TABLE == "extensions"
    assert FACT_TABLE == "extension_daily"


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
    assert dim["feed_item_id"] == "5555000001"
    assert dim["customer_id"] == "9999999"
    assert dim["status"] == "ENABLED"
    assert dim["extension_type"] == "SITELINK"
    assert dim["attached_entity_type"] == "CAMPAIGN"
    assert dim["attached_entity_id"] == "1111000001"


def test_campaign_level_extension_entity(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, fact = parse_row(row)
    assert dim["attached_entity_type"] == "CAMPAIGN"
    assert dim["attached_entity_id"] == "1111000001"
    assert fact["attached_entity_id"] == "1111000001"


def test_parse_row_fact_fields(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    _, fact = parse_row(row)
    assert fact["date"] == "2026-04-01"
    assert fact["feed_item_id"] == "5555000001"
    assert fact["impressions"] == 400
    assert fact["clicks"] == 20
    assert fact["ctr"] == 0.05


def test_text_payload_serialized(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim, _ = parse_row(row)
    assert dim["text_payload"] is not None
    payload = json.loads(dim["text_payload"])
    assert isinstance(payload, dict)
    assert payload["name"] == "Example Sitelink"


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, tuple)


def test_dim_query_smoke_check():
    assert_gaql_valid(DIM_QUERY)


def test_dim_query_has_no_segments_or_metrics():
    assert "segments.date" not in DIM_QUERY
    assert "metrics." not in DIM_QUERY
    assert "campaign_asset.status != 'REMOVED'" in DIM_QUERY


def test_format_dim_query_is_parameterless():
    assert format_dim_query() == DIM_QUERY


def test_parse_dim_row_returns_dim_dict_only(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    dim = parse_dim_row(row)
    assert isinstance(dim, dict)
    assert "feed_item_id" in dim
