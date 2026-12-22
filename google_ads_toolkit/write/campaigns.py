"""CampaignWriter and PauseWriter — create a Search campaign + budget, or pause a campaign.

CampaignWriter takes a campaign sub-spec (the ``campaign`` key from a
campaign_launch spec) and produces two operations batched into a single
``GoogleAdsService.mutate`` call via temporary resource names:

    1. CampaignBudgetOperation (create)
    2. CampaignOperation (create, linking to budget via temp resource name)

The campaign is always created PAUSED unless the spec explicitly sets
``status: ENABLED``. This is a hard safety rail — the operator must be
deliberate about enabling.

PauseWriter sets an existing campaign to PAUSED status.  It is used by the
``gads write campaign pause`` CLI command.

Both classes inherit MutationPlan and go through the full dry-run pipeline.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from google_ads_toolkit.write.base import MutationPlan

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient

# Temporary resource name IDs for intra-request linking.
#
# The Google Ads API requires every temporary resource ID in a single
# GoogleAdsService.mutate batch to be unique across ALL entity types — not
# just unique within its own type. If two operations in the same batch use
# the same negative integer the whole batch is rejected with
# "Creating more than one resource with the same temp ID is not allowed."
#
# Temp-ID ranges owned by CampaignLauncher's child writers (keep these
# non-overlapping — if you add a new writer with temp IDs, pick an unused
# range and document it here):
#
#   campaigns.py            budget:        -1
#                           campaign:      -2
#   ad_groups.py            ad groups:     -10, -11, -12, ...
#   keywords.py             criteria:      -100, -101, ...
#   rsas.py                 ad group ads:  -1000, -1001, ...
#   extensions.py           assets:        -10000, -10001, ...
_TEMP_BUDGET_ID = "-1"
_TEMP_CAMPAIGN_ID = "-2"


def _temp_resource_name(customer_id: str, entity: str, temp_id: str) -> str:
    """Build a temporary resource name for intra-request linking.

    The Google Ads API resolves temp resource names within a single mutate call.
    Format: ``customers/{customer_id}/{entity}/{negative_integer}``
    """
    return f"customers/{customer_id}/{entity}/{temp_id}"


class CampaignWriter(MutationPlan):
    """Creates a campaign budget and a Search campaign in one mutate call.

    Accepts the ``campaign`` sub-dict from a campaign_launch spec.  The caller
    (usually CampaignLauncher) is responsible for schema validation before
    constructing this writer.

    The campaign is created with status=PAUSED unless the spec explicitly sets
    ``status: ENABLED``.  This is enforced here as a second safety layer even
    if the caller skips validation.
    """

    writer_name = "campaigns"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        campaign_spec: dict,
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
        self._spec = campaign_spec
        # Enforce PAUSED default — never accidentally enable on create.
        self._status = campaign_spec.get("status", "PAUSED")

    # ---- temp resource names for callers to reference ----

    def temp_budget_resource_name(self) -> str:
        """Return the temp resource name used for the budget in this plan.

        CampaignLauncher reads this to thread budget → campaign without a
        round-trip to the API.
        """
        return _temp_resource_name(self.customer_id, "campaignBudgets", _TEMP_BUDGET_ID)

    def temp_campaign_resource_name(self) -> str:
        """Return the temp resource name used for the campaign in this plan."""
        return _temp_resource_name(self.customer_id, "campaigns", _TEMP_CAMPAIGN_ID)

    # ---- MutationPlan hooks ----

    def to_plan_dict(self) -> dict[str, Any]:
        """Summarise budget + campaign intent for operator review."""
        budget = self._spec["budget"]
        ns = self._spec.get("network_settings", {})
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "campaign": {
                "name": self._spec["name"],
                "status": self._status,
                "advertising_channel_type": self._spec.get(
                    "advertising_channel_type", "SEARCH"
                ),
                "bidding_strategy": self._spec.get("bidding_strategy", {}),
                "budget": {
                    "name": budget["name"],
                    "amount_micros": budget["amount_micros"],
                    "delivery_method": budget.get("delivery_method", "STANDARD"),
                },
                "network_settings": {
                    "target_google_search": ns.get("target_google_search", True),
                    "target_search_network": ns.get("target_search_network", False),
                    "target_content_network": ns.get("target_content_network", False),
                    "target_partner_search_network": ns.get(
                        "target_partner_search_network", False
                    ),
                },
                "start_date": self._spec.get("start_date"),
                "end_date": self._spec.get("end_date"),
                "geo_targets": self._spec.get("geo_targets", []),
                "labels": self._spec.get("labels", []),
            },
        }

    def build_operations(self) -> list[Any]:
        """Build [CampaignBudgetOperation, CampaignOperation] using a temp resource name."""
        budget_op = self._build_budget_op()
        campaign_op = self._build_campaign_op()
        return [budget_op, campaign_op]

    def _build_budget_op(self) -> Any:
        budget_spec = self._spec["budget"]
        op = self.client.get_type("CampaignBudgetOperation")
        budget = op.create
        budget.resource_name = self.temp_budget_resource_name()
        budget.name = budget_spec["name"]
        budget.amount_micros = budget_spec["amount_micros"]
        delivery_str = budget_spec.get("delivery_method", "STANDARD")
        budget.delivery_method = getattr(
            self.client.enums.BudgetDeliveryMethodEnum, delivery_str
        )
        return op

    def _build_campaign_op(self) -> Any:
        op = self.client.get_type("CampaignOperation")
        campaign = op.create
        campaign.resource_name = self.temp_campaign_resource_name()
        campaign.name = self._spec["name"]
        campaign.advertising_channel_type = getattr(
            self.client.enums.AdvertisingChannelTypeEnum,
            self._spec.get("advertising_channel_type", "SEARCH"),
        )
        campaign.status = getattr(self.client.enums.CampaignStatusEnum, self._status)
        campaign.campaign_budget = self.temp_budget_resource_name()
        # EU political advertising declaration — required field on campaign
        # create. The toolkit is B2B SaaS only (CLAUDE.md §10) so we always
        # declare "does not contain". Leaving it unset trips
        # "contains_eu_political_advertising: required field was not present"
        # at validate time. Out of temp-ID scope but blocking the validation,
        # so fixed as an infrastructure unblock.
        try:
            campaign.contains_eu_political_advertising = (
                self.client.enums.EuPoliticalAdvertisingStatusEnum.DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING
            )
        except AttributeError:
            # Older API versions may not expose this enum; fall back silently.
            pass

        # Bidding strategy
        bidding = self._spec.get("bidding_strategy", {})
        btype = bidding.get("type", "manual_cpc")
        if btype == "manual_cpc":
            campaign.manual_cpc.enhanced_cpc_enabled = bidding.get("enhanced_cpc", False)
        elif btype == "target_spend":
            target_spend = campaign.target_spend
            if bidding.get("target_spend_micros"):
                target_spend.target_spend_micros = bidding["target_spend_micros"]
        elif btype == "target_cpa":
            campaign.target_cpa.target_cpa_micros = bidding.get("target_cpa_micros", 0)

        # Network settings
        ns = self._spec.get("network_settings", {})
        campaign.network_settings.target_google_search = ns.get("target_google_search", True)
        campaign.network_settings.target_search_network = ns.get("target_search_network", False)
        campaign.network_settings.target_content_network = ns.get("target_content_network", False)
        campaign.network_settings.target_partner_search_network = ns.get(
            "target_partner_search_network", False
        )

        # Dates
        if self._spec.get("start_date"):
            campaign.start_date_time = f"{self._spec['start_date']} 00:00:00"
        if self._spec.get("end_date"):
            campaign.end_date_time = f"{self._spec['end_date']} 23:59:59"

        return op

    def validate_only(self, operations: list[Any]) -> list[str]:
        """Run both ops through GoogleAdsService with validate_only=True."""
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
        """Execute the batched mutate and return created resource names."""
        svc = self.client.get_service("GoogleAdsService", version=self.api_version)
        response = svc.mutate(
            request=_build_mutate_request(
                self.client, self.customer_id, operations,
                validate_only=False, partial_failure=True,
            ),
        )
        return _collect_resource_names(response)


class PauseWriter(MutationPlan):
    """Sets a campaign to PAUSED status.

    Used by the ``gads write campaign pause`` command and by the launcher when
    rolling back a failed apply.
    """

    writer_name = "campaign_pause"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        campaign_id: str,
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
        self._campaign_id = campaign_id

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "campaign_id": self._campaign_id,
            "target_status": "PAUSED",
        }

    def build_operations(self) -> list[Any]:
        svc = self.client.get_service("CampaignService", version=self.api_version)
        op = self.client.get_type("CampaignOperation")
        campaign = op.update
        campaign.resource_name = svc.campaign_path(self.customer_id, self._campaign_id)
        campaign.status = self.client.enums.CampaignStatusEnum.PAUSED
        op.update_mask.paths.append("status")
        return [op]

    def validate_only(self, operations: list[Any]) -> list[str]:
        """SDK v30: route through GoogleAdsService.mutate with a request object.

        The v30 client does not accept ``validate_only`` / ``partial_failure``
        as direct keyword arguments on ``mutate()``; those live on the request
        message (``MutateGoogleAdsRequest``).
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
        svc = self.client.get_service("GoogleAdsService", version=self.api_version)
        response = svc.mutate(
            request=_build_mutate_request(
                self.client, self.customer_id, operations,
                validate_only=False, partial_failure=True,
            ),
        )
        return _collect_resource_names(response)


