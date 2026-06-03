"""Tests for write/budgets.py -- BudgetUpdateWriter.

Mirrors the pattern from test_write_negatives.py and the PauseWriter test in
test_write_campaign_launcher.py:
- in-memory SQLite via apply_schema
- MagicMock client whose ``get_type(name)`` returns a typed mock so that
  ``type(op).__name__`` matches the proto class name (required by
  ``_wrap_as_mutate_ops`` dispatch).
- All routing goes through GoogleAdsService.mutate.

Never hit the real Google Ads API.
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest

from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.write.budgets import BudgetUpdateWriter

# ---------------------------------------------------------------------------
# Helpers (mirroring test_write_campaign_launcher conventions)
# ---------------------------------------------------------------------------


CUSTOMER_ID = "1234567890"
API_VERSION = "v21"
CAMPAIGN_A = "23758949687"
CAMPAIGN_B = "23755778630"
BUDGET_RN_A = f"customers/{CUSTOMER_ID}/campaignBudgets/15509993652"
BUDGET_RN_B = f"customers/{CUSTOMER_ID}/campaignBudgets/15505253492"


def _tmp_db() -> sqlite3.Connection:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    p = Path(tmp.name)
    apply_schema(p)
    return sqlite3.connect(p)


def _typed_mock(type_name: str) -> MagicMock:
    """Build a MagicMock whose type().__name__ matches a proto class name."""
    cls = type(type_name, (MagicMock,), {})
    return cls()


def _fake_mutate_response() -> MagicMock:
    """Build a clean GoogleAdsService.mutate response (no partial failure)."""
    resp = MagicMock()
    resp.partial_failure_error.code = 0
    result = MagicMock()
    inner = MagicMock()
    inner.resource_name = BUDGET_RN_A
    result.campaign_budget_result = inner
    # other *_result attrs absent
    for attr in (
        "campaign_result",
        "ad_group_result",
        "ad_group_criterion_result",
        "ad_group_ad_result",
        "campaign_asset_result",
        "customer_asset_result",
        "asset_result",
    ):
        setattr(result, attr, None)
    resp.mutate_operation_responses = [result]
    return resp


def _fake_search_response(rn_by_id: dict[str, str]) -> list[MagicMock]:
    """Build a fake GoogleAdsService.search response — iterable of rows."""
    rows = []
    for cid, rn in rn_by_id.items():
        row = MagicMock()
        row.campaign.id = int(cid)
        row.campaign.campaign_budget = rn
        rows.append(row)
    return rows


def _make_client(*, search_response=None, mutate_response=None) -> MagicMock:
    """Build a MagicMock GoogleAdsClient that supports BudgetUpdateWriter paths."""
    client = MagicMock()
    client.get_type.side_effect = lambda name: _typed_mock(name)
    client.enums.BudgetDeliveryMethodEnum.STANDARD = "STANDARD"
    client.enums.BudgetDeliveryMethodEnum.ACCELERATED = "ACCELERATED"

    svc = MagicMock()
    if search_response is None:
        search_response = _fake_search_response({CAMPAIGN_A: BUDGET_RN_A, CAMPAIGN_B: BUDGET_RN_B})
    svc.search.return_value = search_response

    if mutate_response is None:
        mutate_response = _fake_mutate_response()
    svc.mutate.return_value = mutate_response

    client.get_service.return_value = svc
    return client


def _spec(updates: list[dict] | None = None) -> dict:
    return {
        "writer": "budget_update",
        "customer_id": CUSTOMER_ID,
        "updates": updates
        or [
            {
                "campaign_id": CAMPAIGN_A,
                "campaign_name": "Campaign A | Manual CPC",
                "new_amount_micros": 120_000_000,
                "note": "raise per Apr 27 exec",
            },
            {
                "campaign_id": CAMPAIGN_B,
                "campaign_name": "Campaign B | Manual CPC",
                "new_amount_micros": 75_000_000,
            },
        ],
    }


# ---------------------------------------------------------------------------
# test_no_mutate_without_apply
# ---------------------------------------------------------------------------


def test_no_mutate_without_apply():
    """Dry-run must not call the real mutate — only validate_only=True."""
    client = _make_client()
    conn = _tmp_db()

    writer = BudgetUpdateWriter(
        client=client,
        customer_id=CUSTOMER_ID,
        api_version=API_VERSION,
        spec=_spec(),
    )
    result = writer.run(conn, apply=False)

    svc = client.get_service.return_value
    # validate_only mutate called exactly once during dry-run.
    assert svc.mutate.call_count == 1
    call_kwargs = svc.mutate.call_args.kwargs
    req = call_kwargs.get("request")
    assert req is not None
    assert req.validate_only is True
    assert req.partial_failure is True
    assert result.status == "dry_run"

    row = conn.execute(
        "SELECT apply_status FROM mutation_plans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row[0] == "dry_run"

    conn.close()


# ---------------------------------------------------------------------------
# test_apply_calls_mutate
# ---------------------------------------------------------------------------


def test_apply_calls_mutate():
    """--apply must call mutate twice (validate + apply) and record applied."""
    client = _make_client()
    conn = _tmp_db()

    writer = BudgetUpdateWriter(
        client=client,
        customer_id=CUSTOMER_ID,
        api_version=API_VERSION,
        spec=_spec(),
    )
    result = writer.run(conn, apply=True)
    conn.commit()

    svc = client.get_service.return_value
    assert svc.mutate.call_count == 2
    apply_call_kwargs = svc.mutate.call_args.kwargs
    apply_req = apply_call_kwargs.get("request")
    assert apply_req is not None
    assert apply_req.validate_only is False
    assert result.status == "applied"

    row = conn.execute(
        "SELECT applied, apply_status FROM mutation_plans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row[0] == 1
    assert row[1] == "applied"

    conn.close()


# ---------------------------------------------------------------------------
# test_resolves_budget_id_from_campaign_id
# ---------------------------------------------------------------------------


def test_resolves_budget_id_from_campaign_id():
    """build_operations must run a GAQL search and use the resolved budget RN."""
    client = _make_client()
    conn = _tmp_db()

    writer = BudgetUpdateWriter(
        client=client,
        customer_id=CUSTOMER_ID,
        api_version=API_VERSION,
        spec=_spec(),
    )
    ops = writer.build_operations()

    svc = client.get_service.return_value
    # search() called once; query must include both campaign IDs.
    assert svc.search.call_count == 1
    search_kwargs = svc.search.call_args.kwargs
    search_req = search_kwargs.get("request")
    assert search_req is not None
    assert CAMPAIGN_A in search_req.query
    assert CAMPAIGN_B in search_req.query
    # Two ops, each with the resolved resource_name on op.update.
    assert len(ops) == 2
    rns = {op.update.resource_name for op in ops}
    assert BUDGET_RN_A in rns
    assert BUDGET_RN_B in rns

    conn.close()


def test_unresolvable_campaign_id_raises():
    """If GAQL returns no row for a campaign_id, raise loudly before mutate."""
    # search returns only one of the two campaigns
    partial_search = _fake_search_response({CAMPAIGN_A: BUDGET_RN_A})
    client = _make_client(search_response=partial_search)
    conn = _tmp_db()

    writer = BudgetUpdateWriter(
        client=client,
        customer_id=CUSTOMER_ID,
        api_version=API_VERSION,
        spec=_spec(),
    )
    with pytest.raises(ValueError, match="Could not resolve"):
        writer.build_operations()

    conn.close()


# ---------------------------------------------------------------------------
# test_partial_failure_surfaces_errors
# ---------------------------------------------------------------------------


def test_partial_failure_surfaces_errors():
    """validate_only returning a partial_failure must mark validation_failed
    and propagate the full error message (including any nested details).

    Mirrors the offline_conversions test pattern: patch the import-local
    _extract_partial_failure_errors so we can assert the full chain without
    re-implementing proto-plus deserialize internals.
    """
    client = _make_client()
    conn = _tmp_db()

    err_msg = (
        "POLICY_VIOLATION: budget below minimum. "
        "PolicyViolationDetails: external_policy_name=budget_minimum_amount"
    )
    with patch(
        "google_ads_toolkit.write.budgets._extract_partial_failure_errors",
        return_value=[err_msg],
    ):
        writer = BudgetUpdateWriter(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=_spec(),
        )
        result = writer.run(conn, apply=False)

    assert result.status == "validation_failed"
    assert result.validate_only_errors == [err_msg]
    # PolicyViolationDetails text must NOT be silently swallowed
    assert any("PolicyViolationDetails" in e for e in result.validate_only_errors)

    conn.close()


def test_apply_partial_failure_surfaces_errors():
    """When execute_mutate raises, apply_errors carries the redacted message."""
    client = _make_client()
    conn = _tmp_db()

    err_msg = "RESOURCE_NOT_FOUND: campaign_budget"
    writer = BudgetUpdateWriter(
        client=client,
        customer_id=CUSTOMER_ID,
        api_version=API_VERSION,
        spec=_spec(),
    )

    def boom(ops):
        raise RuntimeError(err_msg)

    writer.execute_mutate = boom  # type: ignore[assignment]
    result = writer.run(conn, apply=True)

    assert result.status == "applied_with_errors"
    assert any(err_msg in e for e in result.apply_errors)

    conn.close()


# ---------------------------------------------------------------------------
# Schema gate
# ---------------------------------------------------------------------------


def test_spec_rejects_missing_updates():
    bad_spec = {"writer": "budget_update", "customer_id": CUSTOMER_ID}
    with pytest.raises(jsonschema.ValidationError):
        BudgetUpdateWriter(
            client=MagicMock(),
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=bad_spec,
        )


def test_spec_rejects_zero_amount():
    bad_spec = {
        "writer": "budget_update",
        "customer_id": CUSTOMER_ID,
        "updates": [{"campaign_id": CAMPAIGN_A, "new_amount_micros": 0}],
    }
    with pytest.raises(jsonschema.ValidationError):
        BudgetUpdateWriter(
            client=MagicMock(),
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=bad_spec,
        )
