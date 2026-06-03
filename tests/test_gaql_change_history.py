"""Tests for gaql/change_history.py (v21 change_status resource)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.change_history import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)
from tests._fake_row import make_fake_row
from tests._gaql_lint import assert_gaql_valid

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "change_history.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "change_status"
    assert DIMENSION_TABLE is None
    assert FACT_TABLE is None


def test_gaql_smoke_check():
    assert_gaql_valid(QUERY)


def test_gaql_has_limit():
    """change_status queries must have LIMIT per CLAUDE.md rule 6."""
    assert "LIMIT" in QUERY.upper()


def test_gaql_uses_change_status():
    """Query must use change_status resource, not change_event."""
    assert "FROM change_status" in QUERY
    assert "change_event" not in QUERY


def test_format_query_fills_placeholders(fixture):
    args = fixture["query_template_args"]
    filled = format_query(**args)
    assert "{start_datetime}" not in filled
    assert "{end_datetime}" not in filled
    assert args["start_datetime"] in filled
    assert args["end_datetime"] in filled


def test_format_query_missing_arg():
    with pytest.raises(KeyError):
        format_query(start_datetime="2026-04-01 00:00:00")


def test_format_query_rejects_window_over_14_days():
    """Window > 14 days must raise ValueError."""
    with pytest.raises(ValueError, match="14"):
        format_query(
            start_datetime="2026-03-01 00:00:00",
            end_datetime="2026-04-01 00:00:00",
        )


def test_format_query_accepts_window_under_14_days():
    """Window <= 14 days must succeed."""
    filled = format_query(
        start_datetime="2026-04-01 00:00:00",
        end_datetime="2026-04-07 23:59:59",
    )
    assert "change_status" in filled


def test_parse_row_returns_dict(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert isinstance(result, dict)


def test_parse_row_campaign_status(fixture):
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["change_date_time"] == "2026-04-02T14:30:00Z"
    assert result["customer_id"] == "9999999"
    assert result["resource_type"] == "CAMPAIGN"
    assert result["resource_name"] == "customers/9999999/campaigns/1111000001"
    assert result["change_type"] == "ENABLED"


def test_parse_row_unavailable_fields_are_none(fixture):
    """Fields not available from change_status should be None."""
    row = make_fake_row(fixture["mock_rows"][0])
    result = parse_row(row)
    assert result["changed_fields"] is None
    assert result["old_resource_json"] is None
    assert result["new_resource_json"] is None
    assert result["user_email"] is None
    assert result["client_type"] is None


def test_parse_row_ad_group(fixture):
    row = make_fake_row(fixture["mock_rows"][1])
    result = parse_row(row)
    assert result["resource_type"] == "AD_GROUP"
    assert result["change_type"] == "ENABLED"


def test_parse_row_criterion(fixture):
    row = make_fake_row(fixture["mock_rows"][2])
    result = parse_row(row)
    assert result["resource_type"] == "AD_GROUP_CRITERION"
    assert result["change_type"] == "ENABLED"


def test_all_rows_parse(fixture):
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert isinstance(result, dict)
        assert "change_date_time" in result
        assert "customer_id" in result


def test_parse_row_schema_columns(fixture):
    """Result dict must have all columns expected by change_events table."""
    required_keys = {
        "change_date_time", "customer_id", "resource_type", "resource_name",
        "change_type", "changed_fields", "old_resource_json",
        "new_resource_json", "user_email", "client_type",
    }
    for mock_row in fixture["mock_rows"]:
        result = parse_row(make_fake_row(mock_row))
        assert required_keys.issubset(result.keys()), (
            f"Missing keys: {required_keys - result.keys()}"
        )