# ---- helpers shared by sibling modules ----


def _build_mutate_request(
    client: Any,
    customer_id: str,
    operations: list[Any],
    *,
    validate_only: bool,
    partial_failure: bool,
) -> Any:
    """Build a ``MutateGoogleAdsRequest`` for ``GoogleAdsService.mutate``.

    SDK v30 does not accept ``validate_only`` / ``partial_failure`` as direct
    keyword arguments on ``mutate()`` — they must be set on the request
    message. Callers that need those flags must build a request here.
    """
    req = client.get_type("MutateGoogleAdsRequest")
    req.customer_id = customer_id
    req.validate_only = validate_only
    req.partial_failure = partial_failure
    for mo in _wrap_as_mutate_ops(client, operations):
        req.mutate_operations.append(mo)
    return req


def _wrap_as_mutate_ops(client: Any, operations: list[Any]) -> list[Any]:
    """Wrap typed operation objects into MutateOperation wrappers for GoogleAdsService.mutate.

    GoogleAdsService.mutate expects a list of MutateOperation, each containing
    exactly one of campaign_budget_operation, campaign_operation, etc.

    SDK v30 note: proto-plus messages do not expose ``CopyFrom``; direct
    attribute assignment is the supported pattern.  Assigning a proto-plus
    message to a proto-plus oneof field copies the fields in and activates
    the correct oneof branch.
    """
    field_by_op_type = {
        "CampaignBudgetOperation": "campaign_budget_operation",
        "CampaignOperation": "campaign_operation",
        "AdGroupOperation": "ad_group_operation",
        "AdGroupCriterionOperation": "ad_group_criterion_operation",
        "AdGroupAdOperation": "ad_group_ad_operation",
        "CampaignAssetOperation": "campaign_asset_operation",
        "CustomerAssetOperation": "customer_asset_operation",
        "AssetOperation": "asset_operation",
    }
    wrapped = []
    for op in operations:
        mo = client.get_type("MutateOperation")
        op_type = type(op).__name__
        field = field_by_op_type.get(op_type)
        if field is None:
            raise ValueError(f"Unsupported operation type for MutateOperation wrap: {op_type}")
        setattr(mo, field, op)
        wrapped.append(mo)
    return wrapped


