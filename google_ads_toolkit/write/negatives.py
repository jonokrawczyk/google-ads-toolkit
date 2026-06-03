"""NegativesWriter -- adds negative keywords to a campaign or shared set.

Spec YAML (see specs/negatives.schema.json for the full JSON Schema):

    writer: negatives
    target:
      scope: campaign          # or "shared_set"
      campaign_id: "1234567890"
    negatives:
      - text: "plaintiff lawyer"
        match_type: EXACT
      - text: "free template"
        match_type: PHRASE
    source_finding_id: 42      # optional

All mutate calls go through MutationPlan.run(). Never call service.mutate_*
outside of execute_mutate().
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema

from google_ads_toolkit.db.snapshot import upsert_dim_generic
from google_ads_toolkit.write.base import MutationPlan

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient


def _load_schema() -> dict:
    schema_path = Path(__file__).parent.parent / "specs" / "negatives.schema.json"
    with schema_path.open() as fh:
        return json.load(fh)


_SCHEMA = _load_schema()


def _validate_spec(spec: dict) -> None:
    """Validate spec dict against the JSON Schema. Raises jsonschema.ValidationError on failure."""
    jsonschema.validate(instance=spec, schema=_SCHEMA)


def _match_type_enum(client: Any, version: str, match_type_str: str) -> Any:
    """Return the proto enum value for a match type string.

    SDK v30: ``client.enums.KeywordMatchTypeEnum`` is already the enum class
    (via the _EnumGetter proto-plus unwrap). The extra ``.KeywordMatchType``
    hop raised AttributeError under google-ads 30.0.0.
    """
    return getattr(client.enums.KeywordMatchTypeEnum, match_type_str)


class NegativesWriter(MutationPlan):
    """Adds negative keywords to a campaign or shared set.

    Two construction paths:
    1. Pass spec= directly (dict matching the YAML shape above).
    2. Pass from_findings=True to read unclosed findings rows from the DB
       where recommended_action points at writer=negatives.

    Both paths go through run() with no shortcuts.
    """

    writer_name = "negatives"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        spec: dict | None = None,
        from_findings: bool = False,
        db_conn_for_findings: sqlite3.Connection | None = None,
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
        if from_findings:
            if db_conn_for_findings is None:
                raise ValueError("db_conn_for_findings is required when from_findings=True.")
            spec = self._spec_from_findings(db_conn_for_findings, customer_id)

        if spec is None:
            raise ValueError("Either spec= or from_findings=True must be provided.")

        _validate_spec(spec)
        self._spec = spec

    def _spec_from_findings(
        self, conn: sqlite3.Connection, customer_id: str
    ) -> dict:
        """Build a spec dict from unclosed findings rows for this writer."""
        rows = conn.execute(
            """
            SELECT id, recommended_action, entity_id, entity_type
            FROM findings
            WHERE status = 'new'
              AND customer_id = ?
              AND recommended_action IS NOT NULL
            """,
            (customer_id,),
        ).fetchall()

        negatives: list[dict] = []
        campaign_id: str | None = None
        shared_set_id: str | None = None
        scope: str | None = None

        for row in rows:
            try:
                action = json.loads(row[1])
            except (json.JSONDecodeError, TypeError):
                continue

            if action.get("writer") != "negatives":
                continue

            args = action.get("args", {})
            if "negatives" in args:
                negatives.extend(args["negatives"])
            if "scope" in args:
                scope = args["scope"]
            if "campaign_id" in args:
                campaign_id = args["campaign_id"]
            if "shared_set_id" in args:
                shared_set_id = args["shared_set_id"]

        if not negatives:
            raise ValueError(
                "No unclosed findings with writer=negatives found for this customer."
            )

        target: dict[str, Any] = {"scope": scope or "campaign"}
        if campaign_id:
            target["campaign_id"] = campaign_id
        if shared_set_id:
            target["shared_set_id"] = shared_set_id

        return {
            "writer": "negatives",
            "target": target,
            "negatives": negatives,
        }

    def to_plan_dict(self) -> dict[str, Any]:
        """Return the spec plus the resolved customer_id. No secrets."""
        return {
            "writer": self.writer_name,
            "customer_id": self.customer_id,
            "target": self._spec["target"],
            "negatives": self._spec["negatives"],
        }

    def build_operations(self) -> list[Any]:
        """Build mutate operations for the configured scope."""
        scope = self._spec["target"]["scope"]
        if scope == "campaign":
            return self._build_campaign_criterion_ops()
        return self._build_shared_criterion_ops()

    def _build_campaign_criterion_ops(self) -> list[Any]:
        campaign_id = self._spec["target"]["campaign_id"]
        ops = []
        for neg in self._spec["negatives"]:
            op = self.client.get_type("CampaignCriterionOperation")
            criterion = op.create
            criterion.campaign = self.client.get_service(
                "CampaignService", version=self.api_version
            ).campaign_path(self.customer_id, campaign_id)
            criterion.negative = True
            criterion.keyword.text = neg["text"]
            criterion.keyword.match_type = _match_type_enum(
                self.client, self.api_version, neg["match_type"]
            )
            ops.append(op)
        return ops

    def _build_shared_criterion_ops(self) -> list[Any]:
        shared_set_id = self._spec["target"]["shared_set_id"]
        ops = []
        for neg in self._spec["negatives"]:
            op = self.client.get_type("SharedCriterionOperation")
            criterion = op.create
            criterion.shared_set = self.client.get_service(
                "SharedSetService", version=self.api_version
            ).shared_set_path(self.customer_id, shared_set_id)
            criterion.keyword.text = neg["text"]
            criterion.keyword.match_type = _match_type_enum(
                self.client, self.api_version, neg["match_type"]
            )
            ops.append(op)
        return ops

    def validate_only(self, operations: list[Any]) -> list[str]:
        """Call the service with validate_only=True. Returns partial_failure errors as strings."""
        scope = self._spec["target"]["scope"]
        if scope == "campaign":
            return self._validate_campaign_criteria(operations)
        return self._validate_shared_criteria(operations)

    def _validate_campaign_criteria(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service(
            "CampaignCriterionService", version=self.api_version
        )
        try:
            response = svc.mutate_campaign_criteria(
                request=_build_service_request(
                    self.client,
                    "MutateCampaignCriteriaRequest",
                    self.customer_id,
                    operations,
                    validate_only=True,
                    partial_failure=True,
                ),
            )
        except Exception:
            raise
        return _extract_partial_failure_errors(response, self.client)

    def _validate_shared_criteria(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service(
            "SharedCriterionService", version=self.api_version
        )
        try:
            response = svc.mutate_shared_criteria(
                request=_build_service_request(
                    self.client,
                    "MutateSharedCriteriaRequest",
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
        """Call the real mutate. Returns created resource_names."""
        scope = self._spec["target"]["scope"]
        if scope == "campaign":
            return self._mutate_campaign_criteria(operations)
        return self._mutate_shared_criteria(operations)

    def _mutate_campaign_criteria(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service(
            "CampaignCriterionService", version=self.api_version
        )
        response = svc.mutate_campaign_criteria(
            request=_build_service_request(
                self.client,
                "MutateCampaignCriteriaRequest",
                self.customer_id,
                operations,
                validate_only=False,
                partial_failure=True,
            ),
        )
        return [r.resource_name for r in response.results if r.resource_name]

    def _mutate_shared_criteria(
        self, operations: list[Any], *, db_conn: sqlite3.Connection | None = None
    ) -> list[str]:
        svc = self.client.get_service(
            "SharedCriterionService", version=self.api_version
        )
        response = svc.mutate_shared_criteria(
            request=_build_service_request(
                self.client,
                "MutateSharedCriteriaRequest",
                self.customer_id,
                operations,
                validate_only=False,
                partial_failure=True,
            ),
        )
        resource_names = [r.resource_name for r in response.results if r.resource_name]
        return resource_names

    def run_and_upsert(
        self, db_conn: sqlite3.Connection, *, apply: bool
    ):
        """run() then upsert shared_criteria rows if applied."""
        result = self.run(db_conn, apply=apply)
        if apply and result.status == "applied":
            scope = self._spec["target"]["scope"]
            if scope == "shared_set":
                shared_set_id = self._spec["target"]["shared_set_id"]
                for neg in self._spec["negatives"]:
                    upsert_dim_generic(
                        db_conn,
                        "shared_criteria",
                        {
                            "shared_set_id": shared_set_id,
                            "criterion_id": "pending",
                            "type": "KEYWORD",
                            "text": neg["text"],
                            "match_type": neg["match_type"],
                            "customer_id": self.customer_id,
                        },
                    )
                db_conn.commit()
        return result


def _build_service_request(
    client: Any,
    request_type: str,
    customer_id: str,
    operations: list[Any],
    *,
    validate_only: bool,
    partial_failure: bool,
) -> Any:
    """Build a per-service mutate request (SDK v30 pattern).

    In google-ads 30.0.0 the service client method signatures (e.g.
    ``mutate_campaign_criteria``) no longer accept ``validate_only`` /
    ``partial_failure`` as direct kwargs — they live on the request message.
    """
    req = client.get_type(request_type)
    req.customer_id = customer_id
    req.validate_only = validate_only
    req.partial_failure = partial_failure
    for op in operations:
        req.operations.append(op)
    return req


def _extract_partial_failure_errors(response: Any, client: Any = None) -> list[str]:
    """Pull partial_failure_error details out of a mutate response.

    SDK v30 no longer exports ``GoogleAdsFailure`` from
    ``google.ads.googleads.errors``; it must be fetched via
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
