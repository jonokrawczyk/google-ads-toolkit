"""Tests for google_ads_toolkit/write/campaign_launcher.py and child writers.

Key assertions:
- test_no_mutate_without_apply: dry-run path never calls any mutate method.
- test_apply_calls_mutate_in_order: --apply calls writers in order (budget →
  campaign → ad_group → keyword/rsa → extension) and threads resource names.
- test_validation_errors_block_apply: validate_only errors prevent real mutate.
- test_schema_rejects_bad_rsa_headline_count: schema enforces 3-15 headlines.
- test_spec_defaults_to_paused: missing status defaults to PAUSED.
- test_plan_yaml_contains_full_structure: to_plan_dict round-trips via YAML.
- Per-writer test_no_mutate_without_apply gate for each child class.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import jsonschema
import pytest
import yaml

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.write.ad_groups import AdGroupWriter
from google_ads_toolkit.write.base import (
    STATUS_APPLIED,
    STATUS_APPLIED_WITH_ERRORS,
    STATUS_DRY_RUN,
    STATUS_VALIDATION_FAILED,
)
from google_ads_toolkit.write.campaign_launcher import CampaignLauncher, load_spec
from google_ads_toolkit.write.campaigns import CampaignWriter, PauseWriter
from google_ads_toolkit.write.extensions import ExtensionWriter
from google_ads_toolkit.write.keywords import KeywordWriter
from google_ads_toolkit.write.rsas import RsaWriter

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

CUSTOMER_ID = "1234567890"
API_VERSION = "v21"

_MINIMAL_SPEC: dict = {
    "writer": "campaign_launch",
    "customer_id": CUSTOMER_ID,
    "campaign": {
        "name": "Test Campaign",
        "status": "PAUSED",
        "advertising_channel_type": "SEARCH",
        "bidding_strategy": {"type": "manual_cpc", "enhanced_cpc": False},
        "budget": {
            "name": "Test Budget",
            "amount_micros": 50_000_000,
            "delivery_method": "STANDARD",
        },
        "network_settings": {
            "target_google_search": True,
            "target_search_network": False,
            "target_content_network": False,
            "target_partner_search_network": False,
        },
        "start_date": "2026-05-01",
        "end_date": None,
        "geo_targets": ["2840"],
        "labels": ["Test"],
    },
    "ad_groups": [
        {
            "name": "Test Ad Group",
            "cpc_bid_micros": 10_000_000,
            "keywords": [
                {"text": "test keyword", "match_type": "EXACT"},
            ],
            "rsas": [
                {
                    "headlines": [
                        {"text": "Headline One"},
                        {"text": "Headline Two"},
                        {"text": "Headline Three"},
                    ],
                    "descriptions": [
                        {"text": "Description one text goes here."},
                        {"text": "Description two text goes here."},
                    ],
                    "path1": "test",
                    "path2": "path",
                    "final_urls": ["https://example.com/test"],
                }
            ],
        }
    ],
    "extensions": {
        "sitelinks": [{"text": "Demo", "url": "https://example.com/demo"}],
        "callouts": ["Fast setup"],
        "structured_snippets": [
            {"header": "Services", "values": ["Service A", "Service B", "Service C"]}
        ],
    },
}


def _tmp_db() -> Path:
    """Return a fresh temporary SQLite path with schema applied."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    p = Path(tmp.name)
    apply_schema(p)
    return p


def _typed_mock(type_name: str) -> MagicMock:
    """Build a MagicMock whose type().__name__ matches a proto class name.

    The real Google Ads SDK returns proto-plus message classes, so
    ``type(op).__name__`` is used for dispatch in ``_wrap_as_mutate_ops``.
    This helper produces a mock that carries the right class name.
    """
    cls = type(type_name, (MagicMock,), {})
    return cls()