def _extract_partial_failure_errors(response: Any, client: Any = None) -> list[str]:
    """Pull partial_failure_error details out of a mutate response.

    SDK v30 no longer exports ``GoogleAdsFailure`` from
    ``google.ads.googleads.errors``; it must be fetched via
    ``client.get_type("GoogleAdsFailure")``. If ``client`` is not provided we
    fall back to the legacy import path for backwards compatibility with
    callers that have not been updated.
    """
    errors: list[str] = []
    pfe = getattr(response, "partial_failure_error", None)
    if pfe is None:
        return errors
    if not pfe.code:
        return errors
    for detail in pfe.details:
        try:
            if client is not None:
                failure = client.get_type("GoogleAdsFailure")
            else:
                from google.ads.googleads.errors import GoogleAdsFailure  # type: ignore

                failure = GoogleAdsFailure()
            # proto-plus messages parse via .deserialize() classmethod; also
            # support raw protobuf messages which use ParseFromString().
            if hasattr(type(failure), "deserialize"):
                failure = type(failure).deserialize(detail.value)
            else:
                failure.ParseFromString(detail.value)
            for error in failure.errors:
                errors.append(str(error.message))
        except Exception as exc:
            errors.append(f"partial_failure detail parse error: {exc}")
    return errors


def _collect_resource_names(response: Any) -> list[str]:
    """Collect resource names from a GoogleAdsService.mutate response."""
    names: list[str] = []
    for result in getattr(response, "mutate_operation_responses", []):
        for attr in (
            "campaign_budget_result",
            "campaign_result",
            "ad_group_result",
            "ad_group_criterion_result",
            "ad_group_ad_result",
            "campaign_asset_result",
            "customer_asset_result",
            "asset_result",
        ):
            inner = getattr(result, attr, None)
            if inner and getattr(inner, "resource_name", None):
                names.append(inner.resource_name)
    return names
