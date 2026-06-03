"""KeywordPauseWriter -- pauses existing AdGroupCriterion rows (keywords).

Spec YAML (see specs/keyword_pause.schema.json for the full JSON Schema):

    writer: keyword_pause
    customer_id: "1234567890"
    pauses:
      - ad_group_id: "12345"
        criterion_id: "67890"
        keyword_text: "example keyword phrase"
        match_type: EXACT
        reason: "QS=0 with impressions"

Each pause sets ``status = PAUSED`` on the AdGroupCriterion identified by
``customers/{cid}/adGroupCriteria/{ad_group_id}~{criterion_id}``. Operations
batch through GoogleAdsService.mutate to share partial-failure handling with
sibling writers.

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
    schema_path = Path(__file__).parent.parent / "specs" / "keyword_pause.schema.json"
    with schema_path.open() as fh:
        return json.load(fh)


_SCHEMA = _load_schema()


def _validate_spec(spec: dict) -> None:
    """Validate spec dict against the JSON Schema. Raises ValidationError on failure."""
    jsonschema.validate(instance=spec, schema=_SCHEMA)


def _criterion_resource_name(customer_id: str, ad_group_id: str, criterion_id: str) -> str:
    """Return the canonical AdGroupCriterion resource name.

    Format: ``customers/{customer_id}/adGroupCriteria/{ad_group_id}~{criterion_id}``
    """
    return f"customers/{customer_id}/adGroupCriteria/{ad_group_id}~{criterion_id}"


class KeywordPauseWriter(MutationPlan):
    """Pauses one or more existing AdGroupCriterion rows.

    SDK v30 notes:
        - validate_only / partial_failure live on the request message.
        - Batch via GoogleAdsService.mutate so the partial-failure parser is
          shared with sibling writers.
        - update_mask path is "status" (proto-plus snake_case).
    """

    writer_name = "keyword_pause"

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

    # ---- MutationPlan hooks ----

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "pauses": [
                {
                    "ad_group_id": p["ad_group_id"],
                    "criterion_id": p["criterion_id"],
                    "keyword_text": p.get("keyword_text"),
                    "match_type": p.get("match_type"),
                    "reason": p.get("reason"),
                }
                for p in self._spec["pauses"]
            ],
            "target_status": "PAUSED",
        }

    def build_operations(self) -> list[Any]:
        ops: list[Any] = []
        for pause in self._spec["pauses"]:
            op = self.client.get_type("AdGroupCriterionOperation")
            criterion = op.update
            criterion.resource_name = _criterion_resource_name(
                self.customer_id, pause["ad_group_id"], pause["criterion_id"]
            )
            criterion.status = self.client.enums.AdGroupCriterionStatusEnum.PAUSED
            op.update_mask.paths.append("status")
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