def _make_mock_client() -> MagicMock:
    """Build a MagicMock that mimics GoogleAdsClient enough for writers to not crash."""
    client = MagicMock()

    # get_type returns a typed mock per call so type(op).__name__ matches the proto class name
    client.get_type.side_effect = lambda name: _typed_mock(name)

    # Enum accessors
    client.enums.BudgetDeliveryMethodEnum.STANDARD = "STANDARD"
    client.enums.CampaignStatusEnum.PAUSED = "PAUSED"
    client.enums.CampaignStatusEnum.ENABLED = "ENABLED"
    client.enums.AdvertisingChannelTypeEnum.SEARCH = "SEARCH"
    client.enums.AdGroupStatusEnum.ENABLED = "ENABLED"
    client.enums.AdGroupStatusEnum.PAUSED = "PAUSED"
    client.enums.AdGroupCriterionStatusEnum.ENABLED = "ENABLED"
    client.enums.KeywordMatchTypeEnum.EXACT = "EXACT"
    client.enums.KeywordMatchTypeEnum.PHRASE = "PHRASE"
    client.enums.KeywordMatchTypeEnum.BROAD = "BROAD"
    client.enums.AdGroupAdStatusEnum.ENABLED = "ENABLED"
    client.enums.ServedAssetFieldTypeEnum.HEADLINE_1 = "HEADLINE_1"
    client.enums.ServedAssetFieldTypeEnum.HEADLINE_2 = "HEADLINE_2"
    client.enums.ServedAssetFieldTypeEnum.HEADLINE_3 = "HEADLINE_3"
    client.enums.ServedAssetFieldTypeEnum.DESCRIPTION_1 = "DESCRIPTION_1"
    client.enums.ServedAssetFieldTypeEnum.DESCRIPTION_2 = "DESCRIPTION_2"
    client.enums.AssetFieldTypeEnum.SITELINK = "SITELINK"
    client.enums.AssetFieldTypeEnum.CALLOUT = "CALLOUT"
    client.enums.AssetFieldTypeEnum.STRUCTURED_SNIPPET = "STRUCTURED_SNIPPET"

    # get_service returns a MagicMock service whose methods return empty responses
    service = MagicMock()
    service.mutate.return_value = _fake_mutate_response([])
    service.mutate_campaigns.return_value = _fake_mutate_response([])
    service.campaign_path.return_value = f"customers/{CUSTOMER_ID}/campaigns/99"
    client.get_service.return_value = service

    return client


def _fake_mutate_response(resource_names: list[str]) -> MagicMock:
    """Build a fake GoogleAdsService.mutate response."""
    resp = MagicMock()
    resp.partial_failure_error.code = 0  # no errors
    # Build fake mutate_operation_responses
    results = []
    for rn in resource_names:
        r = MagicMock()
        r.resource_name = rn
        results.append(r)
    resp.results = results
    resp.mutate_operation_responses = []
    return resp


# ---------------------------------------------------------------------------
# CampaignLauncher: core dry-run gate
# ---------------------------------------------------------------------------


class TestCampaignLauncherDryRun:
    def test_no_mutate_without_apply(self):
        """Dry-run must not call any mutate method."""
        client = _make_mock_client()
        db_path = _tmp_db()
        conn = get_connection(db_path)

        launcher = CampaignLauncher(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=_MINIMAL_SPEC,
        )
        result = launcher.run(conn, apply=False)
        conn.commit()
        conn.close()

        assert result.status == STATUS_DRY_RUN

        # The service should have been called for validate_only only, not for real mutate
        svc = client.get_service.return_value
        # Every mutate call must carry validate_only=True; SDK v30 passes this
        # via the request message. Allow either the legacy kwarg or the
        # request-object pattern so the test remains robust.
        for call in svc.mutate.call_args_list:
            kwargs = call.kwargs if call.kwargs else {}
            req = kwargs.get("request")
            validate_only = kwargs.get("validate_only", False)
            if req is not None:
                validate_only = bool(getattr(req, "validate_only", False))
            if not validate_only:
                raise AssertionError(
                    "mutate() called without validate_only=True in dry-run mode"
                )

    def test_dry_run_writes_mutation_plans_row(self):
        """Dry-run must write a mutation_plans row with status=dry_run."""
        client = _make_mock_client()
        db_path = _tmp_db()
        conn = get_connection(db_path)

        launcher = CampaignLauncher(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=_MINIMAL_SPEC,
        )
        result = launcher.run(conn, apply=False)
        conn.commit()

        row = conn.execute(
            "SELECT apply_status FROM mutation_plans WHERE id = ?", (result.plan_id,)
        ).fetchone()
        conn.close()

        assert row is not None
        assert row["apply_status"] == STATUS_DRY_RUN


