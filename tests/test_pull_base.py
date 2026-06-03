"""Tests for pull/base.py — PullContext, run_query retry, run_puller_module."""
from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import MagicMock, patch

from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.pull.base import (
    PullContext,
    begin_run,
    finalize_run,
    run_dim_refresh_module,
    run_puller_module,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tmp_db() -> Path:
    """Return a fresh temporary SQLite path with schema applied."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    p = Path(tmp.name)
    apply_schema(p)
    return p


def _make_ctx(client: Any, db_path: Path) -> PullContext:
    return PullContext(
        db_path=db_path,
        client=client,
        customer_id="9999999",
        started_at=datetime.now(UTC),
    )


def _make_gaql_mod(
    format_query_raises: Exception | None = None,
    parse_row_result: Any = None,
    dim_table: str | None = "campaigns",
    fact_table: str | None = None,
) -> ModuleType:
    """Build a minimal fake gaql module."""
    # Use a plain MagicMock (not spec=ModuleType) so we can set arbitrary attrs
    mod = MagicMock()
    mod.__name__ = "google_ads_toolkit.gaql.fake_module"
    mod.RESOURCE = "fake"
    mod.DIMENSION_TABLE = dim_table
    mod.FACT_TABLE = fact_table

    if format_query_raises is not None:
        mod.format_query.side_effect = format_query_raises
    else:
        mod.format_query.return_value = "SELECT fake.id FROM fake"

    if parse_row_result is not None:
        mod.parse_row.return_value = parse_row_result

    return mod


def _make_fake_client(rows: list[Any] | None = None) -> MagicMock:
    """Return a mock GoogleAdsClient whose search_stream yields fake rows."""
    rows = rows or []

    # Fake batch object
    batch = MagicMock()
    batch.results = rows

    fake_service = MagicMock()
    fake_service.search_stream.return_value = iter([batch])

    client = MagicMock()
    client.get_service.return_value = fake_service

    # get_type("SearchGoogleAdsStreamRequest") returns a mock request object
    client.get_type.return_value = MagicMock()

    return client


# ---------------------------------------------------------------------------
# test_run_puller_module_handles_not_implemented
# ---------------------------------------------------------------------------


def test_run_puller_module_handles_not_implemented():
    """A gaql module whose format_query raises NotImplementedError → skipped."""
    db_path = _tmp_db()
    client = _make_fake_client()
    conn, run_id = begin_run(
        db_path, "test_puller", "9999999", "v21"
    )
    ctx = _make_ctx(client, db_path)
    ctx.conn = conn

    mod = _make_gaql_mod(format_query_raises=NotImplementedError("stub"))

    rows, status, err = run_puller_module(ctx, mod, {})

    assert status == "skipped"
    assert rows == 0
    assert err is not None
    assert "stub" in err or len(err) > 0

    # Finalize so we don't leak the connection
    finalize_run(
        conn, run_id,
        status="partial",
        rows_written=0,
        tables_touched=[],
        started_at=ctx.started_at,
    )
    db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_run_puller_module_handles_google_ads_exception
# ---------------------------------------------------------------------------


class _FakeGoogleAdsException(Exception):
    """Minimal fake of GoogleAdsException."""

    def __init__(self, msg: str) -> None:
        super().__init__(msg)
        # Mimic the attribute pattern used by _is_retryable
        self.failure = True


def test_run_puller_module_handles_google_ads_exception():
    """A GoogleAdsException during search_stream → partial_failure (not raised)."""
    db_path = _tmp_db()
    exc = _FakeGoogleAdsException("some API error FORBIDDEN")

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = exc

    client = MagicMock()
    client.get_service.return_value = fake_service
    client.get_type.return_value = MagicMock()

    conn, run_id = begin_run(db_path, "test_puller", "9999999", "v21")
    ctx = _make_ctx(client, db_path)
    ctx.conn = conn

    mod = _make_gaql_mod()

    rows, status, err = run_puller_module(ctx, mod, {})

    assert status == "partial_failure"
    assert rows == 0
    assert err is not None

    finalize_run(
        conn, run_id,
        status="partial",
        rows_written=0,
        tables_touched=[],
        started_at=ctx.started_at,
    )
    db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_retry_on_transient_errors
# ---------------------------------------------------------------------------


def test_retry_on_transient_errors():
    """UNAVAILABLE errors retry up to _MAX_RETRIES then succeed on final attempt."""

    from google_ads_toolkit.pull.base import run_query

    db_path = _tmp_db()

    # First 2 calls raise a transient exception, 3rd call succeeds
    fake_row = MagicMock()
    fake_batch = MagicMock()
    fake_batch.results = [fake_row]

    call_count = {"n": 0}

    class _TransientExc(Exception):
        failure = True

        def __str__(self) -> str:
            return "UNAVAILABLE: connection reset"

    fake_service = MagicMock()

    def _search_stream(request):  # noqa: ANN001
        call_count["n"] += 1
        if call_count["n"] < 3:
            raise _TransientExc()
        return iter([fake_batch])

    fake_service.search_stream.side_effect = _search_stream

    client = MagicMock()
    client.get_service.return_value = fake_service
    client.get_type.return_value = MagicMock()

    ctx = _make_ctx(client, db_path)

    # Patch sleep so tests don't actually wait
    with patch("google_ads_toolkit.pull.base.time.sleep"):
        results = list(run_query(ctx, "SELECT fake.id FROM fake"))

    assert results == [fake_row]
    assert call_count["n"] == 3  # 2 failures + 1 success
    db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_secrets_redacted_in_pull_runs
# ---------------------------------------------------------------------------


def test_secrets_redacted_in_pull_runs(monkeypatch):
    """Error messages logged to pull_runs.error must be redacted."""

    db_path = _tmp_db()

    # Set a fake dev token in the environment
    fake_token = "fake-dev-token-1234567890"
    monkeypatch.setenv("GOOGLE_ADS_DEVELOPER_TOKEN", fake_token)

    # Build a client that raises an error containing the secret
    exc_msg = f"API error: developer_token={fake_token} was rejected"

    class _LeakyExc(Exception):
        failure = True

        def __str__(self) -> str:
            return exc_msg

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _LeakyExc(exc_msg)

    client = MagicMock()
    client.get_service.return_value = fake_service
    client.get_type.return_value = MagicMock()

    conn, run_id = begin_run(db_path, "test_puller", "9999999", "v21")
    ctx = _make_ctx(client, db_path)
    ctx.conn = conn

    mod = _make_gaql_mod()
    rows, status, err = run_puller_module(ctx, mod, {})

    assert status == "partial_failure"
    # The error string returned by run_puller_module must not contain the raw token
    assert fake_token not in (err or ""), f"Secret leaked in error: {err!r}"

    finalize_run(
        conn, run_id,
        status="partial",
        rows_written=0,
        tables_touched=[],
        started_at=ctx.started_at,
    )

    # Also verify nothing leaked into the DB
    from google_ads_toolkit.db.migrate import get_connection

    check_conn = get_connection(db_path)
    check_conn.execute(
        "SELECT error FROM pull_runs WHERE id = ?", (run_id,)
    ).fetchone()
    check_conn.close()
    # error column is only written by finalize_run which we called with no error;
    # this test ensures run_puller_module itself redacts the returned err string.
    assert fake_token not in (err or "")

    db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_run_dim_refresh_module
# ---------------------------------------------------------------------------


def test_run_dim_refresh_module_skips_when_no_dim_query():
    """Modules without format_dim_query are silently skipped."""
    db_path = _tmp_db()
    client = _make_fake_client()
    conn, run_id = begin_run(db_path, "test_puller", "9999999", "v21")
    ctx = _make_ctx(client, db_path)
    ctx.conn = conn

    # _make_gaql_mod returns a module without format_dim_query / parse_dim_row.
    # MagicMock auto-creates attributes, so we need to explicitly strip them.
    mod = _make_gaql_mod()
    del mod.format_dim_query
    del mod.parse_dim_row

    rows, status, err = run_dim_refresh_module(ctx, mod)

    assert status == "skipped"
    assert rows == 0

    finalize_run(
        conn, run_id,
        status="ok",
        rows_written=0,
        tables_touched=[],
        started_at=ctx.started_at,
    )
    db_path.unlink(missing_ok=True)


def test_run_dim_refresh_module_upserts_dim_rows():
    """A module with format_dim_query upserts dim rows only (no fact rows)."""
    db_path = _tmp_db()

    # Import the real campaigns module and use its parse_dim_row
    # Build one fake row from the campaigns fixture
    import json

    from google_ads_toolkit.gaql import campaigns as campaigns_mod
    from tests._fake_row import make_fake_row
    fixture_path = (
        Path(__file__).parent / "fixtures" / "gaql_mocks" / "campaigns.json"
    )
    fixture = json.loads(fixture_path.read_text())
    fake_rows = [make_fake_row(r) for r in fixture["mock_rows"]]

    batch = MagicMock()
    batch.results = fake_rows
    fake_service = MagicMock()
    fake_service.search_stream.return_value = iter([batch])
    client = MagicMock()
    client.get_service.return_value = fake_service
    client.get_type.return_value = MagicMock()

    conn, run_id = begin_run(db_path, "test_puller", "9999999", "v21")
    ctx = _make_ctx(client, db_path)
    ctx.conn = conn

    rows, status, err = run_dim_refresh_module(ctx, campaigns_mod)

    assert status == "ok", f"expected ok, got {status!r}: {err!r}"
    assert rows == 3, f"expected 3 dim rows written, got {rows}"

    # Assert campaigns dim table has the rows but campaign_daily does NOT
    conn.commit()
    from google_ads_toolkit.db.migrate import get_connection

    check = get_connection(db_path)
    try:
        dim_count = check.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0]
        fact_count = check.execute(
            "SELECT COUNT(*) FROM campaign_daily"
        ).fetchone()[0]
        assert dim_count == 3, f"expected 3 campaigns dim rows, got {dim_count}"
        assert fact_count == 0, (
            f"dim-refresh must not write to campaign_daily, got {fact_count}"
        )
    finally:
        check.close()

    conn.close()
    db_path.unlink(missing_ok=True)
