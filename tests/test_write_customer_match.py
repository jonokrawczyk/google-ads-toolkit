"""Tests for write/customer_match.py — CustomerMatchCreateList and CustomerMatchUploadMembers.

PII invariant: raw emails/phones/names must never appear in stdout, plan_yaml,
or sqlite. Tests assert this directly.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.write.customer_match import (
    CustomerMatchCreateList,
    CustomerMatchUploadMembers,
    _parse_user_list_id,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

RAW_EMAIL = "steve@example.com"
RAW_PHONE = "415-555-0101"


def _fresh_db(tmp_path: Path) -> tuple[Path, sqlite3.Connection]:
    db_path = tmp_path / "ads.db"
    apply_schema(db_path)
    conn = sqlite3.connect(db_path)
    return db_path, conn


def _make_client(
    user_list_resource: str = "customers/123/userLists/9876",
) -> MagicMock:
    """Build a minimal MagicMock that satisfies customer_match.py's client usage."""
    client = MagicMock()

    # Enums
    client.enums.CustomerMatchUploadKeyTypeEnum.CONTACT_INFO = "CONTACT_INFO"
    client.enums.UserListCrmDataSourceTypeEnum.FIRST_PARTY = "FIRST_PARTY"
    client.enums.OfflineUserDataJobTypeEnum.CUSTOMER_MATCH_USER_LIST = "CUSTOMER_MATCH_USER_LIST"

    # get_type returns simple objects with the right shape
    def _get_type(name: str) -> MagicMock:
        obj = MagicMock()
        if name == "UserListOperation":
            ul = MagicMock()
            ul.crm_based_user_list = MagicMock()
            obj.create = ul
        elif name == "OfflineUserDataJob":
            obj.customer_match_user_list_metadata = MagicMock()
        elif name == "UserIdentifier":
            obj.address_info = MagicMock()
        return obj

    client.get_type.side_effect = _get_type

    # UserListService
    ul_svc = MagicMock()
    ul_result = MagicMock()
    ul_result.resource_name = user_list_resource
    ul_response = MagicMock()
    ul_response.results = [ul_result]
    ul_svc.mutate_user_lists.return_value = ul_response
    ul_svc.user_list_path.return_value = user_list_resource

    # OfflineUserDataJobService
    ouj_svc = MagicMock()
    create_job_resp = MagicMock()
    create_job_resp.resource_name = "customers/123/offlineUserDataJobs/555"
    ouj_svc.create_offline_user_data_job.return_value = create_job_resp
    ouj_svc.add_offline_user_data_job_operations.return_value = MagicMock()

    # LRO done on first poll
    lro = MagicMock()
    lro.done.return_value = True
    lro.exception.return_value = None
    ouj_svc.run_offline_user_data_job.return_value = lro

    # GoogleAdsService (for match rate re-query)
    ga_svc = MagicMock()
    ga_svc.search.return_value = []

    def _get_service(name: str) -> MagicMock:
        if name == "UserListService":
            return ul_svc
        if name == "OfflineUserDataJobService":
            return ouj_svc
        if name == "GoogleAdsService":
            return ga_svc
        return MagicMock()

    client.get_service.side_effect = _get_service
    return client


def _create_list_spec(**overrides: Any) -> dict:
    base = {
        "writer": "customer_match",
        "action": "create_list",
        "name": "Tier 1 — Priority accounts",
        "description": "Top 200",
        "upload_key_type": "CONTACT_INFO",
        "membership_life_span_days": 540,
        "data_source_type": "FIRST_PARTY",
    }
    base.update(overrides)
    return base


def _upload_spec(csv_path: str, **overrides: Any) -> dict:
    base = {
        "writer": "customer_match",
        "action": "upload_members",
        "user_list_id": "9876543210",
        "csv_path": csv_path,
        "key_columns": ["email", "phone", "first_name", "last_name"],
        "operation_type": "add",
        "batch_size": 10000,
    }
    base.update(overrides)
    return base


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------------------
# CustomerMatchCreateList tests
# ---------------------------------------------------------------------------


def test_no_mutate_without_apply_create_list(tmp_path: Path) -> None:
    """Dry-run must not call mutate_user_lists and must write a mutation_plans row."""
    _, conn = _fresh_db(tmp_path)
    client = _make_client()

    writer = CustomerMatchCreateList(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_create_list_spec(),
    )

    result = writer.run(conn, apply=False)
    conn.commit()

    ul_svc = client.get_service("UserListService")
    # SDK v30: validate_only lives on the request message, not as a kwarg.
    for call in ul_svc.mutate_user_lists.call_args_list:
        kwargs = call.kwargs if call.kwargs else {}
        req = kwargs.get("request")
        validate_only = kwargs.get("validate_only", False)
        if req is not None:
            validate_only = bool(getattr(req, "validate_only", False))
        assert validate_only is True, (
            "mutate_user_lists called without validate_only=True in dry-run mode"
        )

    assert result.status == "dry_run"

    row = conn.execute("SELECT apply_status FROM mutation_plans").fetchone()
    assert row is not None
    assert row[0] == "dry_run"
    conn.close()


