"""Tests for write/offline_conversions.py -- OfflineConversionsWriter.

All tests use in-memory SQLite (apply_schema) and MagicMock clients.
Never hit the real Google Ads API.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest

from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.write.offline_conversions import OfflineConversionsWriter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CUSTOMER_ID = "1234567890"
_ACTION_ID = "9876543210"

_VALID_ROW: dict[str, str] = {
    "gclid": "Cj0KCQiA_secret_abc123_longer",
    "wbraid": "",
    "gbraid": "",
    "conversion_action_id": _ACTION_ID,
    "conversion_date_time": "2026-04-14 10:00:00+00:00",
    "conversion_value": "99.99",
    "currency_code": "USD",
}


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _tmp_db_conn(tmp_path: Path) -> sqlite3.Connection:
    db_path = tmp_path / "ads.db"
    apply_schema(db_path)
    return sqlite3.connect(db_path)


def _make_cfg(tmp_path: Path) -> MagicMock:
    """Return a ToolkitConfig-like mock with warehouse_dir pointing at tmp_path."""
    cfg = MagicMock()
    cfg.warehouse_dir = tmp_path
    cfg.db_path = tmp_path / "ads.db"
    return cfg


def _clean_upload_response(results: list[MagicMock] | None = None) -> MagicMock:
    """Build a clean upload response with no partial failures."""
    response = MagicMock()
    pfe = MagicMock()
    pfe.code = 0
    response.partial_failure_error = pfe
    response.results = results or []
    return response


def _make_result(gclid: str = "Cj0KCQiA_secret_abc123_longer") -> MagicMock:
    r = MagicMock()
    r.gclid = gclid
    r.wbraid = ""
    r.gbraid = ""
    return r


def _make_client(upload_response: MagicMock | None = None) -> MagicMock:
    """Build a minimal mock GoogleAdsClient with a ConversionUploadService stub.

    build_operations() returns raw dicts now, so get_type is only called inside
    _build_click_conversion (once per row). A plain MagicMock handles that fine.
    """
    client = MagicMock()
    # get_type returns a fresh MagicMock each call -- attribute assignment just works.
    # SDK v30 writers build a request object per call, so the mock must hand back
    # a *new* object on each get_type() call, otherwise earlier requests get
    # their validate_only / partial_failure flags overwritten.
    client.get_type.side_effect = lambda _name: MagicMock()

    svc = MagicMock()
    if upload_response is None:
        upload_response = _clean_upload_response()
    svc.upload_click_conversions.return_value = upload_response
    client.get_service.return_value = svc

    # enums -- SDK v30: ``client.enums.<EnumName>`` is already the enum class,
    # no inner ``.EnumName`` hop.
    client.enums.ConversionEnvironmentEnum.WEB = "WEB"

    return client


def _make_writer(
    tmp_path: Path,
    rows: list[dict[str, str]],
    spec_overrides: dict | None = None,
    upload_response: MagicMock | None = None,
    db_conn: sqlite3.Connection | None = None,
) -> tuple[OfflineConversionsWriter, sqlite3.Connection]:
    csv_file = tmp_path / "sources" / "conversions.csv"
    csv_file.parent.mkdir(parents=True, exist_ok=True)
    _write_csv(csv_file, rows)

    cfg = _make_cfg(tmp_path)
    conn = db_conn or _tmp_db_conn(tmp_path)

    spec: dict = {
        "csv_path": "sources/conversions.csv",
        "default_conversion_action_id": _ACTION_ID,
        "currency_code": "USD",
    }
    if spec_overrides:
        spec.update(spec_overrides)

    client = _make_client(upload_response)

    writer = OfflineConversionsWriter(
        client=client,
        customer_id=_CUSTOMER_ID,
        api_version="v21",
        spec=spec,
        cfg=cfg,
        db_conn_for_dedupe=conn,
    )
    return writer, conn


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_no_mutate_without_apply(tmp_path: Path) -> None:
    """Dry-run: execute_mutate (validate_only=False) must not be called.

    The validate_only pass IS a real call (validate_only=True). The test
    asserts that no call was made with validate_only=False.
    """
    rows = [
        {**_VALID_ROW},
        {**_VALID_ROW, "conversion_value": "50.00"},
        {**_VALID_ROW, "conversion_value": "25.00"},
    ]
    writer, conn = _make_writer(tmp_path, rows)
    result = writer.run(conn, apply=False)

    svc = writer.client.get_service.return_value
    calls = svc.upload_click_conversions.call_args_list

    # validate_only=True pass happens; no apply pass.
    # SDK v30: validate_only lives on the request message, not as a kwarg.
    assert len(calls) == 1
    kwargs = calls[0].kwargs if calls[0].kwargs else {}
    req = kwargs.get("request")
    validate_only = kwargs.get("validate_only", False)
    if req is not None:
        validate_only = bool(getattr(req, "validate_only", False))
    assert validate_only is True

    assert result.status == "dry_run"

    plan_row = conn.execute(
        "SELECT apply_status FROM mutation_plans WHERE writer = 'offline_conversions'"
    ).fetchone()
    assert plan_row is not None
    assert plan_row[0] == "dry_run"
    conn.close()


def test_apply_calls_mutate(tmp_path: Path) -> None:
    """With apply=True, upload_click_conversions is called with validate_only=False."""
    rows = [
        {**_VALID_ROW},
        {**_VALID_ROW, "conversion_value": "50.00"},
        {**_VALID_ROW, "conversion_value": "25.00"},
    ]
    results = [_make_result() for _ in rows]
    upload_response = _clean_upload_response(results)
    writer, conn = _make_writer(tmp_path, rows, upload_response=upload_response)
    result = writer.run(conn, apply=True)

    svc = writer.client.get_service.return_value
    calls = svc.upload_click_conversions.call_args_list
    # validate_only=True (dry-run pass) + validate_only=False (apply pass)
    assert len(calls) == 2, f"Expected 2 calls, got {len(calls)}"

    # SDK v30: validate_only / partial_failure live on the request message.
    def _flags(call) -> tuple[bool, bool]:
        kwargs = call.kwargs if call.kwargs else {}
        req = kwargs.get("request")
        vo = kwargs.get("validate_only", False)
        pf = kwargs.get("partial_failure", False)
        if req is not None:
            vo = bool(getattr(req, "validate_only", False))
            pf = bool(getattr(req, "partial_failure", False))
        return vo, pf

    # First call: validate_only pass
    vo, pf = _flags(calls[0])
    assert vo is True
    assert pf is True

    # Second call: apply pass
    vo, pf = _flags(calls[1])
    assert vo is False
    assert pf is True

    # Surface the underlying exception if apply failed
    if result.status != "applied":
        row = conn.execute("SELECT apply_errors FROM mutation_plans ORDER BY id DESC LIMIT 1").fetchone()
        pytest.fail(f"Expected 'applied', got {result.status!r}. apply_errors={row}")

    conn.close()


def test_partial_failure_surfaces_errors(tmp_path: Path) -> None:
    """Partial failure on apply: status='applied_with_errors', errors contain redacted prefix."""
    rows = [{**_VALID_ROW}]

    with patch(
        "google_ads_toolkit.write.offline_conversions._extract_partial_failure_errors",
        # First call is validate_only (returns clean), second is execute_mutate (has error)
        side_effect=[[], ["CLICK_NOT_FOUND for gclid Cj0KCQiA_secret_abc123_longer row 2"]],
    ):
        upload_response = _clean_upload_response([_make_result()])
        writer, conn = _make_writer(tmp_path, rows, upload_response=upload_response)
        result = writer.run(conn, apply=True)

    assert result.status == "applied_with_errors"
    assert result.apply_errors
    # The full gclid must not appear verbatim in error messages
    full_gclid = "Cj0KCQiA_secret_abc123_longer"
    for err_msg in result.apply_errors:
        assert full_gclid not in err_msg, f"raw gclid leaked into error: {err_msg}"
    conn.close()


def test_validate_only_rejects_bad_rows(tmp_path: Path) -> None:
    """When validate_only returns errors, status is 'validation_failed'."""
    rows = [{**_VALID_ROW}]

    with patch(
        "google_ads_toolkit.write.offline_conversions._extract_partial_failure_errors",
        return_value=["INVALID_CONVERSION_ACTION for gclid Cj0KCQiA_secret"],
    ):
        writer, conn = _make_writer(tmp_path, rows)
        result = writer.run(conn, apply=False)

    assert result.status == "validation_failed"
    conn.close()


def test_plan_yaml_contains_no_gclids(tmp_path: Path) -> None:
    """plan_yaml written to mutation_plans must not contain the raw gclid."""
    secret_gclid = "Cj0KCQiA_secret_abc123_longer"
    rows = [{**_VALID_ROW, "gclid": secret_gclid}]
    writer, conn = _make_writer(tmp_path, rows)
    writer.run(conn, apply=False)

    plan_row = conn.execute(
        "SELECT plan_yaml FROM mutation_plans WHERE writer = 'offline_conversions'"
    ).fetchone()
    assert plan_row is not None
    plan_yaml = plan_row[0]
    assert secret_gclid not in plan_yaml, f"raw gclid found in plan_yaml: {plan_yaml}"
    conn.close()


def test_csv_validation_rejects_missing_click_id(tmp_path: Path) -> None:
    """Rows with no gclid/wbraid/gbraid are counted in rows_skipped_invalid."""
    bad_row = {
        "gclid": "",
        "wbraid": "",
        "gbraid": "",
        "conversion_action_id": _ACTION_ID,
        "conversion_date_time": "2026-04-14 10:00:00+00:00",
        "conversion_value": "10.00",
        "currency_code": "USD",
    }
    rows = [bad_row, {**_VALID_ROW}]
    writer, conn = _make_writer(tmp_path, rows)

    plan_dict = writer.to_plan_dict()
    assert plan_dict["rows_skipped_invalid"] >= 1
    assert plan_dict["row_count"] == 1  # only the valid row
    conn.close()


def test_dedupe_skips_prior_gclids(tmp_path: Path) -> None:
    """Rows whose gclid prefix matches a prior applied plan are skipped."""
    secret_gclid = "Cj0KCQiA_secret_abc123_longer"
    prior_prefix = secret_gclid[:4] + "..."  # "Cj0K..."

    # Seed a prior applied mutation_plans row with that prefix in resource names
    conn = _tmp_db_conn(tmp_path)
    conn.execute(
        """
        INSERT INTO mutation_plans (
            created_at, writer, customer_id, plan_yaml, plan_hash,
            validate_only_status, applied, apply_status, api_version, operator,
            mutated_resource_names
        ) VALUES (
            '2026-04-13T00:00:00Z', 'offline_conversions', ?, 'yaml', 'hash',
            'passed', 1, 'applied', 'v21', 'cli', ?
        )
        """,
        (_CUSTOMER_ID, json.dumps([f"conversion:{prior_prefix}"])),
    )
    conn.commit()

    rows = [{**_VALID_ROW, "gclid": secret_gclid}]
    spec = {
        "csv_path": "sources/conversions.csv",
        "default_conversion_action_id": _ACTION_ID,
        "currency_code": "USD",
        "dedupe": {"check_mutation_plans": True},
    }
    writer, _ = _make_writer(tmp_path, rows, spec_overrides=spec, db_conn=conn)

    plan_dict = writer.to_plan_dict()
    # The deduped row should be skipped
    assert plan_dict["row_count"] == 0
    assert plan_dict["rows_skipped_invalid"] >= 1
    conn.close()


def test_dedupe_does_not_bleed_across_customers(tmp_path: Path) -> None:
    """Prior prefixes from a different customer_id must not cause false-positive dedupe skips."""
    secret_gclid = "Cj0KCQiA_secret_abc123_longer"
    prior_prefix = secret_gclid[:4] + "..."  # "Cj0K..."
    other_customer_id = "9999999999"

    # Seed a prior applied plan for a DIFFERENT customer with the same prefix
    conn = _tmp_db_conn(tmp_path)
    conn.execute(
        """
        INSERT INTO mutation_plans (
            created_at, writer, customer_id, plan_yaml, plan_hash,
            validate_only_status, applied, apply_status, api_version, operator,
            mutated_resource_names
        ) VALUES (
            '2026-04-13T00:00:00Z', 'offline_conversions', ?, 'yaml', 'hash',
            'passed', 1, 'applied', 'v21', 'cli', ?
        )
        """,
        (other_customer_id, json.dumps([f"conversion:{prior_prefix}"])),
    )
    conn.commit()

    rows = [{**_VALID_ROW, "gclid": secret_gclid}]
    spec = {
        "csv_path": "sources/conversions.csv",
        "default_conversion_action_id": _ACTION_ID,
        "currency_code": "USD",
        "dedupe": {"check_mutation_plans": True},
    }
    # Writer uses _CUSTOMER_ID, which differs from other_customer_id
    writer, _ = _make_writer(tmp_path, rows, spec_overrides=spec, db_conn=conn)

    plan_dict = writer.to_plan_dict()
    # The row must NOT be dedupe-skipped — the prior prefix belongs to a different account
    assert plan_dict["row_count"] == 1, (
        "Row was incorrectly skipped due to prefix bleed from another customer"
    )
    conn.close()


def test_spec_schema_rejects_bad_input() -> None:
    """Missing csv_path raises a jsonschema ValidationError."""
    bad_spec = {"writer": "offline_conversions"}  # missing csv_path
    with pytest.raises(jsonschema.ValidationError):
        from google_ads_toolkit.write.offline_conversions import _validate_spec

        _validate_spec(bad_spec)


def test_multiple_click_ids_in_row_rejected(tmp_path: Path) -> None:
    """Rows with more than one click identifier are skipped as invalid."""
    ambiguous_row = {
        "gclid": "Cj0KCQiA_secret_abc123_longer",
        "wbraid": "wbraid_val_long_enough",
        "gbraid": "",
        "conversion_action_id": _ACTION_ID,
        "conversion_date_time": "2026-04-14 10:00:00+00:00",
        "conversion_value": "10.00",
        "currency_code": "USD",
    }
    rows = [ambiguous_row]
    writer, conn = _make_writer(tmp_path, rows)
    plan_dict = writer.to_plan_dict()
    assert plan_dict["row_count"] == 0
    assert plan_dict["rows_skipped_invalid"] == 1
    conn.close()
