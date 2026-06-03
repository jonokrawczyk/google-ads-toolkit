"""SharedSetWriter -- creates, updates, attaches, or detaches shared negative keyword lists.

Spec YAML (see specs/shared_sets.schema.json for the full JSON Schema):

    writer: shared_sets
    action: create
    name: "Search -- shared negatives"
    type: NEGATIVE_KEYWORDS
    shared_set_id: null
    attach_to_campaigns:
      - "1234567890"
    initial_criteria:
      - text: "plaintiff"
        match_type: EXACT

Actions:
    create  -- SharedSetService.mutate_shared_sets (CREATE), then optionally
               SharedCriterionService.mutate_shared_criteria with initial_criteria.
    update  -- SharedSetService.mutate_shared_sets (UPDATE) with update_mask.
    attach  -- CampaignSharedSetService.mutate_campaign_shared_sets (CREATE per campaign).
    detach  -- CampaignSharedSetService.mutate_campaign_shared_sets (REMOVE per campaign).

All mutate calls go through MutationPlan.run(). Never call service.mutate_*
outside of execute_mutate().
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema

from google_ads_toolkit.db.snapshot import upsert_dim_generic
from google_ads_toolkit.write.base import MutationPlan
from google_ads_toolkit.write.negatives import _build_service_request

if TYPE_CHECKING:
    import sqlite3

    from google.ads.googleads.client import GoogleAdsClient


def _load_schema() -> dict:
    schema_path = Path(__file__).parent.parent / "specs" / "shared_sets.schema.json"
    with schema_path.open() as fh:
        return json.load(fh)


_SCHEMA = _load_schema()


def _validate_spec(spec: dict) -> None:
    jsonschema.validate(instance=spec, schema=_SCHEMA)


def _match_type_enum(client: Any, version: str, match_type_str: str) -> Any:
    """Return the proto enum value for a match type string.

    SDK v30: ``client.enums.KeywordMatchTypeEnum`` is already the enum class
    (via the _EnumGetter proto-plus unwrap). The extra ``.KeywordMatchType``
    hop raised AttributeError under google-ads 30.0.0.
    """
    return getattr(client.enums.KeywordMatchTypeEnum, match_type_str)


class SharedSetWriter(MutationPlan):
    """Creates, updates, attaches, or detaches a shared negative keyword list.

    The writer supports four actions controlled by spec["action"]:
    - create: build a new shared set (optionally with seed criteria and campaign attachments).
    - update: rename or change the type of an existing shared set.
    - attach: link an existing shared set to one or more campaigns.
    - detach: remove the link between a shared set and one or more campaigns.
    """

    writer_name = "shared_sets"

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
        self._action = spec["action"]

    def to_plan_dict(self) -> dict[str, Any]:
        """Return the spec plus the resolved customer_id. No secrets."""
        d: dict[str, Any] = {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "action": self._action,
        }
        for key in ("name", "type", "shared_set_id", "attach_to_campaigns", "initial_criteria"):
            if key in self._spec and self._spec[key] is not None:
                d[key] = self._spec[key]
        return d

    def build_operations(self) -> list[Any]:
        """Build the primary operations list for validate_only and execute_mutate."""
        action = self._action
        if action == "create":
            return self._build_create_ops()
        if action == "update":
            return self._build_update_ops()
        if action == "attach":
            return self._build_attach_ops()
        if action == "detach":
            return self._build_detach_ops()
        raise ValueError(f"Unknown action: {action!r}")

    def _shared_set_resource_name(self, shared_set_id: str) -> str:
        return self.client.get_service(
            "SharedSetService", version=self.api_version
        ).shared_set_path(self.customer_id, shared_set_id)

    def _build_create_ops(self) -> list[Any]:
        op = self.client.get_type("SharedSetOperation")
        ss = op.create
        ss.name = self._spec["name"]
        # SDK v30: drop the inner enum hop — ``client.enums.SharedSetTypeEnum``
        # is already the enum class for use_proto_plus=True clients.
        ss.type_ = getattr(self.client.enums.SharedSetTypeEnum, self._spec["type"])
        return [op]

    def _build_update_ops(self) -> list[Any]:
        op = self.client.get_type("SharedSetOperation")
        ss = op.update
        ss.resource_name = self._shared_set_resource_name(self._spec["shared_set_id"])
        field_mask_paths = []
        if self._spec.get("name"):
            ss.name = self._spec["name"]
            field_mask_paths.append("name")
        if self._spec.get("type"):
            # SDK v30: drop the inner enum hop.
            ss.type_ = getattr(self.client.enums.SharedSetTypeEnum, self._spec["type"])
            field_mask_paths.append("type")
        from google.protobuf import field_mask_pb2  # type: ignore

        op.update_mask.CopyFrom(field_mask_pb2.FieldMask(paths=field_mask_paths))
        return [op]

    def _build_attach_ops(self) -> list[Any]:
        campaigns = self._spec.get("attach_to_campaigns") or []
        shared_set_id = self._spec["shared_set_id"]
        ops = []
        for campaign_id in campaigns:
            op = self.client.get_type("CampaignSharedSetOperation")
            css = op.create
            css.campaign = self.client.get_service(
                "CampaignService", version=self.api_version
            ).campaign_path(self.customer_id, campaign_id)
            css.shared_set = self._shared_set_resource_name(shared_set_id)
            ops.append(op)
        return ops

    def _build_detach_ops(self) -> list[Any]:
        campaigns = self._spec.get("attach_to_campaigns") or []
        shared_set_id = self._spec["shared_set_id"]
        ops = []
        svc = self.client.get_service(
            "CampaignSharedSetService", version=self.api_version
        )
        for campaign_id in campaigns:
            op = self.client.get_type("CampaignSharedSetOperation")
            op.remove = svc.campaign_shared_set_path(
                self.customer_id, campaign_id, shared_set_id
            )
            ops.append(op)
        return ops

    def validate_only(self, operations: list[Any]) -> list[str]:
        """Call the service with validate_only=True. Returns partial_failure errors as strings."""
        action = self._action
        if action in ("create", "update"):
            return self._validate_shared_set(operations)
        if action in ("attach", "detach"):
            return self._validate_campaign_shared_set(operations)
        return []

    def _validate_shared_set(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service("SharedSetService", version=self.api_version)
        try:
            response = svc.mutate_shared_sets(
                request=_build_service_request(
                    self.client,
                    "MutateSharedSetsRequest",
                    self.customer_id,
                    operations,
                    validate_only=True,
                    partial_failure=True,
                ),
            )
        except Exception:
            raise
        return _extract_partial_failure_errors(response, self.client)

    def _validate_campaign_shared_set(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service(
            "CampaignSharedSetService", version=self.api_version
        )
        try:
            response = svc.mutate_campaign_shared_sets(
                request=_build_service_request(
                    self.client,
                    "MutateCampaignSharedSetsRequest",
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
        """Execute the mutate. Returns created/updated resource_names."""
        action = self._action
        if action == "create":
            return self._execute_create(operations)
        if action == "update":
            return self._execute_update(operations)
        if action in ("attach", "detach"):
            return self._execute_campaign_shared_set(operations)
        raise ValueError(f"Unknown action: {action!r}")

    def _execute_create(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service("SharedSetService", version=self.api_version)
        response = svc.mutate_shared_sets(
            request=_build_service_request(
                self.client,
                "MutateSharedSetsRequest",
                self.customer_id,
                operations,
                validate_only=False,
                partial_failure=True,
            ),
        )
        resource_names = [r.resource_name for r in response.results if r.resource_name]

        # Seed initial_criteria in a second mutate call inside execute_mutate
        initial_criteria = self._spec.get("initial_criteria") or []
        if initial_criteria and resource_names:
            new_resource_name = resource_names[0]
            crit_svc = self.client.get_service(
                "SharedCriterionService", version=self.api_version
            )
            crit_ops = []
            for neg in initial_criteria:
                op = self.client.get_type("SharedCriterionOperation")
                criterion = op.create
                criterion.shared_set = new_resource_name
                criterion.keyword.text = neg["text"]
                criterion.keyword.match_type = _match_type_enum(
                    self.client, self.api_version, neg["match_type"]
                )
                crit_ops.append(op)
            crit_response = crit_svc.mutate_shared_criteria(
                request=_build_service_request(
                    self.client,
                    "MutateSharedCriteriaRequest",
                    self.customer_id,
                    crit_ops,
                    validate_only=False,
                    partial_failure=True,
                ),
            )
            for r in crit_response.results:
                if r.resource_name:
                    resource_names.append(r.resource_name)

        return resource_names

    def _execute_update(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service("SharedSetService", version=self.api_version)
        response = svc.mutate_shared_sets(
            request=_build_service_request(
                self.client,
                "MutateSharedSetsRequest",
                self.customer_id,
                operations,
                validate_only=False,
                partial_failure=True,
            ),
        )
        return [r.resource_name for r in response.results if r.resource_name]

    def _execute_campaign_shared_set(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service(
            "CampaignSharedSetService", version=self.api_version
        )
        response = svc.mutate_campaign_shared_sets(
            request=_build_service_request(
                self.client,
                "MutateCampaignSharedSetsRequest",
                self.customer_id,
                operations,
                validate_only=False,
                partial_failure=True,
            ),
        )
        return [r.resource_name for r in response.results if r.resource_name]

    def run_and_upsert(self, db_conn: sqlite3.Connection, *, apply: bool):
        """run() then upsert shared_sets / campaign_shared_sets rows if applied."""
        result = self.run(db_conn, apply=apply)
        if apply and result.status == "applied":
            action = self._action
            if action == "create" and result.mutated_resource_names:
                new_rn = result.mutated_resource_names[0]
                new_shared_set_id = new_rn.split("/")[-1]
                upsert_dim_generic(
                    db_conn,
                    "shared_sets",
                    {
                        "shared_set_id": new_shared_set_id,
                        "customer_id": self.customer_id,
                        "name": self._spec.get("name"),
                        "type": self._spec.get("type"),
                        "status": "ENABLED",
                    },
                )
            elif action in ("attach", "detach"):
                shared_set_id = self._spec.get("shared_set_id", "")
                status = "ENABLED" if action == "attach" else "REMOVED"
                for campaign_id in (self._spec.get("attach_to_campaigns") or []):
                    upsert_dim_generic(
                        db_conn,
                        "campaign_shared_sets",
                        {
                            "campaign_id": campaign_id,
                            "shared_set_id": shared_set_id,
                            "status": status,
                        },
                    )
            db_conn.commit()
        return result


def _extract_partial_failure_errors(response: Any, client: Any = None) -> list[str]:
    """Pull partial_failure_error details out of a mutate response.

    SDK v30: ``GoogleAdsFailure`` must be fetched via
    ``client.get_type("GoogleAdsFailure")``.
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
            if hasattr(type(failure), "deserialize"):
                failure = type(failure).deserialize(detail.value)
            else:
                failure.ParseFromString(detail.value)
            for error in failure.errors:
                errors.append(str(error.message))
        except Exception as exc:
            errors.append(f"partial_failure detail parse error: {exc}")
    return errors
