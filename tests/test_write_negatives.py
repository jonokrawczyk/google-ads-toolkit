"""Tests for write/negatives.py -- NegativesWriter.

All tests use in-memory SQLite (apply_schema) and MagicMock clients.
Never hit the real Google Ads API.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import jsonschema
import pytest

from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.write.negatives import NegativesWriter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tmp_db() -> sqlite3.Connection:
    """Return an in-memory SQLite connection with the schema applied."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    p = Path(tmp.name)
    apply_schema(p)
    conn = sqlite3.connect(p)
    return conn


def _make_client(
    *,
    mutate_campaign_criteria_side_effect=None,
    mutate_shared_criteria_side_effect=None,
    validate_only_campaign_response=None,
    validate_only_shared_response=None,
) -> MagicMock:
    """Build a minimal mock GoogleAdsClient."""
    client = MagicMock()

    # get_type returns fresh MagicMock objects (operation builders)
    client.get_type.return_value = MagicMock()

    # get_service returns a service mock
    svc = MagicMock()

    # Campaign criteria service
    if mutate_campaign_criteria_side_effect is not None:
        svc.mutate_campaign_criteria.side_effect = mutate_campaign_criteria_side_effect
    else:
        # Default: validate_only returns clean response; real mutate returns one result
        clean_response = MagicMock()
        clean_response.partial_failure_error = MagicMock()
        clean_response.partial_failure_error.code = 0
        result = MagicMock()
        result.resource_name = "customers/123/campaignCriteria/456~789"
        clean_response.results = [result]
        svc.mutate_campaign_criteria.return_value = clean_response

    # Shared criteria service
    if mutate_shared_criteria_side_effect is not None:
        svc.mutate_shared_criteria.side_effect = mutate_shared_criteria_side_effect
    else:
        clean_response_sc = MagicMock()
        clean_response_sc.partial_failure_error = MagicMock()
        clean_response_sc.partial_failure_error.code = 0
        result_sc = MagicMock()
        result_sc.resource_name = "customers/123/sharedCriteria/999~111"
        clean_response_sc.results = [result_sc]
        svc.mutate_shared_criteria.return_value = clean_response_sc

    svc.campaign_path.return_value = "customers/123/campaigns/456"
    svc.shared_set_path.return_value = "customers/123/sharedSets/999"

    client.get_service.return_value = svc
    # SDK v30: KeywordMatchTypeEnum on the client is already the enum class.
    client.enums.KeywordMatchTypeEnum.EXACT = 1
    client.enums.KeywordMatchTypeEnum.PHRASE = 2
    client.enums.KeywordMatchTypeEnum.BROAD = 3

    return client


def _campaign_spec() -> dict:
    return {
        "writer": "negatives",
        "target": {"scope": "campaign", "campaign_id": "1234567890"},
        "negatives": [
            {"text": "plaintiff lawyer", "match_type": "EXACT"},
            {"text": "free template", "match_type": "PHRASE"},
        ],
    }


def _shared_set_spec() -> dict:
    return {
        "writer": "negatives",
        "target": {"scope": "shared_set", "shared_set_id": "9876543210"},
        "negatives": [
            {"text": "plaintiff lawyer", "match_type": "EXACT"},
        ],
    }


# ---------------------------------------------------------------------------
# test_no_mutate_without_apply (campaign scope)
# ---------------------------------------------------------------------------


def test_no_mutate_without_apply_campaign():
    """Dry-run must not call the real (non-validate_only) mutate_campaign_criteria."""
    client = _make_client()
    conn = _tmp_db()

    writer = NegativesWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_campaign_spec(),
    )
    result = writer.run(conn, apply=False)

    svc = client.get_service.return_value
    # validate_only=True is called once (step 3 of the pipeline); real apply is not.
    assert svc.mutate_campaign_criteria.call_count == 1
    # SDK v30: validate_only lives on the request message, not as a kwarg.
    call_kwargs = svc.mutate_campaign_criteria.call_args.kwargs
    req = call_kwargs.get("request")
    assert req is not None, "SDK v30 requires request=MutateCampaignCriteriaRequest"
    assert req.validate_only is True
    assert result.status == "dry_run"

    row = conn.execute(
        "SELECT apply_status FROM mutation_plans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row[0] == "dry_run"

    conn.close()


def test_no_mutate_without_apply_shared_set():
    """Dry-run must not call the real (non-validate_only) mutate_shared_criteria."""
    client = _make_client()
    conn = _tmp_db()

    writer = NegativesWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_shared_set_spec(),
    )
    result = writer.run(conn, apply=False)

    svc = client.get_service.return_value
    # Only the validate_only call should have happened.
    assert svc.mutate_shared_criteria.call_count == 1
    # SDK v30: validate_only lives on the request message, not as a kwarg.
    call_kwargs = svc.mutate_shared_criteria.call_args.kwargs
    req = call_kwargs.get("request")
    assert req is not None, "SDK v30 requires request=MutateSharedCriteriaRequest"
    assert req.validate_only is True
    assert result.status == "dry_run"

    conn.close()


