"""Tests for write/shared_sets.py -- SharedSetWriter.

All tests use in-memory SQLite (apply_schema) and MagicMock clients.
Never hit the real Google Ads API.
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import jsonschema
import pytest

from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.write.shared_sets import SharedSetWriter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tmp_db() -> sqlite3.Connection:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    p = Path(tmp.name)
    apply_schema(p)
    conn = sqlite3.connect(p)
    return conn


def _make_client(
    *,
    mutate_shared_sets_side_effect=None,
    mutate_campaign_shared_sets_side_effect=None,
    mutate_shared_criteria_side_effect=None,
) -> MagicMock:
    client = MagicMock()
    client.get_type.return_value = MagicMock()

    svc = MagicMock()

    # SharedSet service
    if mutate_shared_sets_side_effect is not None:
        svc.mutate_shared_sets.side_effect = mutate_shared_sets_side_effect
    else:
        resp = MagicMock()
        resp.partial_failure_error = MagicMock()
        resp.partial_failure_error.code = 0
        r = MagicMock()
        r.resource_name = "customers/123/sharedSets/999"
        resp.results = [r]
        svc.mutate_shared_sets.return_value = resp

    # CampaignSharedSet service
    if mutate_campaign_shared_sets_side_effect is not None:
        svc.mutate_campaign_shared_sets.side_effect = (
            mutate_campaign_shared_sets_side_effect
        )
    else:
        resp_css = MagicMock()
        resp_css.partial_failure_error = MagicMock()
        resp_css.partial_failure_error.code = 0
        r_css = MagicMock()
        r_css.resource_name = "customers/123/campaignSharedSets/456~999"
        resp_css.results = [r_css]
        svc.mutate_campaign_shared_sets.return_value = resp_css

    # SharedCriteria service (for initial_criteria seeding)
    if mutate_shared_criteria_side_effect is not None:
        svc.mutate_shared_criteria.side_effect = mutate_shared_criteria_side_effect
    else:
        resp_sc = MagicMock()
        resp_sc.partial_failure_error = MagicMock()
        resp_sc.partial_failure_error.code = 0
        r_sc = MagicMock()
        r_sc.resource_name = "customers/123/sharedCriteria/999~111"
        resp_sc.results = [r_sc]
        svc.mutate_shared_criteria.return_value = resp_sc

    svc.shared_set_path.return_value = "customers/123/sharedSets/999"
    svc.campaign_path.return_value = "customers/123/campaigns/456"
    svc.campaign_shared_set_path.return_value = (
        "customers/123/campaignSharedSets/456~999"
    )

    client.get_service.return_value = svc
    # SDK v30: enums are exposed directly on ``client.enums.<EnumName>``
    # (no inner ``.EnumName`` hop).
    client.enums.SharedSetTypeEnum.NEGATIVE_KEYWORDS = 1
    client.enums.KeywordMatchTypeEnum.EXACT = 1

    return client


def _create_spec(with_criteria: bool = False) -> dict:
    spec: dict = {
        "writer": "shared_sets",
        "action": "create",
        "name": "Search -- shared negatives",
        "type": "NEGATIVE_KEYWORDS",
    }
    if with_criteria:
        spec["initial_criteria"] = [{"text": "plaintiff", "match_type": "EXACT"}]
    return spec


def _update_spec() -> dict:
    return {
        "writer": "shared_sets",
        "action": "update",
        "shared_set_id": "9876543210",
        "name": "Search -- renamed",
    }


def _attach_spec() -> dict:
    return {
        "writer": "shared_sets",
        "action": "attach",
        "shared_set_id": "9876543210",
        "attach_to_campaigns": ["1234567890", "1234567891"],
    }


def _detach_spec() -> dict:
    return {
        "writer": "shared_sets",
        "action": "detach",
        "shared_set_id": "9876543210",
        "attach_to_campaigns": ["1234567890"],
    }


# ---------------------------------------------------------------------------
# test_no_mutate_without_apply
# ---------------------------------------------------------------------------


def test_no_mutate_without_apply_create():
    """Dry-run must only call mutate_shared_sets with validate_only=True, not for real."""
    client = _make_client()
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_create_spec(),
    )
    result = writer.run(conn, apply=False)

    svc = client.get_service.return_value
    # Only the validate_only call should have happened.
    assert svc.mutate_shared_sets.call_count == 1
    # SDK v30: validate_only lives on the request message, not as a kwarg.
    call_kwargs = svc.mutate_shared_sets.call_args.kwargs
    req = call_kwargs.get("request")
    validate_only = call_kwargs.get("validate_only", False)
    if req is not None:
        validate_only = bool(getattr(req, "validate_only", False))
    assert validate_only is True
    assert result.status == "dry_run"

    row = conn.execute(
        "SELECT apply_status FROM mutation_plans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row[0] == "dry_run"
    conn.close()


def test_no_mutate_without_apply_attach():
    """Dry-run for attach must only call mutate_campaign_shared_sets with validate_only=True."""
    client = _make_client()
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_attach_spec(),
    )
    result = writer.run(conn, apply=False)

    svc = client.get_service.return_value
    assert svc.mutate_campaign_shared_sets.call_count == 1
    # SDK v30: validate_only lives on the request message, not as a kwarg.
    call_kwargs = svc.mutate_campaign_shared_sets.call_args.kwargs
    req = call_kwargs.get("request")
    validate_only = call_kwargs.get("validate_only", False)
    if req is not None:
        validate_only = bool(getattr(req, "validate_only", False))
    assert validate_only is True
    assert result.status == "dry_run"
    conn.close()


# ---------------------------------------------------------------------------
# test_apply_calls_mutate
# ---------------------------------------------------------------------------


def test_apply_calls_mutate_create():
    """--apply for create must call mutate_shared_sets and record applied status."""
    client = _make_client()
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_create_spec(),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    # validate_only call + real apply call = 2 total.
    assert svc.mutate_shared_sets.call_count == 2
    assert result.status == "applied"
    assert len(result.mutated_resource_names) > 0

    row = conn.execute(
        "SELECT applied, apply_status, mutated_resource_names FROM mutation_plans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row[0] == 1
    assert row[1] == "applied"
    conn.close()


def test_apply_create_seeds_initial_criteria():
    """When initial_criteria is set, execute_mutate must call mutate_shared_criteria."""
    client = _make_client()
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_create_spec(with_criteria=True),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    # mutate_shared_sets: validate_only + real apply = 2.
    assert svc.mutate_shared_sets.call_count == 2
    # mutate_shared_criteria called once for the initial_criteria seeding.
    assert svc.mutate_shared_criteria.call_count >= 1
    assert result.status == "applied"
    conn.close()


def test_apply_calls_mutate_attach():
    """--apply for attach must call mutate_campaign_shared_sets twice (validate + apply)."""
    client = _make_client()
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_attach_spec(),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    assert svc.mutate_campaign_shared_sets.call_count == 2
    assert result.status == "applied"
    conn.close()


def test_apply_calls_mutate_detach():
    """--apply for detach must call mutate_campaign_shared_sets twice (validate + apply)."""
    client = _make_client()
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_detach_spec(),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    assert svc.mutate_campaign_shared_sets.call_count == 2
    assert result.status == "applied"
    conn.close()


def test_apply_calls_mutate_update():
    """--apply for update must call mutate_shared_sets twice (validate + apply)."""
    client = _make_client()
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_update_spec(),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    assert svc.mutate_shared_sets.call_count == 2
    assert result.status == "applied"
    conn.close()


# ---------------------------------------------------------------------------
# test_validation_failure_blocks_apply
# ---------------------------------------------------------------------------


def test_validation_failure_blocks_apply():
    """A hard exception from validate_only must block apply and record validation_failed."""

    class _FakeGoogleAdsException(Exception):
        pass

    client = _make_client(
        mutate_shared_sets_side_effect=_FakeGoogleAdsException("AUTH_ERROR")
    )
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_create_spec(),
    )
    result = writer.run(conn, apply=True)

    # Status must be validation_failed; only 1 call (the validate_only=True one)
    svc = client.get_service.return_value
    assert svc.mutate_shared_sets.call_count == 1
    assert result.status == "validation_failed"
    assert len(result.validate_only_errors) > 0
    conn.close()


def test_validation_failure_blocks_apply_attach():
    """validate_only failure for attach must block the real mutate_campaign_shared_sets."""

    class _FakeGoogleAdsException(Exception):
        pass

    client = _make_client(
        mutate_campaign_shared_sets_side_effect=_FakeGoogleAdsException("FORBIDDEN")
    )
    conn = _tmp_db()

    writer = SharedSetWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_attach_spec(),
    )
    result = writer.run(conn, apply=True)

    svc = client.get_service.return_value
    # Called once (validate_only=True), never a second time (real apply blocked)
    assert svc.mutate_campaign_shared_sets.call_count == 1
    assert result.status == "validation_failed"
    conn.close()


# ---------------------------------------------------------------------------
# test_spec_schema_rejects_bad_input
# ---------------------------------------------------------------------------


def test_spec_schema_rejects_missing_action():
    """A spec without action must fail schema validation."""
    bad_spec = {
        "writer": "shared_sets",
        "name": "Something",
        # missing "action"
    }
    with pytest.raises(jsonschema.ValidationError):
        SharedSetWriter(
            client=MagicMock(),
            customer_id="1234567890",
            api_version="v21",
            spec=bad_spec,
        )


def test_spec_schema_rejects_invalid_action():
    """An unrecognized action must fail schema validation."""
    bad_spec = {
        "writer": "shared_sets",
        "action": "destroy",
    }
    with pytest.raises(jsonschema.ValidationError):
        SharedSetWriter(
            client=MagicMock(),
            customer_id="1234567890",
            api_version="v21",
            spec=bad_spec,
        )


def test_spec_schema_rejects_create_without_name():
    """action=create without name must fail schema validation."""
    bad_spec = {
        "writer": "shared_sets",
        "action": "create",
        "type": "NEGATIVE_KEYWORDS",
        # missing "name"
    }
    with pytest.raises(jsonschema.ValidationError):
        SharedSetWriter(
            client=MagicMock(),
            customer_id="1234567890",
            api_version="v21",
            spec=bad_spec,
        )


def test_spec_schema_rejects_wrong_writer():
    """writer field must be 'shared_sets'."""
    bad_spec = {
        "writer": "negatives",
        "action": "create",
        "name": "Test",
        "type": "NEGATIVE_KEYWORDS",
    }
    with pytest.raises(jsonschema.ValidationError):
        SharedSetWriter(
            client=MagicMock(),
            customer_id="1234567890",
            api_version="v21",
            spec=bad_spec,
        )
