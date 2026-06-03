"""ExtensionWriter — creates assets and attaches them at the campaign level.

Supports:
    sitelink   — text, url, optional line1/line2 descriptions
    callout    — plain text string
    structured_snippet — header enum + values list

Pipeline:
    1. Build AssetOperation(s) (create each asset)
    2. Build CampaignAssetOperation(s) (link asset to campaign)
    Both are submitted as a single batch via GoogleAdsService.mutate using
    temporary resource names to thread asset → campaign_asset.

Attachment level defaults to CAMPAIGN.  Customer- or ad-group-level attachment
is not implemented here; those are handled separately when needed.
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

# Temp-ID range owned by this writer: -10000, -10001, -10002, ...
#
# Every temp resource ID in a single GoogleAdsService.mutate batch must be
# unique across all entity types. CampaignLauncher reserves dedicated ranges
# per writer so they never collide. See campaigns.py for the full map.
# Assets MUST have temp resource names set because CampaignAsset ops link to
# them within the same batch via asset = <temp_rn>.
_TEMP_ASSET_ID_START = -10000

_ASSET_TYPE_FIELD = {
    "sitelink": "sitelink_asset",
    "callout": "callout_asset",
    "structured_snippet": "structured_snippet_asset",
}


class ExtensionWriter(MutationPlan):
    """Creates extension assets and attaches them to a campaign.

    ``extensions_spec`` is the ``extensions`` sub-dict from a campaign_launch spec:
        sitelinks: list[{text, url, line1?, line2?}]
        callouts:  list[str]
        structured_snippets: list[{header, values}]

    ``campaign_resource_name`` may be a real resource name or a temporary one
    when composed inside CampaignLauncher.
    """

    writer_name = "extensions"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        campaign_resource_name: str,
        extensions_spec: dict,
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
        self._spec = extensions_spec

    def to_plan_dict(self) -> dict[str, Any]:
        spec = self._spec
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "campaign": self._campaign_rn,
            "sitelink_count": len(spec.get("sitelinks", [])),
            "callout_count": len(spec.get("callouts", [])),
            "structured_snippet_count": len(spec.get("structured_snippets", [])),
            "sitelinks": [
                {"text": s["text"], "url": s["url"]} for s in spec.get("sitelinks", [])
            ],
            "callouts": spec.get("callouts", []),
            "structured_snippets": spec.get("structured_snippets", []),
        }

    def build_operations(self) -> list[Any]:
        """Return interleaved [AssetOperation, CampaignAssetOperation] pairs.

        Each pair uses a temporary resource name on the AssetOperation so the
        CampaignAssetOperation can reference it in the same mutate batch.
        """
        ops: list[Any] = []
        # Start one above _TEMP_ASSET_ID_START so the pre-decrement below
        # lands exactly on _TEMP_ASSET_ID_START for the first asset.
        temp_counter = [_TEMP_ASSET_ID_START + 1]

        def next_temp_rn() -> str:
            temp_counter[0] -= 1
            return f"customers/{self.customer_id}/assets/{temp_counter[0]}"

        spec = self._spec

        for sl in spec.get("sitelinks", []):
            asset_rn = next_temp_rn()
            ops.append(self._sitelink_asset_op(asset_rn, sl))
            ops.append(self._campaign_asset_op(asset_rn, "SITELINK"))

        for text in spec.get("callouts", []):
            asset_rn = next_temp_rn()
            ops.append(self._callout_asset_op(asset_rn, text))
            ops.append(self._campaign_asset_op(asset_rn, "CALLOUT"))

        for snippet in spec.get("structured_snippets", []):
            asset_rn = next_temp_rn()
            ops.append(self._snippet_asset_op(asset_rn, snippet))
            ops.append(self._campaign_asset_op(asset_rn, "STRUCTURED_SNIPPET"))

        return ops

    # ---- asset op builders ----

    def _sitelink_asset_op(self, resource_name: str, spec: dict) -> Any:
        op = self.client.get_type("AssetOperation")
        asset = op.create
        asset.resource_name = resource_name
        asset.sitelink_asset.link_text = spec["text"]
        # SitelinkAsset has no link_url/final_urls field. The destination URL
        # lives on the parent Asset.final_urls repeated field.
        asset.final_urls.append(spec["url"])
        if spec.get("line1"):
            asset.sitelink_asset.description1 = spec["line1"]
        if spec.get("line2"):
            asset.sitelink_asset.description2 = spec["line2"]
        return op

    def _callout_asset_op(self, resource_name: str, text: str) -> Any:
        op = self.client.get_type("AssetOperation")
        asset = op.create
        asset.resource_name = resource_name
        asset.callout_asset.callout_text = text
        return op

    def _snippet_asset_op(self, resource_name: str, spec: dict) -> Any:
        op = self.client.get_type("AssetOperation")
        asset = op.create
        asset.resource_name = resource_name
        snippet = asset.structured_snippet_asset
        snippet.header = spec["header"]
        for val in spec.get("values", []):
            snippet.values.append(val)
        return op

    def _campaign_asset_op(self, asset_resource_name: str, field_type_str: str) -> Any:
        op = self.client.get_type("CampaignAssetOperation")
        ca = op.create
        ca.asset = asset_resource_name
        ca.campaign = self._campaign_rn
        ca.field_type = getattr(
            self.client.enums.AssetFieldTypeEnum, field_type_str
        )
        return op

    # ---- MutationPlan pipeline ----

    def validate_only(self, operations: list[Any]) -> list[str]:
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