def test_create_list_apply_calls_mutate(tmp_path: Path) -> None:
    """With apply=True, mutate_user_lists is called and user_lists row is upserted."""
    _, conn = _fresh_db(tmp_path)
    client = _make_client(user_list_resource="customers/123/userLists/9876")

    writer = CustomerMatchCreateList(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_create_list_spec(),
    )

    result = writer.run(conn, apply=True)
    conn.commit()

    ul_svc = client.get_service("UserListService")
    # Called twice: once for validate_only=True, once for the real apply.
    # SDK v30: validate_only lives on the request message, not as a kwarg.
    def _is_apply(call) -> bool:
        kwargs = call.kwargs if call.kwargs else {}
        req = kwargs.get("request")
        validate_only = kwargs.get("validate_only", False)
        if req is not None:
            validate_only = bool(getattr(req, "validate_only", False))
        return not validate_only

    apply_calls = [c for c in ul_svc.mutate_user_lists.call_args_list if _is_apply(c)]
    assert len(apply_calls) == 1, f"Expected exactly one apply call, got: {apply_calls}"

    assert result.status == "applied"
    assert "customers/123/userLists/9876" in result.mutated_resource_names

    # user_lists row upserted
    row = conn.execute("SELECT user_list_id FROM user_lists").fetchone()
    assert row is not None
    assert row[0] == "9876"

    conn.close()


def test_parse_user_list_id() -> None:
    assert _parse_user_list_id("customers/123/userLists/9876") == "9876"
    assert _parse_user_list_id("customers/123/userLists/1") == "1"


# ---------------------------------------------------------------------------
# CustomerMatchUploadMembers tests
# ---------------------------------------------------------------------------


def _make_csv_rows(n: int = 3) -> list[dict]:
    rows = []
    for i in range(n):
        rows.append(
            {
                "email": f"user{i}@example.com",
                "phone": f"415-555-010{i}",
                "first_name": f"First{i}",
                "last_name": f"Last{i}",
            }
        )
    return rows


