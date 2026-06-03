"""RsaWriter — adds Responsive Search Ads to ad groups.

Each RSA maps to an AdGroupAdOperation (create).  The ``ad_group`` field can be
a real resource name or a temporary resource name when composed inside a
CampaignLauncher batch.

Spec shape per RSA:
    ad_group_resource_name: str
    rsas:
      - headlines:     list[{text: str, pinned_field?: HEADLINE_1|2|3}]  # 3-15
        descriptions:  list[{text: str, pinned_field?: DESCRIPTION_1|2}] # 2-4
        path1: str     # optional display path segment
        path2: str     # optional display path segment
        final_urls:    list[str]

CLAUDE.md rule §8: responsive_search_ad.headlines is illegal as a SELECT field.
We never GAQL-query RSA sub-fields; we only write them.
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

# Reserved temp-ID range for this writer: -1000, -1001, -1002, ...
#
# Ad group ads do not set ``resource_name`` on create (nothing in the
# launcher batch references them), so no temp ID is actually assigned here.
# The range is reserved and documented so that if a future change needs to
# reference an ad from a sibling op it will not collide with budget (-1),
# campaign (-2), ad groups (-10..), criteria (-100..), or assets (-10000..).
# See campaigns.py for the full cross-writer map.
_TEMP_RSA_ID_START = -1000

# Pinned field string → proto enum attribute name
_PINNED_HEADLINE_MAP = {
    "HEADLINE_1": "HEADLINE_1",
    "HEADLINE_2": "HEADLINE_2",
    "HEADLINE_3": "HEADLINE_3",
}

_PINNED_DESCRIPTION_MAP = {
    "DESCRIPTION_1": "DESCRIPTION_1",
    "DESCRIPTION_2": "DESCRIPTION_2",
}


class RsaWriter(MutationPlan):
    """Adds Responsive Search Ads to ad groups.

    ``rsa_specs`` is a list of dicts, each with:
        ad_group_resource_name: str
        rsas: list[dict]
    """

    writer_name = "rsas"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        rsa_specs: list[dict],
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
        self._specs = rsa_specs

    def to_plan_dict(self) -> dict[str, Any]:
        groups = []
        for group in self._specs:
            rsas_summary = []
            for rsa in group.get("rsas", []):
                rsas_summary.append(
                    {
                        "headline_count": len(rsa.get("headlines", [])),
                        "description_count": len(rsa.get("descriptions", [])),
                        "final_urls": rsa.get("final_urls", []),
                        "path1": rsa.get("path1", ""),
                        "path2": rsa.get("path2", ""),
                    }
                )
            groups.append(
                {
                    "ad_group": group["ad_group_resource_name"],
                    "rsa_count": len(group.get("rsas", [])),
                    "rsas": rsas_summary,
                }
            )
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "rsa_groups": groups,
        }

    def build_operations(self) -> list[Any]:
        ops = []
        for group in self._specs:
            ag_rn = group["ad_group_resource_name"]
            for rsa_spec in group.get("rsas", []):
                op = self._build_rsa_op(ag_rn, rsa_spec)
                ops.append(op)
        return ops

    def _build_rsa_op(self, ad_group_rn: str, rsa_spec: dict) -> Any:
        op = self.client.get_type("AdGroupAdOperation")
        ad_group_ad = op.create
        ad_group_ad.ad_group = ad_group_rn
        ad_group_ad.status = self.client.enums.AdGroupAdStatusEnum.ENABLED

        ad = ad_group_ad.ad
        rsa = ad.responsive_search_ad

        for hl in rsa_spec.get("headlines", []):
            asset = self.client.get_type("AdTextAsset")
            asset.text = hl["text"]
            if hl.get("pinned_field"):
                asset.pinned_field = getattr(
                    self.client.enums.ServedAssetFieldTypeEnum,
                    _PINNED_HEADLINE_MAP[hl["pinned_field"]],
                )
            rsa.headlines.append(asset)

        for desc in rsa_spec.get("descriptions", []):
            asset = self.client.get_type("AdTextAsset")
            asset.text = desc["text"]
            if desc.get("pinned_field"):
                asset.pinned_field = getattr(
                    self.client.enums.ServedAssetFieldTypeEnum,
                    _PINNED_DESCRIPTION_MAP[desc["pinned_field"]],
                )
            rsa.descriptions.append(asset)

        if rsa_spec.get("path1"):
            rsa.path1 = rsa_spec["path1"]
        if rsa_spec.get("path2"):
            rsa.path2 = rsa_spec["path2"]

        for url in rsa_spec.get("final_urls", []):
            ad.final_urls.append(url)

        return op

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
