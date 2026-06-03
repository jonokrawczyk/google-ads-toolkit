"""Tests for pull/account_meta.py."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from tests._fake_row import make_fake_row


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


def _build_account_client(account_rows: list[Any]) -> MagicMock:
    """Fake client that returns account rows for the customer resource query."""

    def _search_stream(request: Any) -> Any:
        batch = MagicMock()
        batch.results = account_rows
        return iter([batch])

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream

    client = MagicMock()
    client.get_service.return_value = fake_service
    client.get_type.return_value = MagicMock()
    return client


# ---------------------------------------------------------------------------
# test_account_meta_pulls_accounts
# ---------------------------------------------------------------------------


def test_account_meta_pulls_accounts():
    """account_meta.run() inserts one accounts row and returns status ok."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    fake_row = make_fake_row({
        "customer": {
            "id": "9999999",
            "descriptive_name": "Acme Corp",
            "currency_code": "CAD",
            "time_zone": "America/Toronto",
            "auto_tagging_enabled": True,
            "test_account": False,
            "manager": False,
        }
    })
    fake_client = _build_account_client([fake_row])

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.account_meta import run

        summary = run(cfg)

    assert summary.status == "ok", f"Expected ok, got {summary.status!r}: {summary.error}"
    assert summary.rows_by_module.get("accounts") == 1, (
        f"Expected 1 account row, got {summary.rows_by_module}"
    )

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT descriptive_name, currency_code FROM accounts WHERE customer_id = '9999999'"
        ).fetchone()
        assert row is not None, "Expected an accounts row in DB"
        assert row["descriptive_name"] == "Acme Corp"
        assert row["currency_code"] == "CAD"
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_account_meta_handles_google_ads_exception
# ---------------------------------------------------------------------------


def test_account_meta_handles_google_ads_exception():
    """A GoogleAdsException-shaped error → summary.status != 'ok', no crash."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    class _FakeGAE(Exception):
        failure = True

        def __str__(self) -> str:
            return "PERMISSION_DENIED: not authorized"

    def _search_stream(request: Any) -> Any:
        raise _FakeGAE("account query denied")

    fake_service = MagicMock()
    fake_service.search_stream.side_effect = _search_stream
    fake_client = MagicMock()
    fake_client.get_service.return_value = fake_service
    fake_client.get_type.return_value = MagicMock()

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.account_meta import run

        summary = run(cfg)

    assert summary.status in ("partial", "failed"), (
        f"Expected partial or failed, got {summary.status!r}"
    )

    # pull_runs row must still be written
    conn = get_connection(db_path)
    try:
        pr = conn.execute(
            "SELECT status FROM pull_runs WHERE puller='account_meta' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert pr is not None, "Expected a pull_runs row even on failure"
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# test_account_meta_logs_distinct_puller_name
# ---------------------------------------------------------------------------


def test_account_meta_logs_distinct_puller_name():
    """pull_runs.puller is 'account_meta', not 'daily_snapshot'."""
    db_path = _tmp_db()
    cfg = _make_fake_cfg(db_path)

    fake_row = make_fake_row({
        "customer": {
            "id": "9999999",
            "descriptive_name": "Test Account",
            "currency_code": "USD",
            "time_zone": "America/New_York",
            "auto_tagging_enabled": False,
            "test_account": False,
            "manager": False,
        }
    })
    fake_client = _build_account_client([fake_row])

    with patch("google_ads_toolkit.client.build_client", return_value=fake_client):
        from google_ads_toolkit.pull.account_meta import run

        run(cfg)

    conn = get_connection(db_path)
    try:
        pr = conn.execute(
            "SELECT puller FROM pull_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert pr is not None, "Expected a pull_runs row"
        assert pr["puller"] == "account_meta", (
            f"Expected puller='account_meta', got {pr['puller']!r}"
        )
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)