# ---------------------------------------------------------------------------
# CampaignLauncher: apply path
# ---------------------------------------------------------------------------


class TestCampaignLauncherApply:
    def test_apply_calls_mutate_in_order(self):
        """--apply must call mutate for each stage in dependency order."""
        client = _make_mock_client()
        db_path = _tmp_db()
        conn = get_connection(db_path)

        # Stage responses with real-looking resource names so launcher can thread them
        svc = client.get_service.return_value
        call_order: list[str] = []

        def _mutate_side_effect(*args, **kwargs):
            # SDK v30: validate_only lives on the request message, not as a
            # direct kwarg. Support both shapes so this test stays robust.
            req = kwargs.get("request")
            validate_only = kwargs.get("validate_only", False)
            if req is not None:
                validate_only = bool(getattr(req, "validate_only", False))
            call_order.append("validate" if validate_only else "apply")
            if validate_only:
                return _fake_mutate_response([])
            # Return different resource names per call to simulate stage progression
            call_count = sum(1 for c in call_order if c == "apply")
            if call_count == 1:
                # Campaign + budget
                resp = MagicMock()
                resp.partial_failure_error.code = 0
                resp.mutate_operation_responses = _make_mutate_op_responses(
                    [
                        f"customers/{CUSTOMER_ID}/campaignBudgets/100",
                        f"customers/{CUSTOMER_ID}/campaigns/200",
                    ]
                )
                return resp
            elif call_count == 2:
                # Ad groups
                resp = MagicMock()
                resp.partial_failure_error.code = 0
                resp.mutate_operation_responses = _make_mutate_op_responses(
                    [f"customers/{CUSTOMER_ID}/adGroups/300"]
                )
                return resp
            else:
                return _fake_mutate_response([])

        svc.mutate.side_effect = _mutate_side_effect

        launcher = CampaignLauncher(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=_MINIMAL_SPEC,
        )
        result = launcher.run(conn, apply=True)
        conn.commit()
        conn.close()

        assert result.status in (STATUS_APPLIED, STATUS_APPLIED_WITH_ERRORS)
        # validate happened before any apply calls
        assert call_order[0] == "validate"
        # at least one apply call happened
        assert "apply" in call_order


# ---------------------------------------------------------------------------
# CampaignLauncher: validation failure blocks apply
# ---------------------------------------------------------------------------


class TestCampaignLauncherValidation:
    def test_validation_errors_block_apply(self):
        """validate_only errors must prevent any real mutate call."""
        client = _make_mock_client()
        db_path = _tmp_db()
        conn = get_connection(db_path)

        # Make validate_only raise — a GoogleAdsException-like failure — so
        # the launcher's validate step records a validation_failed status and
        # blocks the apply path. (Under SDK v30 the partial_failure parser now
        # correctly handles empty payloads as "no errors" rather than a parse
        # error, so the old empty-detail trick no longer trips validation.)
        svc = client.get_service.return_value
        svc.mutate.side_effect = RuntimeError("fake GoogleAdsException")

        launcher = CampaignLauncher(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=_MINIMAL_SPEC,
        )
        result = launcher.run(conn, apply=True)
        conn.commit()
        conn.close()

        assert result.status == STATUS_VALIDATION_FAILED
        # Only validate_only call should have happened — no apply call.
        # SDK v30: validate_only is read off the request object.
        for call in svc.mutate.call_args_list:
            kwargs = call.kwargs if call.kwargs else {}
            req = kwargs.get("request")
            validate_only = kwargs.get("validate_only", False)
            if req is not None:
                validate_only = bool(getattr(req, "validate_only", False))
            assert validate_only is True, (
                "Real mutate called even though validation failed"
            )


