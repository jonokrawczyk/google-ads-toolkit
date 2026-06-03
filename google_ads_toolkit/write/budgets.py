"""BudgetUpdateWriter -- updates the daily amount on existing CampaignBudgets.

Spec YAML (see specs/budget_update.schema.json for the full JSON Schema):

    writer: budget_update
    customer_id: "1234567890"
    updates:
      - campaign_id: "23758949687"
        campaign_name: "Search | Manual CPC"
        new_amount_micros: 120000000
        note: "raise per budget review"
      - campaign_id: "23755778630"
        new_amount_micros: 75000000
        delivery_method: STANDARD

Each update resolves ``campaign_id -> campaign_budget resource_name`` via a
single GAQL call, then issues a CampaignBudgetOperation(update) that sets the
new amount. All operations are submitted as a batch through
``GoogleAdsService.mutate`` so we share the partial-failure shape with every
other writer.

All mutate calls go through MutationPlan.run(). Never call service.mutate_*
outside of execute_mutate().
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema

from google_ads_toolkit.write.base import MutationPlan
from google_ads_toolkit.write.campaigns import (
    _build_mutate_request,
    _collect_resource_names,
    _extract_partial_failure_errors,
)

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient


def _load_schema() -> dict:
    schema_path = Path(__file__).parent.parent / "specs" / "budget_update.schema.json"
    with schema_path.open() as fh:
        return json.load(fh)


_SCHEMA = _load_schema()


def _validate_spec(spec: dict) -> None:
    """Validate spec dict against the JSON Schema. Raises ValidationError on failure."""
    jsonschema.validate(instance=spec, schema=_SCHEMA)


class BudgetUpdateWriter(MutationPlan):
    """Updates daily amounts on one or more existing CampaignBudgets.

    Resolution:
        For each update item we run a GAQL query to map
        ``campaign_id -> campaign.campaign_budget`` (the budget resource name).
        The resolved resource name lives on the operation under update_mask.

    SDK v30 notes:
        - validate_only / partial_failure live on the request message.
        - Batch via GoogleAdsService.mutate so the partial-failure parser is
          shared with sibling writers.
        - update_mask paths follow proto-plus field names ("amount_micros").
    """

    writer_name = "budget_update"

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
        self._spec = spec
        # Populated lazily during build_operations.
        self._resolved_budget_rns: dict[str, str] = {}

    # ---- MutationPlan hooks ----

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "updates": [
                {
                    "campaign_id": u["campaign_id"],
                    "campaign_name": u.get("campaign_name"),
                    "new_amount_micros": u["new_amount_micros"],
                    "delivery_method": u.get("delivery_method"),
                    "note": u.get("note"),
                }
                for u in self._spec["updates"]
            ],
        }

    def _resolve_budget_resource_names(self) -> dict[str, str]:
        """Run a single GAQL query mapping campaign_id -> campaign_budget RN.

        Returns {campaign_id: resource_name}. Missing campaigns raise
        ValueError loudly so the operator notices before validate_only burns
        a roundtrip.
        """
        if self._resolved_budget_rns:
            return self._resolved_budget_rns

        campaign_ids = [u["campaign_id"] for u in self._spec["updates"]]
        # GAQL forbids OR; use IN(...).
        ids_in = ", ".join(campaign_ids)
        query = (
            "SELECT campaign.id, campaign.campaign_budget "
            f"FROM campaign WHERE campaign.id IN ({ids_in})"
        )
        svc = self.client.get_service("GoogleAdsService", version=self.api_version)
        req = self.client.get_type("SearchGoogleAdsRequest")
        req.customer_id = self.customer_id
        req.query = query
        response = svc.search(request=req)

        resolved: dict[str, str] = {}
        for row in response:
            cid = str(getattr(row.campaign, "id", "") or "")
            rn = getattr(row.campaign, "campaign_budget", "") or ""
            if cid and rn:
                resolved[cid] = rn

        missing = [cid for cid in campaign_ids if cid not in resolved]
        if missing:
            raise ValueError(
                f"Could not resolve campaign_budget resource_name for campaign_id(s): {missing}"
            )

        self._resolved_budget_rns = resolved
        return resolved

    def build_operations(self) -> list[Any]:
        resolved = self._resolve_budget_resource_names()
        ops: list[Any] = []
        for update in self._spec["updates"]:
            cid = update["campaign_id"]
            rn = resolved[cid]
            op = self.client.get_type("CampaignBudgetOperation")
            budget = op.update
            budget.resource_name = rn
            budget.amount_micros = update["new_amount_micros"]
            paths = ["amount_micros"]
            if update.get("delivery_method"):
                budget.delivery_method = getattr(
                    self.client.enums.BudgetDeliveryMethodEnum,
                    update["delivery_method"],
                )
                paths.append("delivery_method")
            for p in paths:
                op.update_mask.paths.append(p)
            ops.append(op)
        return ops

    def validate_only(self, operations: list[Any]) -> list[str]:
        """SDK v30: route through GoogleAdsService.mutate with a request object."""
        svc = self.client.get_service("GoogleAdsService", version=self.api_version)
        try:
            response = svc.mutate(
                request=_build_mutate_request(
                    self.client,
                    self.customer_id,
                    operations,
                    validate_only=True,
                    partial_failure=True,
                ),
            )
        except Exception:
            raise
        return _extract_partial_failure_errors(response, self.client)

    def execute_mutate(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service("GoogleAdsService", version=self.api_version)
        response = svc.mutate(
            request=_build_mutate_request(
                self.client,
                self.customer_id,
                operations,
                validate_only=False,
                partial_failure=True,
            ),
        )
        return _collect_resource_names(response)
