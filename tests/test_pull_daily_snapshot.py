"""Integration tests for pull/daily_snapshot.py."""
from __future__ import annotations

import json
import tempfile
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


def _build_fake_client(module_rows: dict[str, list[Any]]) -> MagicMock:
    """Build a fake GoogleAdsClient.

    module_rows: {module_name: [list of SimpleNamespace fake rows]}

    Dispatch strategy: for each search_stream call, try to match the query
    against the format_query() output of each known module. Uses keyword
    markers in the query (WHERE clause content, specific field names) to
    disambiguate modules that share the same resource (e.g. keywords and
    audiences both use ad_group_criterion).
    """

    def _make_service(module_rows_inner: dict[str, list[Any]]) -> MagicMock:
        import importlib
        import re

        # Pre-build a list of (module_name, formatted_query_snippet, rows)
        # We identify each module by a unique substring in its query
        module_query_map: list[tuple[str, str, list[Any]]] = []
        for mod_name, rows in module_rows_inner.items():
            try:
                mod = importlib.import_module(f"google_ads_toolkit.gaql.{mod_name}")
                # Get RESOURCE for a basic matcher
                resource = getattr(mod, "RESOURCE", mod_name)
            except ImportError:
                resource = mod_name
            module_query_map.append((mod_name, resource, rows))

        def _search_stream(request: Any) -> Any:
            query = getattr(request, "query", "") or ""

            # Special case: keywords vs audiences both use ad_group_criterion
            # Disambiguate by WHERE clause content
            if "FROM ad_group_criterion" in query:
                if "type = 'KEYWORD'" in query or "type = 'USER_LIST'" in query:
                    if "type = 'KEYWORD'" in query:
                        for mod_name, _resource, resource_rows in module_query_map:
                            if mod_name == "keywords":
                                batch = MagicMock()
                                batch.results = resource_rows
                                return iter([batch])
                    elif "type = 'USER_LIST'" in query:
                        for mod_name, _resource, resource_rows in module_query_map:
                            if mod_name == "audiences":
                                batch = MagicMock()
                                batch.results = resource_rows
                                return iter([batch])

            # Match "FROM <resource>" followed by whitespace or end-of-string
            # Use longest-resource-first to avoid "ad_group" matching "ad_group_criterion"
            sorted_map = sorted(module_query_map, key=lambda t: -len(t[1]))
            for _mod_name, resource, resource_rows in sorted_map:
                pattern = rf"FROM {re.escape(resource)}(\s|$)"
                if re.search(pattern, query):
                    batch = MagicMock()
                    batch.results = resource_rows
                    return iter([batch])

            # Fallback: return empty
            batch = MagicMock()
            batch.results = []
            return iter([batch])

        service = MagicMock()
        service.search_stream.side_effect = _search_stream
        return service

    client = MagicMock()
    client.get_service.return_value = _make_service(module_rows)
    client.get_type.return_value = MagicMock()
    return client


# ---------------------------------------------------------------------------
# test_end_to_end_mocked
# ---------------------------------------------------------------------------