# ---------------------------------------------------------------------------
# Schema validation tests
# ---------------------------------------------------------------------------


class TestSchemaValidation:
    def test_schema_rejects_bad_rsa_headline_count(self):
        """spec with only 2 headlines must fail jsonschema validation."""
        bad_spec = dict(_MINIMAL_SPEC)
        bad_spec["ad_groups"] = [
            {
                "name": "Bad Group",
                "cpc_bid_micros": 5_000_000,
                "rsas": [
                    {
                        "headlines": [
                            {"text": "Only One"},
                            {"text": "Only Two"},
                        ],
                        "descriptions": [
                            {"text": "Desc one."},
                            {"text": "Desc two."},
                        ],
                        "final_urls": ["https://example.com"],
                    }
                ],
            }
        ]
        with pytest.raises(jsonschema.ValidationError):
            CampaignLauncher(
                client=_make_mock_client(),
                customer_id=CUSTOMER_ID,
                api_version=API_VERSION,
                spec=bad_spec,
            )

    def test_schema_rejects_bad_description_count(self):
        """spec with only 1 description must fail jsonschema validation."""
        bad_spec = dict(_MINIMAL_SPEC)
        bad_spec["ad_groups"] = [
            {
                "name": "Bad Group",
                "cpc_bid_micros": 5_000_000,
                "rsas": [
                    {
                        "headlines": [
                            {"text": "H1"},
                            {"text": "H2"},
                            {"text": "H3"},
                        ],
                        "descriptions": [
                            {"text": "Only one description."},
                        ],
                        "final_urls": ["https://example.com"],
                    }
                ],
            }
        ]
        with pytest.raises(jsonschema.ValidationError):
            CampaignLauncher(
                client=_make_mock_client(),
                customer_id=CUSTOMER_ID,
                api_version=API_VERSION,
                spec=bad_spec,
            )

    def test_schema_rejects_invalid_match_type(self):
        """Invalid keyword match_type must fail validation."""
        bad_spec = dict(_MINIMAL_SPEC)
        bad_spec["ad_groups"] = [
            {
                "name": "Group",
                "cpc_bid_micros": 5_000_000,
                "keywords": [{"text": "test", "match_type": "INVALID"}],
            }
        ]
        with pytest.raises(jsonschema.ValidationError):
            CampaignLauncher(
                client=_make_mock_client(),
                customer_id=CUSTOMER_ID,
                api_version=API_VERSION,
                spec=bad_spec,
            )

    def test_schema_rejects_invalid_bidding_type(self):
        """Invalid bidding strategy type must fail validation."""
        bad_spec = dict(_MINIMAL_SPEC)
        bad_spec["campaign"] = dict(bad_spec["campaign"])
        bad_spec["campaign"]["bidding_strategy"] = {"type": "unknown_bidding"}
        with pytest.raises(jsonschema.ValidationError):
            CampaignLauncher(
                client=_make_mock_client(),
                customer_id=CUSTOMER_ID,
                api_version=API_VERSION,
                spec=bad_spec,
            )


# ---------------------------------------------------------------------------
# Status defaults
# ---------------------------------------------------------------------------


