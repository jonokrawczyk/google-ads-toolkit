"""Tests for pull/negatives.py.

Monkeypatches build_client to return a fake stream for each of the 6
GAQL queries and asserts:
  - Row counts per table match fixture expectations
  - pull_runs row is written with puller='negatives' and status='success' (ok)
  - Re-running is idempotent (upsert does not double-count rows)
  - A GoogleAdsException on one query → summary.status is 'partial' (not crash)
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from tests._fake_row import make_fake_row

FIXTURES = Path(__file__).parent / "fixtures" / "gaql_mocks"


# ---------------------------------------------------------------------------
# Fixture data
# ---------------------------------------------------------------------------

def _load_fixture_rows(filename: str) -> list[Any]:
    data = json.loads((FIXTURES / filename).read_text())
    return [make_fake_row(r) for r in data["mock_rows"]]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _tmp_db() -> Path:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    p = Path(tmp.name)
    apply_schema(p)
    return p


def _make_fake_cfg(db_path: Path) -> MagicMock:
    cfg = MagicMock()
    cfg.db_path = db_path
    cfg.customer_id = "9999999"
    cfg.api_version = "v21"
    return cfg


def _build_negatives_client(
    customer_rows: list[Any],
    shared_set_rows: list[Any],
    shared_criterion_rows: list[Any],
    campaign_shared_set_rows: list[Any],
    campaign_negative_rows: list[Any],
    ad_group_negative_rows: list[Any],
) -> MagicMock:
    """Fake client that dispatches to the correct fixture rows based on query text."""

    def _search_stream(request: Any) -> Any:
        query: str = request.query
        if "customer_negative_criterion" in query:
            rows = customer_rows
        elif "FROM shared_set" in query and "campaign_shared_set" not in query:
            rows = shared_set_rows
        elif "FROM shared_criterion" in query:
            rows = shared_criterion_rows
        elif "FROM campaign_shared_set" in query:
            rows = campaign_shared_set_rows
        elif "FROM campaign_criterion" in query:
            rows = campaign_negative_rows
        elif "FROM ad_group_criterion" in query:
            rows = ad_group_negative_rows
        else:
            rows = []

        batch = MagicMock()
        batch.results = rows
        return iter([batch])

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream

    client = MagicMock()
    client.get_service.return_value = fake_service
    # Return a MagicMock with a settable .query attribute for the request object
    client.get_type.side_effect = lambda _: MagicMock()
    return client


# ---------------------------------------------------------------------------
# test_pull_negatives_row_counts
# ---------------------------------------------------------------------------


def test_pull_negatives_row_counts():
    """run() upserts the correct number of rows into each of the 6 tables."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    fake_client = _build_negatives_client(
        customer_rows=_load_fixture_rows("customer_negatives.json"),       # 5
        shared_set_rows=_load_fixture_rows("shared_set.json"),             # 3
        shared_criterion_rows=_load_fixture_rows("shared_criterion.json"), # 3
        campaign_shared_set_rows=_load_fixture_rows("campaign_shared_set.json"), # 3
        campaign_negative_rows=_load_fixture_rows("campaign_negative.json"),     # 3
        ad_group_negative_rows=_load_fixture_rows("ad_group_negative.json"),     # 3
    )

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.negatives import run

        summary = run(cfg)

    assert summary.status == "ok", f"Expected ok, got {summary.status!r}: {summary.error}"

    assert summary.rows_by_module["customer_negative_criteria"] == 5
    assert summary.rows_by_module["shared_sets"] == 3
    assert summary.rows_by_module["shared_criteria"] == 3
    assert summary.rows_by_module["campaign_shared_sets"] == 3
    assert summary.rows_by_module["campaign_negative_criteria"] == 3
    assert summary.rows_by_module["ad_group_negative_criteria"] == 3

    conn = get_connection(db_path)
    try:
        def count(table: str) -> int:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

        assert count("customer_negative_criteria") == 5
        assert count("shared_sets") == 3
        assert count("shared_criteria") == 3
        assert count("campaign_shared_sets") == 3
        assert count("campaign_negative_criteria") == 3
        assert count("ad_group_negative_criteria") == 3
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_pull_negatives_pull_runs_row
# ---------------------------------------------------------------------------