# ---------------------------------------------------------------------------
# test_apply_calls_mutate
# ---------------------------------------------------------------------------


def test_apply_calls_mutate_campaign():
    """--apply must call mutate_campaign_criteria and record applied status."""
    client = _make_client()
    conn = _tmp_db()

    writer = NegativesWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_campaign_spec(),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    # Called twice: once with validate_only=True, once for the real apply.
    assert svc.mutate_campaign_criteria.call_count == 2
    assert result.status == "applied"
    assert len(result.mutated_resource_names) > 0

    row = conn.execute(
        "SELECT applied, apply_status, mutated_resource_names FROM mutation_plans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row[0] == 1
    assert row[1] == "applied"
    assert row[2] is not None

    conn.close()


def test_apply_calls_mutate_shared_set():
    """--apply must call mutate_shared_criteria for scope=shared_set."""
    client = _make_client()
    conn = _tmp_db()

    writer = NegativesWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_shared_set_spec(),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    # Called twice: once with validate_only=True, once for the real apply.
    assert svc.mutate_shared_criteria.call_count == 2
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
        mutate_campaign_criteria_side_effect=_FakeGoogleAdsException("AUTH_ERROR")
    )
    conn = _tmp_db()

    writer = NegativesWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        spec=_campaign_spec(),
    )
    result = writer.run(conn, apply=True)

    # validate_only raises -- real apply must NOT happen
    assert result.status == "validation_failed"
    assert len(result.validate_only_errors) > 0

    conn.close()


# ---------------------------------------------------------------------------
# test_spec_schema_rejects_bad_input
# ---------------------------------------------------------------------------


def test_spec_schema_rejects_bad_input_missing_target():
    """A spec missing required fields must raise ValidationError."""
    bad_spec = {
        "writer": "negatives",
        # missing "target" and "negatives"
    }
    with pytest.raises(jsonschema.ValidationError):
        NegativesWriter(
            client=MagicMock(),
            customer_id="1234567890",
            api_version="v21",
            spec=bad_spec,
        )


def test_spec_schema_rejects_bad_match_type():
    """Invalid match_type must fail schema validation."""
    bad_spec = {
        "writer": "negatives",
        "target": {"scope": "campaign", "campaign_id": "1234567890"},
        "negatives": [{"text": "bad", "match_type": "FUZZY"}],
    }
    with pytest.raises(jsonschema.ValidationError):
        NegativesWriter(
            client=MagicMock(),
            customer_id="1234567890",
            api_version="v21",
            spec=bad_spec,
        )


def test_spec_schema_rejects_campaign_scope_without_campaign_id():
    """scope=campaign without campaign_id must fail schema validation."""
    bad_spec = {
        "writer": "negatives",
        "target": {"scope": "campaign"},
        "negatives": [{"text": "something", "match_type": "EXACT"}],
    }
    with pytest.raises(jsonschema.ValidationError):
        NegativesWriter(
            client=MagicMock(),
            customer_id="1234567890",
            api_version="v21",
            spec=bad_spec,
        )


# ---------------------------------------------------------------------------
# test_from_findings path
# ---------------------------------------------------------------------------


def test_from_findings_builds_spec():
    """from_findings=True must read unclosed findings rows and build a valid spec."""
    conn = _tmp_db()

    recommended_action = json.dumps(
        {
            "writer": "negatives",
            "args": {
                "scope": "campaign",
                "campaign_id": "1234567890",
                "negatives": [{"text": "free trial", "match_type": "EXACT"}],
            },
        }
    )
    conn.execute(
        """
        INSERT INTO findings (
            detected_at, detector, severity, scope,
            entity_type, entity_id, entity_name, customer_id,
            summary, recommended_action, status
        ) VALUES (
            '2026-01-01T00:00:00Z', 'test', 'medium', 'campaign',
            'campaign', '1234567890', 'Test Campaign', '1234567890',
            'Found irrelevant traffic', ?, 'new'
        )
        """,
        (recommended_action,),
    )
    conn.commit()

    client = _make_client()
    writer = NegativesWriter(
        client=client,
        customer_id="1234567890",
        api_version="v21",
        from_findings=True,
        db_conn_for_findings=conn,
    )

    assert writer._spec["target"]["scope"] == "campaign"
    assert writer._spec["negatives"][0]["text"] == "free trial"
    conn.close()