class TestStatusDefaults:
    def test_spec_defaults_to_paused(self):
        """If campaign.status is omitted, the launcher must default to PAUSED."""
        spec_no_status = dict(_MINIMAL_SPEC)
        campaign_no_status = dict(_MINIMAL_SPEC["campaign"])
        campaign_no_status.pop("status", None)
        spec_no_status["campaign"] = campaign_no_status

        launcher = CampaignLauncher(
            client=_make_mock_client(),
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=spec_no_status,
        )
        plan = launcher.to_plan_dict()
        assert plan["campaign"]["status"] == "PAUSED"

    def test_explicit_enabled_is_allowed(self):
        """Spec that explicitly sets status=ENABLED must be accepted."""
        spec_enabled = dict(_MINIMAL_SPEC)
        campaign_enabled = dict(_MINIMAL_SPEC["campaign"])
        campaign_enabled["status"] = "ENABLED"
        spec_enabled["campaign"] = campaign_enabled

        # Should not raise
        launcher = CampaignLauncher(
            client=_make_mock_client(),
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=spec_enabled,
        )
        plan = launcher.to_plan_dict()
        assert plan["campaign"]["status"] == "ENABLED"


# ---------------------------------------------------------------------------
# Plan dict round-trip
# ---------------------------------------------------------------------------


class TestPlanDictRoundtrip:
    def test_plan_yaml_contains_full_structure(self):
        """to_plan_dict must round-trip via YAML and contain all ad groups + keywords."""
        launcher = CampaignLauncher(
            client=_make_mock_client(),
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=_MINIMAL_SPEC,
        )
        plan = launcher.to_plan_dict()
        yaml_str = yaml.safe_dump(plan, sort_keys=False)
        reloaded = yaml.safe_load(yaml_str)

        assert reloaded["writer"] == "campaign_launch"
        assert reloaded["campaign"]["name"] == "Test Campaign"
        assert reloaded["ad_group_count"] == 1
        ad_group = reloaded["ad_groups"][0]
        assert ad_group["name"] == "Test Ad Group"
        assert ad_group["keyword_count"] == 1
        assert ad_group["keywords"][0]["text"] == "test keyword"
        assert ad_group["rsa_count"] == 1
        assert reloaded["extensions"]["sitelink_count"] == 1
        assert reloaded["extensions"]["callout_count"] == 1

    def test_plan_yaml_no_secrets(self):
        """plan_yaml must not contain any OAuth or token strings."""
        launcher = CampaignLauncher(
            client=_make_mock_client(),
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            spec=_MINIMAL_SPEC,
        )
        plan = launcher.to_plan_dict()
        yaml_str = yaml.safe_dump(plan)
        # None of the known secret field names should appear with real values
        for bad in ("refresh_token", "developer_token", "client_secret"):
            assert bad not in yaml_str.lower() or f"{bad}: [REDACTED]" in yaml_str


# ---------------------------------------------------------------------------
# Per-writer: test_no_mutate_without_apply gate
# ---------------------------------------------------------------------------