def test_pull_negatives_pull_runs_row():
    """run() writes a pull_runs row with puller='negatives' and status='ok'."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    fake_client = _build_negatives_client(
        customer_rows=_load_fixture_rows("customer_negatives.json"),
        shared_set_rows=_load_fixture_rows("shared_set.json"),
        shared_criterion_rows=_load_fixture_rows("shared_criterion.json"),
        campaign_shared_set_rows=_load_fixture_rows("campaign_shared_set.json"),
        campaign_negative_rows=_load_fixture_rows("campaign_negative.json"),
        ad_group_negative_rows=_load_fixture_rows("ad_group_negative.json"),
    )

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.negatives import run

        run(cfg)

    conn = get_connection(db_path)
    try:
        pr = conn.execute(
            "SELECT puller, status, rows_written FROM pull_runs "
            "WHERE puller='negatives' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert pr is not None, "Expected a pull_runs row for negatives"
        assert pr["puller"] == "negatives"
        assert pr["status"] == "ok"
        assert pr["rows_written"] == 20  # 5 + 3 + 3 + 3 + 3 + 3
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_pull_negatives_idempotent
# ---------------------------------------------------------------------------


def test_pull_negatives_idempotent():
    """Running negatives twice does not duplicate rows (upsert semantics)."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    def _make_client():
        return _build_negatives_client(
            customer_rows=_load_fixture_rows("customer_negatives.json"),
            shared_set_rows=_load_fixture_rows("shared_set.json"),
            shared_criterion_rows=_load_fixture_rows("shared_criterion.json"),
            campaign_shared_set_rows=_load_fixture_rows("campaign_shared_set.json"),
            campaign_negative_rows=_load_fixture_rows("campaign_negative.json"),
            ad_group_negative_rows=_load_fixture_rows("ad_group_negative.json"),
        )

    with patch("google_ads_toolkit.client.build_client", side_effect=[_make_client(), _make_client()]):
        from google_ads_toolkit.pull.negatives import run

        run(cfg)
        run(cfg)

    conn = get_connection(db_path)
    try:
        def count(table: str) -> int:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

        assert count("customer_negative_criteria") == 5, "Idempotency broken for customer_negative_criteria"
        assert count("shared_sets") == 3, "Idempotency broken for shared_sets"
        assert count("shared_criteria") == 3, "Idempotency broken for shared_criteria"
        assert count("campaign_shared_sets") == 3, "Idempotency broken for campaign_shared_sets"
        assert count("campaign_negative_criteria") == 3, "Idempotency broken for campaign_negative_criteria"
        assert count("ad_group_negative_criteria") == 3, "Idempotency broken for ad_group_negative_criteria"
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_pull_negatives_partial_failure_on_google_ads_exception
# ---------------------------------------------------------------------------


def test_pull_negatives_partial_failure_on_google_ads_exception():
    """A GoogleAdsException on one query → status='partial', no crash, pull_runs written."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    class _FakeGAE(Exception):
        failure = True

        def __str__(self) -> str:
            return "PERMISSION_DENIED: ad_group_criterion access denied"

    def _search_stream_with_error(request: Any) -> Any:
        query: str = request.query
        if "FROM ad_group_criterion" in query:
            raise _FakeGAE("denied")
        # All others succeed with empty results
        batch = MagicMock()
        batch.results = []
        return iter([batch])

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream_with_error
    fake_client = MagicMock()
    fake_client.get_service.return_value = fake_service
    fake_client.get_type.side_effect = lambda _: MagicMock()

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.negatives import run

        summary = run(cfg)

    assert summary.status == "partial", f"Expected partial, got {summary.status!r}"

    conn = get_connection(db_path)
    try:
        pr = conn.execute(
            "SELECT status FROM pull_runs WHERE puller='negatives' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert pr is not None, "pull_runs row must exist even on partial failure"
        assert pr["status"] == "partial"
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)
