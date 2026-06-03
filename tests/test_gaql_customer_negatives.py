"""Tests for gaql/customer_negatives.py.

Note: customer_negative_criterion does NOT have a keyword sub-field.
Account-level keyword negatives use shared Negative Keyword Lists.
Supported types confirmed against v21 proto:
  PLACEMENT, MOBILE_APPLICATION, MOBILE_APP_CATEGORY, YOUTUBE_CHANNEL, YOUTUBE_VIDEO.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.customer_negatives import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = (
    Path(__file__).parent / "fixtures" / "gaql_mocks" / "customer_negatives.json"
)


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "customer_negative_criterion"
    assert DIMENSION_TABLE == "customer_negative_criteria"
    assert FACT_TABLE is None


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_format_query_is_passthrough():
    """format_query has no template params — must return QUERY unchanged."""
    result = format_query()
    assert result == QUERY


def test_parse_row_placement(fixture):
    """PLACEMENT: text = placement.url, match_type = None."""
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["criterion_id"] == "8881000001"
    assert result["customer_id"] == "9999999"
    assert result["type"] == "PLACEMENT"
    assert result["text"] == "example-spam-site.com"
    assert result["match_type"] is None


def test_parse_row_youtube_channel(fixture):
    """YOUTUBE_CHANNEL: text = youtube_channel.channel_id, match_type = None."""
    row = make_fake_row(fixture["mock_rows"][1])
    result = parse_row(row)
    assert result["criterion_id"] == "8881000002"
    assert result["customer_id"] == "9999999"
    assert result["type"] == "YOUTUBE_CHANNEL"
    assert result["text"] == "UCxyz1234"
    assert result["match_type"] is None


def test_parse_row_youtube_video(fixture):
    """YOUTUBE_VIDEO: text = youtube_video.video_id."""
    row = make_fake_row(fixture["mock_rows"][2])
    result = parse_row(row)
    assert result["type"] == "YOUTUBE_VIDEO"
    assert result["text"] == "dQw4w9WgXcQ"
    assert result["match_type"] is None


def test_parse_row_mobile_application(fixture):
    """MOBILE_APPLICATION: text = mobile_application.app_id."""
    row = make_fake_row(fixture["mock_rows"][3])
    result = parse_row(row)
    assert result["type"] == "MOBILE_APPLICATION"
    assert result["text"] == "1~com.example.freeapp"
    assert result["match_type"] is None


def test_parse_row_mobile_app_category(fixture):
    """MOBILE_APP_CATEGORY: text = mobile_app_category.mobile_app_category_constant."""
    row = make_fake_row(fixture["mock_rows"][4])
    result = parse_row(row)
    assert result["type"] == "MOBILE_APP_CATEGORY"
    assert result["text"] == "GAMES"
    assert result["match_type"] is None


def test_parse_row_no_first_last_seen(fixture):
    """parse_row must NOT include first_seen_at or last_seen_at — managed by upsert helper."""
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert "first_seen_at" not in result
    assert "last_seen_at" not in result


def test_query_has_no_keyword_fields():
    """Confirm the query does not reference keyword sub-fields (not valid on this resource)."""
    assert "keyword.text" not in QUERY
    assert "keyword.match_type" not in QUERY


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert "criterion_id" in result
        assert "customer_id" in result
        assert "type" in result
