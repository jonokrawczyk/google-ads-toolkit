"""Tests for pull/hourly_pacing.py."""
from __future__ import annotations

import json
import tempfile
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from tests._fake_row import make_fake_row

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "gaql_mocks"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())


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


def _build_pacing_client(campaign_rows: list[Any], budget_rows: list[Any]) -> MagicMock:
    """Fake client that returns campaigns for campaign query and budgets for budget query."""

    def _search_stream(request: Any) -> Any:
        query = getattr(request, "query", "") or ""
        if "FROM campaign_budget" in query:
            batch = MagicMock()
            batch.results = budget_rows
            return iter([batch])
        if "FROM campaign" in query:
            batch = MagicMock()
            batch.results = campaign_rows
            return iter([batch])
        batch = MagicMock()
        batch.results = []
        return iter([batch])

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream

    client = MagicMock()
    client.get_service.return_value = fake_service
    client.get_type.return_value = MagicMock()
    return client


# ---------------------------------------------------------------------------
# test_hourly_pacing_writes_pacing_events
# ---------------------------------------------------------------------------


def test_hourly_pacing_writes_pacing_events():
    """hourly_pacing.run() writes pacing_events rows for each campaign."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    campaigns_fixture = _load_fixture("campaigns")
    budgets_fixture = _load_fixture("budgets")

    campaign_rows = [make_fake_row(r) for r in campaigns_fixture["mock_rows"]]
    budget_rows = [make_fake_row(r) for r in budgets_fixture["mock_rows"]]

    fake_client = _build_pacing_client(campaign_rows, budget_rows)

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.hourly_pacing import run

        summary = run(cfg)

    assert summary.status == "ok", f"Expected ok, got {summary.status!r}: {summary.error}"
    assert summary.pacing_rows >= 1, "Expected at least 1 pacing_event written"

    conn = get_connection(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM pacing_events").fetchone()[0]
        assert count >= 1, "Expected pacing_events rows in DB"
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_hourly_pacing_only_pulls_today
# ---------------------------------------------------------------------------


def test_hourly_pacing_only_pulls_today():
    """Assert the campaign GAQL query contains today's date only."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    today = date.today().isoformat()
    captured_queries: list[str] = []

    def _search_stream(request: Any) -> Any:
        query = getattr(request, "query", "") or ""
        captured_queries.append(query)
        batch = MagicMock()
        batch.results = []
        return iter([batch])

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream
    fake_client = MagicMock()
    fake_client.get_service.return_value = fake_service
    fake_client.get_type.return_value = MagicMock()

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.hourly_pacing import run

        run(cfg)

    # Find the campaign query: "FROM campaign\n" (not campaign_budget)
    import re as _re

    campaign_queries = [
        q for q in captured_queries
        if _re.search(r"FROM campaign(\s|$)", q) and "FROM campaign_budget" not in q
    ]
    assert len(campaign_queries) >= 1, f"No campaign query found in {captured_queries}"

    campaign_query = campaign_queries[0]
    assert today in campaign_query, (
        f"Today's date {today!r} not found in campaign query:\n{campaign_query}"
    )
    # Should NOT contain any other date (i.e. not yesterday)
    from datetime import timedelta

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    assert yesterday not in campaign_query, (
        f"Yesterday's date should not be in pacing query:\n{campaign_query}"
    )

    db_path.unlink(missing_ok=True)