def test_upload_members_hashes_csv(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """Dry-run must hash rows, return counts only, and never expose raw emails."""
    _, conn = _fresh_db(tmp_path)
    client = _make_client()

    csv_file = tmp_path / "tier1.csv"
    raw_rows = _make_csv_rows(3)
    _write_csv(csv_file, raw_rows)

    spec = _upload_spec(csv_path="tier1.csv")

    writer = CustomerMatchUploadMembers(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=spec,
        warehouse_dir=tmp_path,
    )

    result = writer.run(conn, apply=False)
    conn.commit()

    # to_plan_dict contains counts, not raw values
    plan_dict = writer.to_plan_dict()
    assert "identifier_counts" in plan_dict
    assert plan_dict["row_count"] == 3
    assert "email" in plan_dict["identifier_counts"]

    # No raw email in plan_yaml
    for raw_row in raw_rows:
        assert raw_row["email"] not in result.plan_yaml, (
            f"Raw email {raw_row['email']} found in plan_yaml"
        )

    # No raw email in stdout
    captured = capsys.readouterr()
    for raw_row in raw_rows:
        assert raw_row["email"] not in captured.out, (
            f"Raw email {raw_row['email']} found in stdout"
        )

    # mutation_plans row written
    row = conn.execute("SELECT apply_status FROM mutation_plans").fetchone()
    assert row is not None
    assert row[0] == "dry_run"

    conn.close()


def test_no_mutate_without_apply_upload_members(tmp_path: Path) -> None:
    """Dry-run must not call OfflineUserDataJobService.create_offline_user_data_job."""
    _, conn = _fresh_db(tmp_path)
    client = _make_client()

    csv_file = tmp_path / "tier1.csv"
    _write_csv(csv_file, _make_csv_rows(2))

    spec = _upload_spec(csv_path="tier1.csv")

    writer = CustomerMatchUploadMembers(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=spec,
        warehouse_dir=tmp_path,
    )

    result = writer.run(conn, apply=False)
    conn.commit()

    ouj_svc = client.get_service("OfflineUserDataJobService")
    ouj_svc.create_offline_user_data_job.assert_not_called()

    assert result.status == "dry_run"
    conn.close()


def test_upload_members_apply_pipeline(tmp_path: Path) -> None:
    """With apply=True, batching is correct and OfflineUserDataJobService is called."""
    _, conn = _fresh_db(tmp_path)
    client = _make_client()

    # 25k rows — expect 3 batches at batch_size=10000
    n_rows = 25000
    csv_file = tmp_path / "big.csv"
    rows = [
        {
            "email": f"u{i}@example.com",
            "phone": "",
            "first_name": f"F{i}",
            "last_name": f"L{i}",
        }
        for i in range(n_rows)
    ]
    _write_csv(csv_file, rows)

    spec = _upload_spec(csv_path="big.csv", batch_size=10000)

    writer = CustomerMatchUploadMembers(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=spec,
        warehouse_dir=tmp_path,
    )

    result = writer.run(conn, apply=True)
    conn.commit()

    ouj_svc = client.get_service("OfflineUserDataJobService")
    ouj_svc.create_offline_user_data_job.assert_called_once()
    ouj_svc.run_offline_user_data_job.assert_called_once()

    # 3 batches: 10k + 10k + 5k
    assert ouj_svc.add_offline_user_data_job_operations.call_count == 3

    assert result.status == "applied"
    conn.close()


def test_upload_members_poll_timeout(tmp_path: Path) -> None:
    """LRO that never completes should produce status='applied_with_errors' with poll_timeout."""
    _, conn = _fresh_db(tmp_path)
    client = _make_client()

    # Override: LRO never done
    ouj_svc = client.get_service("OfflineUserDataJobService")
    lro = MagicMock()
    lro.done.return_value = False
    lro.exception.return_value = None
    ouj_svc.run_offline_user_data_job.return_value = lro

    csv_file = tmp_path / "t.csv"
    _write_csv(csv_file, _make_csv_rows(2))

    spec = _upload_spec(csv_path="t.csv")

    writer = CustomerMatchUploadMembers(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=spec,
        warehouse_dir=tmp_path,
    )

    with patch("time.sleep"):  # don't actually sleep in tests
        result = writer.run(conn, apply=True)

    conn.commit()

    assert result.status == "applied_with_errors"
    # apply_errors should contain 'poll_timeout'
    assert any("poll_timeout" in e for e in result.apply_errors), result.apply_errors

    row = conn.execute("SELECT apply_errors FROM mutation_plans").fetchone()
    assert row is not None
    errors_json = row[0]
    assert "poll_timeout" in errors_json

    conn.close()


def test_spec_schema_rejects_bad_input() -> None:
    """Missing required fields should raise jsonschema.ValidationError."""
    import jsonschema

    with pytest.raises(jsonschema.ValidationError):
        CustomerMatchCreateList(
            client=MagicMock(),
            customer_id="123",
            api_version="v21",
            spec={"writer": "customer_match", "action": "create_list"},  # missing 'name'
        )


def test_spec_schema_rejects_bad_upload_spec() -> None:
    """upload_members spec missing user_list_id should fail validation."""
    import jsonschema

    with pytest.raises(jsonschema.ValidationError):
        CustomerMatchUploadMembers(
            client=MagicMock(),
            customer_id="123",
            api_version="v21",
            spec={
                "writer": "customer_match",
                "action": "upload_members",
                "csv_path": "foo.csv",
                "key_columns": ["email"],
                # missing user_list_id
            },
            warehouse_dir=Path("/tmp"),
        )


def test_no_raw_pii_in_plan_yaml(tmp_path: Path) -> None:
    """Seed a CSV with a known email, run dry-run, confirm it's absent from plan_yaml in DB."""
    _, conn = _fresh_db(tmp_path)
    client = _make_client()

    csv_file = tmp_path / "pii.csv"
    _write_csv(
        csv_file,
        [{"email": RAW_EMAIL, "phone": RAW_PHONE, "first_name": "Steve", "last_name": "Test"}],
    )

    spec = _upload_spec(csv_path="pii.csv")

    writer = CustomerMatchUploadMembers(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=spec,
        warehouse_dir=tmp_path,
    )

    writer.run(conn, apply=False)
    conn.commit()

    row = conn.execute("SELECT plan_yaml FROM mutation_plans").fetchone()
    assert row is not None
    plan_yaml_stored = row[0]

    assert RAW_EMAIL not in plan_yaml_stored, (
        f"Raw email '{RAW_EMAIL}' found in stored plan_yaml"
    )
    assert RAW_PHONE not in plan_yaml_stored, (
        f"Raw phone '{RAW_PHONE}' found in stored plan_yaml"
    )
    assert "Steve" not in plan_yaml_stored, "Raw first_name found in stored plan_yaml"

    conn.close()
