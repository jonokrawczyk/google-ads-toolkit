"""AdGroupWriter — creates ad groups under a campaign.

Accepts a list of ad group sub-specs (the ``ad_groups`` key from a campaign_launch
spec, minus their ``keywords`` and ``rsas`` children — those are handled by
KeywordWriter and RsaWriter).

When used inside CampaignLauncher the campaign resource name will be a temporary
resource name resolved by a preceding CampaignOperation in the same mutate batch.
When used standalone the caller passes a real campaign resource name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from google_ads_toolkit.write.base import MutationPlan
from google_ads_toolkit.write.campaigns import (
    _build_mutate_request,
    _collect_resource_names,
    _extract_partial_failure_errors,
)

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient

# Temp-ID range owned by this writer: -10, -11, -12, ...
#
# Every temp resource ID in a single GoogleAdsService.mutate batch must be
# unique across all entity types. CampaignLauncher reserves dedicated ranges
# per writer so they never collide. See campaigns.py for the full map.
_TEMP_AG_ID_START = -10


class AdGroupWriter(MutationPlan):
    """Creates one or more ad groups under a campaign.

    ``ad_group_specs`` is a list of dicts with keys: name, cpc_bid_micros, status.
    ``campaign_resource_name`` may be a real resource name or a temporary one
    (e.g. ``customers/X/campaigns/-1``) when this writer is composed inside a
    CampaignLauncher batch.
    """

    writer_name = "ad_groups"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        campaign_resource_name: str,
        ad_group_specs: list[dict],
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
        self._campaign_rn = campaign_resource_name
        self._specs = ad_group_specs

    def temp_resource_name(self, index: int) -> str:
        """Return the temporary resource name for ad group at position ``index``."""
        temp_id = _TEMP_AG_ID_START - index
        return f"customers/{self.customer_id}/adGroups/{temp_id}"

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "campaign": self._campaign_rn,
            "ad_groups": [
                {
                    "name": s["name"],
                    "cpc_bid_micros": s["cpc_bid_micros"],
                    "status": s.get("status", "ENABLED"),
                }
                for s in self._specs
            ],
        }

    def build_operations(self) -> list[Any]:
        ops = []
        for idx, spec in enumerate(self._specs):
            op = self.client.get_type("AdGroupOperation")
            ag = op.create
            ag.resource_name = self.temp_resource_name(idx)
            ag.name = spec["name"]
            ag.campaign = self._campaign_rn
            ag.cpc_bid_micros = spec["cpc_bid_micros"]
            status_str = spec.get("status", "ENABLED")
            ag.status = getattr(self.client.enums.AdGroupStatusEnum, status_str)
            ops.append(op)
        return ops

    def validate_only(self, operations: list[Any]) -> list[str]:
        """SDK v30: route through GoogleAdsService.mutate with a request object."""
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
        svc = self.client.get_service("GoogleAdsService", version=self.api_version)
        response = svc.mutate(
            request=_build_mutate_request(
                self.client, self.customer_id, operations,
                validate_only=False, partial_failure=True,
            ),
        )
        return _collect_resource_names(response)