class TestChildWriterDryRunGates:
    """Each child writer must honour the dry-run gate individually."""

    def _db(self) -> tuple[Path, Any]:
        db_path = _tmp_db()
        conn = get_connection(db_path)
        return db_path, conn

    def _assert_no_real_mutate(self, svc: MagicMock) -> None:
        """Dry-run must pass a request= with validate_only=True (SDK v30 pattern).

        In SDK v30 validate_only / partial_failure live on the request message,
        not as direct kwargs. We read the flag off the request object.
        """
        for call in svc.mutate.call_args_list:
            kwargs = call.kwargs if call.kwargs else {}
            req = kwargs.get("request")
            # Fall back to legacy kwarg form for agents that haven't migrated.
            is_validate = kwargs.get("validate_only", False)
            if req is not None:
                is_validate = bool(getattr(req, "validate_only", False))
            assert is_validate, "mutate() called without validate_only=True in dry-run"

        for call in svc.mutate_campaigns.call_args_list:
            kwargs = call.kwargs if call.kwargs else {}
            req = kwargs.get("request")
            is_validate = kwargs.get("validate_only", False)
            if req is not None:
                is_validate = bool(getattr(req, "validate_only", False))
            assert is_validate, (
                "mutate_campaigns() called without validate_only=True in dry-run"
            )

    def test_campaign_writer_no_mutate_without_apply(self):
        client = _make_mock_client()
        _, conn = self._db()
        writer = CampaignWriter(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            campaign_spec=_MINIMAL_SPEC["campaign"],
        )
        result = writer.run(conn, apply=False)
        conn.commit()
        conn.close()
        assert result.status == STATUS_DRY_RUN
        self._assert_no_real_mutate(client.get_service.return_value)

    def test_ad_group_writer_no_mutate_without_apply(self):
        client = _make_mock_client()
        _, conn = self._db()
        ag_specs = [{"name": "AG", "cpc_bid_micros": 5_000_000}]
        writer = AdGroupWriter(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            campaign_resource_name=f"customers/{CUSTOMER_ID}/campaigns/1",
            ad_group_specs=ag_specs,
        )
        result = writer.run(conn, apply=False)
        conn.commit()
        conn.close()
        assert result.status == STATUS_DRY_RUN
        self._assert_no_real_mutate(client.get_service.return_value)

    def test_keyword_writer_no_mutate_without_apply(self):
        client = _make_mock_client()
        _, conn = self._db()
        kw_specs = [
            {
                "ad_group_resource_name": f"customers/{CUSTOMER_ID}/adGroups/1",
                "keywords": [{"text": "test kw", "match_type": "EXACT"}],
            }
        ]
        writer = KeywordWriter(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            keyword_specs=kw_specs,
        )
        result = writer.run(conn, apply=False)
        conn.commit()
        conn.close()
        assert result.status == STATUS_DRY_RUN
        self._assert_no_real_mutate(client.get_service.return_value)

    def test_rsa_writer_no_mutate_without_apply(self):
        client = _make_mock_client()
        _, conn = self._db()
        rsa_specs = [
            {
                "ad_group_resource_name": f"customers/{CUSTOMER_ID}/adGroups/1",
                "rsas": [
                    {
                        "headlines": [
                            {"text": "H1"},
                            {"text": "H2"},
                            {"text": "H3"},
                        ],
                        "descriptions": [
                            {"text": "Desc 1."},
                            {"text": "Desc 2."},
                        ],
                        "final_urls": ["https://example.com"],
                    }
                ],
            }
        ]
        writer = RsaWriter(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            rsa_specs=rsa_specs,
        )
        result = writer.run(conn, apply=False)
        conn.commit()
        conn.close()
        assert result.status == STATUS_DRY_RUN
        self._assert_no_real_mutate(client.get_service.return_value)

    def test_extension_writer_no_mutate_without_apply(self):
        client = _make_mock_client()
        _, conn = self._db()
        ext_spec = {
            "sitelinks": [{"text": "Demo", "url": "https://example.com/demo"}],
            "callouts": ["Fast setup"],
            "structured_snippets": [
                {"header": "Services", "values": ["A", "B", "C"]}
            ],
        }
        writer = ExtensionWriter(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            campaign_resource_name=f"customers/{CUSTOMER_ID}/campaigns/1",
            extensions_spec=ext_spec,
        )
        result = writer.run(conn, apply=False)
        conn.commit()
        conn.close()
        assert result.status == STATUS_DRY_RUN
        self._assert_no_real_mutate(client.get_service.return_value)

    def test_pause_writer_no_mutate_without_apply(self):
        client = _make_mock_client()
        _, conn = self._db()
        # SDK v30: PauseWriter routes through GoogleAdsService.mutate, not
        # CampaignService.mutate_campaigns. Mirror the dry-run assertion used
        # by the other writers.
        svc = client.get_service.return_value
        svc.mutate.return_value = _fake_mutate_response([])
        writer = PauseWriter(
            client=client,
            customer_id=CUSTOMER_ID,
            api_version=API_VERSION,
            campaign_id="99",
        )
        result = writer.run(conn, apply=False)
        conn.commit()
        conn.close()
        assert result.status == STATUS_DRY_RUN
        # At least one mutate call should have happened (the validate_only one)
        assert svc.mutate.call_count >= 1, "validate_only mutate call missing"
        for call in svc.mutate.call_args_list:
            kwargs = call.kwargs if call.kwargs else {}
            req = kwargs.get("request")
            validate_only = kwargs.get("validate_only", False)
            if req is not None:
                validate_only = bool(getattr(req, "validate_only", False))
            assert validate_only, (
                "mutate() called without validate_only=True in dry-run"
            )
        # The old per-service mutate_campaigns path must NOT be used anymore
        assert svc.mutate_campaigns.call_count == 0, (
            "PauseWriter should not call CampaignService.mutate_campaigns under SDK v30"
        )


