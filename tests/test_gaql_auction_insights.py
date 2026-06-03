"""Tests for gaql/auction_insights.py (stub module)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from google_ads_toolkit.gaql.auction_insights import (
    DIMENSION_TABLE,
    FACT_TABLE,
    QUERY,
    RESOURCE,
    format_query,
    parse_row,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gaql_mocks" / "auction_insights.json"


@pytest.fixture()
def fixture():
    return json.loads(FIXTURE_PATH.read_text())


def test_constants():
    assert RESOURCE == "domain_category"
    assert DIMENSION_TABLE is None
    assert FACT_TABLE is None


def test_query_is_stub():
    """QUERY should be a comment/stub, not a real GAQL query."""
    assert QUERY.startswith("--"), (
        "auction_insights.QUERY must be a stub comment (starts with '--')"
    )


def test_parse_row_raises_not_implemented():
    """parse_row must raise NotImplementedError — no GAQL endpoint exists."""
    with pytest.raises(NotImplementedError, match="auction_insights"):
        parse_row(object())


def test_format_query_raises_not_implemented():
    """format_query must raise NotImplementedError — stub module."""
    with pytest.raises(NotImplementedError, match="auction_insights"):
        format_query()


def test_fixture_has_no_mock_rows(fixture):
    """Fixture should have empty mock_rows (stub — no real API data)."""
    assert fixture["mock_rows"] == []


def test_fixture_documents_stub(fixture):
    """Fixture description should mention STUB."""
    assert "STUB" in fixture["description"].upper() or "stub" in fixture["description"]
