"""CampaignLauncher — reads a spec YAML and launches a full Search campaign.

One command, one spec, one operator-reviewable plan:

    gads write campaign launch --spec path.yaml          # dry-run
    gads write campaign launch --spec path.yaml --apply  # execute

The launcher composes CampaignWriter, AdGroupWriter, KeywordWriter, RsaWriter,
and ExtensionWriter.  It collects all operations into a single to_plan_dict()
so the operator can review the complete picture before applying.

Execution order on --apply (dependency-driven, not atomic across all steps):
    1. Campaign + budget  (CampaignWriter — single GoogleAdsService.mutate)
    2. Ad groups          (AdGroupWriter  — single GoogleAdsService.mutate)
    3. Keywords + RSAs    (KeywordWriter + RsaWriter — interleaved in one mutate)
    4. Extensions         (ExtensionWriter — single GoogleAdsService.mutate)

Steps 1-4 use temporary resource names within each batch.  The launcher threads
the real resource names from step 1 into step 2, and from step 2 into steps 3-4
(parsing them from the mutate response before proceeding).

If any step fails the launcher stops and returns status='applied_with_errors'.
Rollback on failure is not attempted — the operator sees exactly which step
failed in the plan YAML and the mutation_plans row.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema
import yaml

from google_ads_toolkit.db.snapshot import mark_mutation_plan_applied
from google_ads_toolkit.write.ad_groups import AdGroupWriter
from google_ads_toolkit.write.base import (
    STATUS_APPLIED,
    STATUS_APPLIED_WITH_ERRORS,
    STATUS_VALIDATION_FAILED,
    MutationPlan,
    MutationResult,
)
from google_ads_toolkit.write.campaigns import (
    CampaignWriter,
    _build_mutate_request,
    _extract_partial_failure_errors,
)
from google_ads_toolkit.write.extensions import ExtensionWriter
from google_ads_toolkit.write.keywords import KeywordWriter
from google_ads_toolkit.write.rsas import RsaWriter

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient

_SCHEMA_PATH = Path(__file__).parent.parent / "specs" / "campaign_launch.schema.json"


def _load_schema() -> dict:
    with _SCHEMA_PATH.open() as fh:
        return json.load(fh)


_SCHEMA = _load_schema()


def _validate_spec(spec: dict) -> None:
    """Validate spec dict against campaign_launch.schema.json.

    Raises jsonschema.ValidationError on failure.
    """
    jsonschema.validate(instance=spec, schema=_SCHEMA)


def load_spec(spec_path: str | Path) -> dict:
    """Load and validate a campaign_launch YAML spec.

    Raises jsonschema.ValidationError if the spec does not conform.
    Returns the parsed dict on success.
    """
    path = Path(spec_path)
    with path.open() as fh:
        spec = yaml.safe_load(fh)
    _validate_spec(spec)
    # Enforce PAUSED default at load time — safety rail before any writer sees it.
    if "status" not in spec.get("campaign", {}):
        spec["campaign"]["status"] = "PAUSED"
    return spec


class CampaignLauncher(MutationPlan):
    """Orchestrates a full campaign launch from a single spec dict.

    Inherits MutationPlan so it participates in the standard dry-run pipeline.
    The ``run()`` method from the base class is overridden here because the
    launcher executes child writers in sequence (each with their own mutate
    call), rather than building a single list of operations up front.

    ``to_plan_dict()`` returns the nested structure of all intended changes for
    operator review — budget, campaign, all ad groups, all keywords, all RSAs,
    and all extensions.
    """

    writer_name = "campaign_launch"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        spec: dict,
        source_finding_id: int | None = None,
        source_spec_path: str | None = None,
        operator: str = "cli",
    ) -> None:
        super().__init__(
            client=client,
            customer_id=customer_id,
            api_version=api_version,
            source_finding_id=source_finding_id,
            source_spec_path=source_spec_path,
            operator=operator,
        )
        _validate_spec(spec)
        # Enforce PAUSED default — never accidentally enable on create.
        if "status" not in spec.get("campaign", {}):
            spec["campaign"]["status"] = "PAUSED"
        self._spec = spec

    # ---- to_plan_dict: full nested structure for operator review ----

    def to_plan_dict(self) -> dict[str, Any]:
        """Return the complete intended change as a nested dict.

        This is what the operator sees in stdout and in mutation_plans.plan_yaml
        before deciding to --apply.  No secrets; resource names only where known.
        """
        campaign_spec = self._spec["campaign"]
        budget_spec = campaign_spec["budget"]

        ad_groups_plan = []
        for ag_spec in self._spec.get("ad_groups", []):
            ad_groups_plan.append(
                {
                    "name": ag_spec["name"],
                    "cpc_bid_micros": ag_spec["cpc_bid_micros"],
                    "status": ag_spec.get("status", "ENABLED"),
                    "keyword_count": len(ag_spec.get("keywords", [])),
                    "keywords": [
                        {"text": kw["text"], "match_type": kw["match_type"]}
                        for kw in ag_spec.get("keywords", [])
                    ],
                    "rsa_count": len(ag_spec.get("rsas", [])),
                    "rsas": [
                        {
                            "headline_count": len(rsa.get("headlines", [])),
                            "description_count": len(rsa.get("descriptions", [])),
                            "final_urls": rsa.get("final_urls", []),
                        }
                        for rsa in ag_spec.get("rsas", [])
                    ],
                }
            )

        ext_spec = self._spec.get("extensions", {})
        extensions_plan: dict[str, Any] = {}
        if ext_spec:
            extensions_plan = {
                "sitelink_count": len(ext_spec.get("sitelinks", [])),
                "callout_count": len(ext_spec.get("callouts", [])),
                "structured_snippet_count": len(ext_spec.get("structured_snippets", [])),
                "sitelinks": [
                    {"text": s["text"], "url": s["url"]}
                    for s in ext_spec.get("sitelinks", [])
                ],
                "callouts": ext_spec.get("callouts", []),
                "structured_snippets": ext_spec.get("structured_snippets", []),
            }

        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "campaign": {
                "name": campaign_spec["name"],
                "status": campaign_spec.get("status", "PAUSED"),
                "advertising_channel_type": campaign_spec.get(
                    "advertising_channel_type", "SEARCH"
                ),
                "bidding_strategy": campaign_spec.get("bidding_strategy", {}),
                "budget": {
                    "name": budget_spec["name"],
                    "amount_micros": budget_spec["amount_micros"],
                    "delivery_method": budget_spec.get("delivery_method", "STANDARD"),
                },
                "network_settings": campaign_spec.get("network_settings", {}),
                "start_date": campaign_spec.get("start_date"),
                "end_date": campaign_spec.get("end_date"),
                "geo_targets": campaign_spec.get("geo_targets", []),
                "labels": campaign_spec.get("labels", []),
            },
            "ad_group_count": len(self._spec.get("ad_groups", [])),
            "ad_groups": ad_groups_plan,
            "extensions": extensions_plan,
        }

    # ---- MutationPlan abstract hooks (used in base.run() for validate-only path) ----

    def build_operations(self) -> list[Any]:
        """Collect ALL operations from all child writers for validate_only.

        The combined list is passed to validate_only() so we can validate
        the full set in one API call before committing to --apply.
        """
        campaign_writer = self._make_campaign_writer()
        campaign_ops = campaign_writer.build_operations()

        # Ad groups use the campaign's temp resource name (resolved in same batch)
        campaign_temp_rn = campaign_writer.temp_campaign_resource_name()
        ag_writer = self._make_ag_writer(campaign_temp_rn)
        ag_ops = ag_writer.build_operations()

        # Keywords + RSAs use each ad group's temp resource name
        kw_specs, rsa_specs = self._build_kw_rsa_specs(ag_writer)
        kw_writer = KeywordWriter(
            client=self.client,
            customer_id=self.customer_id,
            api_version=self.api_version,
            keyword_specs=kw_specs,
        )
        rsa_writer = RsaWriter(
            client=self.client,
            customer_id=self.customer_id,
            api_version=self.api_version,
            rsa_specs=rsa_specs,
        )
        kw_ops = kw_writer.build_operations()
        rsa_ops = rsa_writer.build_operations()

        ext_ops: list[Any] = []
        if self._spec.get("extensions"):
            ext_writer = ExtensionWriter(
                client=self.client,
                customer_id=self.customer_id,
                api_version=self.api_version,
                campaign_resource_name=campaign_temp_rn,
                extensions_spec=self._spec["extensions"],
            )
            ext_ops = ext_writer.build_operations()

        return campaign_ops + ag_ops + kw_ops + rsa_ops + ext_ops

    def validate_only(self, operations: list[Any]) -> list[str]:
        """Run all combined operations through GoogleAdsService with validate_only=True.

        SDK v30: validate_only / partial_failure live on the request message.
        """
        svc = self.client.get_service("GoogleAdsService", version=self.api_version)
        try:
            response = svc.mutate(
                request=_build_mutate_request(
                    self.client, self.customer_id, operations,
                    validate_only=True, partial_failure=True,
                ),
            )
        except Exception:
            raise
        return _extract_partial_failure_errors(response, self.client)

    def execute_mutate(self, operations: list[Any]) -> list[str]:
        """Not used directly — CampaignLauncher.run() overrides the base pipeline."""
        raise NotImplementedError(
            "CampaignLauncher overrides run() and does not use execute_mutate directly."
        )

    # ---- Overridden run(): sequential child-writer execution ----

    def run(self, db_conn: sqlite3.Connection, *, apply: bool) -> MutationResult:
        """Override the base run() to support sequential child execution on --apply.

        Dry-run path (apply=False): same as base — builds all ops, validates, prints
        plan, writes mutation_plans row, exits with status=dry_run.

        Apply path: executes child writers in dependency order, threading real
        resource names between steps.  Stops on first failure.
        """
        # Use the base class for the dry-run path (validate + print + log)
        result = super().run(db_conn, apply=False)

        if not apply:
            return result

        # Validation failed — base class already logged; surface it
        if result.status == STATUS_VALIDATION_FAILED:
            return result

        # --apply: run child writers in order, threading resource names
        return self._apply_in_order(db_conn, base_result=result)

    def _apply_in_order(
        self, db_conn: sqlite3.Connection, *, base_result: MutationResult
    ) -> MutationResult:
        """Execute child writers sequentially and collect resource names."""
        all_resource_names: list[str] = []
        errors: list[str] = []

        try:
            # Step 1: campaign + budget
            campaign_writer = self._make_campaign_writer()
            campaign_ops = campaign_writer.build_operations()
            campaign_rns = campaign_writer.execute_mutate(campaign_ops)
            all_resource_names.extend(campaign_rns)

            # Parse real campaign resource name from response
            campaign_rn = next(
                (rn for rn in campaign_rns if "/campaigns/" in rn),
                None,
            )
            if not campaign_rn:
                raise RuntimeError(
                    f"Campaign create did not return a campaign resource name. "
                    f"Got: {campaign_rns}"
                )

            # Step 2: ad groups
            ag_writer = self._make_ag_writer(campaign_rn)
            ag_ops = ag_writer.build_operations()
            ag_rns = ag_writer.execute_mutate(ag_ops)
            all_resource_names.extend(ag_rns)

            # Map ad group index → real resource name
            ag_rn_by_index = {
                idx: rn
                for idx, rn in enumerate(ag_rns)
                if "/adGroups/" in rn
            }

            # Step 3: keywords + RSAs (interleaved by ad group, one mutate each)
            kw_specs, rsa_specs = self._build_kw_rsa_specs_real(ag_rn_by_index)
            if kw_specs:
                kw_writer = KeywordWriter(
                    client=self.client,
                    customer_id=self.customer_id,
                    api_version=self.api_version,
                    keyword_specs=kw_specs,
                )
                kw_ops = kw_writer.build_operations()
                kw_rns = kw_writer.execute_mutate(kw_ops)
                all_resource_names.extend(kw_rns)

            if rsa_specs:
                rsa_writer = RsaWriter(
                    client=self.client,
                    customer_id=self.customer_id,
                    api_version=self.api_version,
                    rsa_specs=rsa_specs,
                )
                rsa_ops = rsa_writer.build_operations()
                rsa_rns = rsa_writer.execute_mutate(rsa_ops)
                all_resource_names.extend(rsa_rns)

            # Step 4: extensions (attached to campaign)
            if self._spec.get("extensions"):
                ext_writer = ExtensionWriter(
                    client=self.client,
                    customer_id=self.customer_id,
                    api_version=self.api_version,
                    campaign_resource_name=campaign_rn,
                    extensions_spec=self._spec["extensions"],
                )
                ext_ops = ext_writer.build_operations()
                ext_rns = ext_writer.execute_mutate(ext_ops)
                all_resource_names.extend(ext_rns)

            status = STATUS_APPLIED

        except Exception as exc:
            errors = [str(exc)]
            status = STATUS_APPLIED_WITH_ERRORS

        mark_mutation_plan_applied(
            db_conn,
            base_result.plan_id,
            apply_status=status,
            apply_errors=json.dumps(errors) if errors else None,
            mutated_resource_names=json.dumps(all_resource_names) if all_resource_names else None,
        )
        print(f"---- {status.upper()}: {len(all_resource_names)} resource(s) ----")
        return MutationResult(
            plan_id=base_result.plan_id,
            status=status,
            apply_errors=errors,
            mutated_resource_names=all_resource_names,
            plan_yaml=base_result.plan_yaml,
        )

    # ---- Child writer factories ----

    def _make_campaign_writer(self) -> CampaignWriter:
        return CampaignWriter(
            client=self.client,
            customer_id=self.customer_id,
            api_version=self.api_version,
            campaign_spec=self._spec["campaign"],
            source_finding_id=self.source_finding_id,
            source_spec_path=self.source_spec_path,
            operator=self.operator,
        )

    def _make_ag_writer(self, campaign_rn: str) -> AdGroupWriter:
        ag_specs = [
            {
                "name": ag["name"],
                "cpc_bid_micros": ag["cpc_bid_micros"],
                "status": ag.get("status", "ENABLED"),
            }
            for ag in self._spec.get("ad_groups", [])
        ]
        return AdGroupWriter(
            client=self.client,
            customer_id=self.customer_id,
            api_version=self.api_version,
            campaign_resource_name=campaign_rn,
            ad_group_specs=ag_specs,
            source_finding_id=self.source_finding_id,
            source_spec_path=self.source_spec_path,
            operator=self.operator,
        )

    def _build_kw_rsa_specs(
        self, ag_writer: AdGroupWriter
    ) -> tuple[list[dict], list[dict]]:
        """Build keyword and RSA spec groups using temp resource names."""
        kw_specs: list[dict] = []
        rsa_specs: list[dict] = []
        for idx, ag_spec in enumerate(self._spec.get("ad_groups", [])):
            ag_rn = ag_writer.temp_resource_name(idx)
            if ag_spec.get("keywords"):
                kw_specs.append(
                    {
                        "ad_group_resource_name": ag_rn,
                        "keywords": ag_spec["keywords"],
                    }
                )
            if ag_spec.get("rsas"):
                rsa_specs.append(
                    {
                        "ad_group_resource_name": ag_rn,
                        "rsas": ag_spec["rsas"],
                    }
                )
        return kw_specs, rsa_specs

    def _build_kw_rsa_specs_real(
        self, ag_rn_by_index: dict[int, str]
    ) -> tuple[list[dict], list[dict]]:
        """Build keyword and RSA spec groups using real resource names from apply response."""
        kw_specs: list[dict] = []
        rsa_specs: list[dict] = []
        for idx, ag_spec in enumerate(self._spec.get("ad_groups", [])):
            ag_rn = ag_rn_by_index.get(idx)
            if not ag_rn:
                continue
            if ag_spec.get("keywords"):
                kw_specs.append(
                    {
                        "ad_group_resource_name": ag_rn,
                        "keywords": ag_spec["keywords"],
                    }
                )
            if ag_spec.get("rsas"):
                rsa_specs.append(
                    {
                        "ad_group_resource_name": ag_rn,
                        "rsas": ag_spec["rsas"],
                    }
                )
        return kw_specs, rsa_specs