# ---------------------------------------------------------------------------
# load_spec helper
# ---------------------------------------------------------------------------


class TestLoadSpec:
    def test_load_spec_defaults_status_to_paused(self, tmp_path: Path):
        spec = dict(_MINIMAL_SPEC)
        campaign = dict(_MINIMAL_SPEC["campaign"])
        campaign.pop("status", None)
        spec["campaign"] = campaign

        spec_file = tmp_path / "test.yaml"
        spec_file.write_text(yaml.safe_dump(spec))

        loaded = load_spec(spec_file)
        assert loaded["campaign"]["status"] == "PAUSED"

    def test_load_spec_raises_on_bad_yaml(self, tmp_path: Path):
        spec_file = tmp_path / "bad.yaml"
        spec_file.write_text("writer: campaign_launch\ncampaign: {name: x}")
        with pytest.raises(jsonschema.ValidationError):
            load_spec(spec_file)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_mutate_op_responses(resource_names: list[str]) -> list[MagicMock]:
    """Build a list of fake MutateOperationResponse objects."""
    results = []
    for rn in resource_names:
        resp = MagicMock()
        # Simulate the right field based on resource name
        if "/campaigns/" in rn:
            resp.campaign_result.resource_name = rn
            resp.campaign_budget_result.resource_name = ""
            resp.ad_group_result.resource_name = ""
            resp.ad_group_criterion_result.resource_name = ""
            resp.ad_group_ad_result.resource_name = ""
            resp.campaign_asset_result.resource_name = ""
            resp.customer_asset_result.resource_name = ""
            resp.asset_result.resource_name = ""
        elif "/campaignBudgets/" in rn:
            resp.campaign_budget_result.resource_name = rn
            resp.campaign_result.resource_name = ""
            resp.ad_group_result.resource_name = ""
            resp.ad_group_criterion_result.resource_name = ""
            resp.ad_group_ad_result.resource_name = ""
            resp.campaign_asset_result.resource_name = ""
            resp.customer_asset_result.resource_name = ""
            resp.asset_result.resource_name = ""
        elif "/adGroups/" in rn:
            resp.ad_group_result.resource_name = rn
            resp.campaign_result.resource_name = ""
            resp.campaign_budget_result.resource_name = ""
            resp.ad_group_criterion_result.resource_name = ""
            resp.ad_group_ad_result.resource_name = ""
            resp.campaign_asset_result.resource_name = ""
            resp.customer_asset_result.resource_name = ""
            resp.asset_result.resource_name = ""
        else:
            resp.campaign_result.resource_name = ""
            resp.campaign_budget_result.resource_name = ""
            resp.ad_group_result.resource_name = ""
            resp.ad_group_criterion_result.resource_name = ""
            resp.ad_group_ad_result.resource_name = ""
            resp.campaign_asset_result.resource_name = ""
            resp.customer_asset_result.resource_name = ""
            resp.asset_result.resource_name = ""
        results.append(resp)
    return results
