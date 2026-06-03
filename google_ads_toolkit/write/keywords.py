"""KeywordWriter — adds positive keywords to ad groups.

Each keyword maps to an AdGroupCriterionOperation (create).  The ``ad_group``
field can be a real resource name or a temporary resource name (e.g.
``customers/X/adGroups/-1``) when composed inside a CampaignLauncher batch.

Spec shape per keyword item:
    text: str
    match_type: EXACT | PHRASE | BROAD
    cpc_bid_micros: int | null   # overrides ad group default if set
    final_urls: list[str]        # optional landing page URLs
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

# Reserved temp-ID range for this writer: -100, -101, -102, ...
#
# Ad group criteria do not set ``resource_name`` on create (nothing in the
# launcher batch references them), so no temp ID is actually assigned here.
# The range is reserved and documented so that if a future change needs to
# reference a criterion from a sibling op it will not collide with budget
# (-1), campaign (-2), ad groups (-10..), RSAs (-1000..), or assets (-10000..).
# See campaigns.py for the full cross-writer map.
_TEMP_KW_ID_START = -100


class KeywordWriter(MutationPlan):
    """Adds positive keywords to one or more ad groups.

    ``keyword_specs`` is a list of dicts, each containing:
        ad_group_resource_name: str   — real or temp resource name of the target ad group
        keywords: list[dict]          — list of keyword dicts (text, match_type, ...)
    """

    writer_name = "keywords"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        keyword_specs: list[dict],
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
        self._specs = keyword_specs

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "keyword_groups": [
                {
                    "ad_group": s["ad_group_resource_name"],
                    "count": len(s.get("keywords", [])),
                    "keywords": [
                        {
                            "text": kw["text"],
                            "match_type": kw["match_type"],
                        }
                        for kw in s.get("keywords", [])
                    ],
                }
                for s in self._specs
            ],
        }

    def build_operations(self) -> list[Any]:
        ops = []
        for group in self._specs:
            ag_rn = group["ad_group_resource_name"]
            for kw in group.get("keywords", []):
                op = self.client.get_type("AdGroupCriterionOperation")
                criterion = op.create
                criterion.ad_group = ag_rn
                criterion.status = self.client.enums.AdGroupCriterionStatusEnum.ENABLED
                criterion.keyword.text = kw["text"]
                criterion.keyword.match_type = getattr(
                    self.client.enums.KeywordMatchTypeEnum, kw["match_type"]
                )
                if kw.get("cpc_bid_micros"):
                    criterion.cpc_bid_micros = kw["cpc_bid_micros"]
                for url in kw.get("final_urls", []):
                    criterion.final_urls.append(url)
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