def test_end_to_end_mocked():
    """Full daily_snapshot run with mocked client. Asserts DB rows + pull_runs status."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    # Build fake rows from fixtures
    campaigns_fixture = _load_fixture("campaigns")
    ad_groups_fixture = _load_fixture("ad_groups")
    keywords_fixture = _load_fixture("keywords")
    search_terms_fixture = _load_fixture("search_terms")
    budgets_fixture = _load_fixture("budgets")

    module_rows = {
        "campaigns": [make_fake_row(r) for r in campaigns_fixture["mock_rows"]],
        "budgets": [make_fake_row(r) for r in budgets_fixture["mock_rows"]],
        "ad_groups": [make_fake_row(r) for r in ad_groups_fixture["mock_rows"]],
        "keywords": [make_fake_row(r) for r in keywords_fixture["mock_rows"]],
        "search_terms": [make_fake_row(r) for r in search_terms_fixture["mock_rows"]],
        # Other modules return empty for this test
        "ads": [],
        "extensions": [],
        "conversions": [],
        "audiences": [],
        "auction_insights": [],  # skipped anyway
        "change_history": [],
        "recommendations": [],
        "quality_score": [],
    }

    fake_client = _build_fake_client(module_rows)

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.daily_snapshot import run

        summary = run(cfg, date="2026-04-01")

    # Status should be partial because auction_insights is skipped
    assert summary.status == "partial", f"Expected partial, got {summary.status!r}"

    # accounts must NOT be pulled by daily_snapshot any more
    assert "accounts" not in summary.rows_by_module, (
        "accounts should not appear in daily_snapshot rows_by_module"
    )

    # First module pulled should be the campaigns dim-refresh pass,
    # followed by ad_groups/ads/keywords/extensions dim refreshes, then the
    # fact pass (starting with campaigns).
    first_module = next(iter(summary.rows_by_module))
    assert first_module == "campaigns_dim", (
        f"Expected campaigns_dim to be first module, got {first_module!r}"
    )
    assert "campaigns" in summary.rows_by_module, "fact pass for campaigns missing"

    # Verify rows in DB
    conn = get_connection(db_path)
    try:
        campaigns_count = conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0]
        assert campaigns_count >= 1, "Expected at least 1 campaign row"

        campaign_daily_count = conn.execute("SELECT COUNT(*) FROM campaign_daily").fetchone()[0]
        assert campaign_daily_count >= 1, "Expected at least 1 campaign_daily row"

        ad_groups_count = conn.execute("SELECT COUNT(*) FROM ad_groups").fetchone()[0]
        assert ad_groups_count >= 1, "Expected at least 1 ad_group row"

        keywords_count = conn.execute("SELECT COUNT(*) FROM keywords").fetchone()[0]
        assert keywords_count >= 1, "Expected at least 1 keyword row"

        keyword_daily_count = conn.execute("SELECT COUNT(*) FROM keyword_daily").fetchone()[0]
        assert keyword_daily_count >= 1, "Expected at least 1 keyword_daily row"

        search_term_count = conn.execute("SELECT COUNT(*) FROM search_term_daily").fetchone()[0]
        assert search_term_count >= 1, "Expected at least 1 search_term_daily row"

        # pull_runs row
        pr = conn.execute(
            "SELECT status FROM pull_runs WHERE puller='daily_snapshot' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert pr is not None, "Expected a pull_runs row"
        assert pr["status"] == "partial", f"Expected partial pull_run status, got {pr['status']!r}"

        # auction_insights should be in status_by_module as skipped
        assert summary.status_by_module.get("auction_insights") == "skipped", (
            "auction_insights should be skipped"
        )

        # No dev token in pull_runs.error
        errors_row = conn.execute(
            "SELECT error FROM pull_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        error_text = errors_row["error"] or ""
        # Verify no real secret values leaked (env may not be set in CI, that's fine)
        import os

        dev_token = os.environ.get("GOOGLE_ADS_DEVELOPER_TOKEN", "")
        if dev_token:
            assert dev_token not in error_text
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_single_transaction_semantics
# ---------------------------------------------------------------------------


def test_single_transaction_semantics():
    """A hard RuntimeError in one module rolls back the entire transaction."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    # First module (campaigns) returns a row; second module (ad_groups) raises RuntimeError
    campaigns_fixture = _load_fixture("campaigns")
    campaign_rows = [make_fake_row(r) for r in campaigns_fixture["mock_rows"]]

    call_count = {"n": 0}

    def _search_stream(request: Any) -> Any:
        call_count["n"] += 1
        if call_count["n"] == 1:
            # campaigns call — succeeds (accounts no longer in daily_snapshot)
            batch = MagicMock()
            batch.results = campaign_rows
            return iter([batch])
        # Any subsequent call raises a RuntimeError (not GoogleAdsException)
        raise RuntimeError("unexpected database error")

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream
    fake_client = MagicMock()
    fake_client.get_service.return_value = fake_service
    fake_client.get_type.return_value = MagicMock()

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.daily_snapshot import run

        summary = run(cfg, date="2026-04-01")

    assert summary.status == "failed", f"Expected failed, got {summary.status!r}"

    # Because of rollback, no rows should be in the DB
    conn = get_connection(db_path)
    try:
        campaign_count = conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0]
        assert campaign_count == 0, (
            f"Expected 0 campaigns after rollback, got {campaign_count}"
        )
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_module_failure_does_not_abort_run
# ---------------------------------------------------------------------------


def test_module_failure_does_not_abort_run():
    """GoogleAdsException on one module → others still pull → status partial."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    campaigns_fixture = _load_fixture("campaigns")
    campaign_rows = [make_fake_row(r) for r in campaigns_fixture["mock_rows"]]

    call_count = {"n": 0}

    class _FakeGAE(Exception):
        failure = True

        def __str__(self) -> str:
            return "FORBIDDEN: not authorized"

    def _search_stream(request: Any) -> Any:
        call_count["n"] += 1
        query = getattr(request, "query", "") or ""
        if "FROM campaign\n" in query or "FROM campaign " in query or query.strip().endswith("FROM campaign"):
            batch = MagicMock()
            batch.results = campaign_rows
            return iter([batch])
        if "FROM ad_group" in query:
            # Simulate a GoogleAdsException on ad_groups
            raise _FakeGAE("ad_group error")
        # Everything else returns empty
        batch = MagicMock()
        batch.results = []
        return iter([batch])

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream
    fake_client = MagicMock()
    fake_client.get_service.return_value = fake_service
    fake_client.get_type.return_value = MagicMock()

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.daily_snapshot import run

        summary = run(cfg, date="2026-04-01")

    # Run should complete (not fail hard)
    assert summary.status in ("partial", "ok"), f"Unexpected status {summary.status!r}"

    # Campaigns should still have rows
    conn = get_connection(db_path)
    try:
        campaign_count = conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0]
        assert campaign_count >= 1, "campaigns should have rows even after ad_groups failure"
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)
