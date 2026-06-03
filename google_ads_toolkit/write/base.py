"""MutationPlan — the dry-run guardrail every writer must inherit from.

Pipeline (CLAUDE.md §4):
    1. Build the mutate request (no API call yet).
    2. Serialize to YAML, redact secrets, print + log to mutation_plans.
    3. Run validate_only=True against the real service.
    4. If validate failed → mark validation_failed, exit non-zero.
    5. If not --apply → exit 0 with status='dry_run'.
    6. If --apply → call the real mutate, log the result.

A writer module that calls service.mutate_* outside of this class is a bug.
Every writer has a pytest named `test_no_mutate_without_apply` that asserts
the pipeline is honored.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import yaml

from google_ads_toolkit.db.snapshot import log_mutation_plan, mark_mutation_plan_applied
from google_ads_toolkit.util.secrets import redact, redact_dict

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient


# Sentinel statuses — match schema.sql column comments
STATUS_DRY_RUN = "dry_run"
STATUS_APPLIED = "applied"
STATUS_APPLIED_WITH_ERRORS = "applied_with_errors"
STATUS_VALIDATION_FAILED = "validation_failed"
STATUS_DEFERRED = "deferred"


@dataclass
class MutationResult:
    """Outcome of running a MutationPlan."""

    plan_id: int
    status: str  # one of the STATUS_* constants above
    validate_only_errors: list[str] = field(default_factory=list)
    apply_errors: list[str] = field(default_factory=list)
    mutated_resource_names: list[str] = field(default_factory=list)
    plan_yaml: str = ""


class MutationPlan(ABC):
    """Base class for every writer in google_ads_toolkit/write/.

    Subclasses must implement:
        writer_name        — str, goes into mutation_plans.writer
        build_operations() — returns a list of GoogleAdsService operations
        execute_mutate()   — calls the actual service.mutate_* method(s)
        to_plan_dict()     — returns a JSON/YAML-serializable dict representing the intended change

    Then callers do:
        plan = MyWriter(client, cfg, spec=..., source_finding_id=...)
        result = plan.run(db_conn, apply=bool(--apply flag))
    """

    writer_name: str = ""

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        source_finding_id: int | None = None,
        source_spec_path: str | None = None,
        operator: str = "cli",
    ) -> None:
        if not self.writer_name:
            raise ValueError(
                f"{type(self).__name__} must set a class-level `writer_name`."
            )
        self.client = client
        self.customer_id = customer_id
        self.api_version = api_version
        self.source_finding_id = source_finding_id
        self.source_spec_path = source_spec_path
        self.operator = operator

    # ---- Subclass hooks ----

    @abstractmethod
    def to_plan_dict(self) -> dict[str, Any]:
        """Return a dict describing the intended change, safe to serialize to YAML.

        This is what the operator reviews. Do NOT include auth tokens, raw
        emails, or anything else that would fail a `secrets.redact_dict()`
        pass. Use resource names, match types, counts, summaries.
        """

    @abstractmethod
    def build_operations(self) -> list[Any]:
        """Build the list of mutate operations (not yet sent to the API)."""

    @abstractmethod
    def validate_only(self, operations: list[Any]) -> list[str]:
        """Call the service with validate_only=True and return partial_failure errors (as strings).

        Return an empty list on success. Raise on hard client errors (e.g.
        authentication failure) so the pipeline exits loudly.
        """

    @abstractmethod
    def execute_mutate(self, operations: list[Any]) -> list[str]:
        """Call the real service.mutate_* and return the list of created/updated resource_names.

        Only invoked when `--apply` is passed AND validate_only succeeded.
        """

    # ---- Pipeline orchestration ----

    def run(self, db_conn: sqlite3.Connection, *, apply: bool) -> MutationResult:
        """Execute the dry-run pipeline, optionally applying at the end.

        This is the only method CLI handlers should call.
        """
        plan_dict = redact_dict(self.to_plan_dict())
        plan_yaml = yaml.safe_dump(plan_dict, sort_keys=False, default_flow_style=False)
        plan_yaml = redact(plan_yaml)
        plan_hash = hashlib.sha256(plan_yaml.encode("utf-8")).hexdigest()

        # 1-2: build + print
        operations = self.build_operations()
        print("---- MUTATION PLAN ----")
        print(plan_yaml)
        print(f"---- hash: {plan_hash} ----")

        # 3: validate
        try:
            validate_errors = self.validate_only(operations)
        except Exception as exc:  # hard client failure — surface it loudly
            plan_id = log_mutation_plan(
                db_conn,
                writer=self.writer_name,
                customer_id=self.customer_id,
                plan_yaml=plan_yaml,
                plan_hash=plan_hash,
                source_finding_id=self.source_finding_id,
                source_spec_path=self.source_spec_path,
                validate_only_status="failed",
                validate_only_errors=json.dumps([str(exc)]),
                apply_status=STATUS_VALIDATION_FAILED,
                api_version=self.api_version,
                operator=self.operator,
            )
            return MutationResult(
                plan_id=plan_id,
                status=STATUS_VALIDATION_FAILED,
                validate_only_errors=[redact(str(exc))],
                plan_yaml=plan_yaml,
            )

        if validate_errors:
            plan_id = log_mutation_plan(
                db_conn,
                writer=self.writer_name,
                customer_id=self.customer_id,
                plan_yaml=plan_yaml,
                plan_hash=plan_hash,
                source_finding_id=self.source_finding_id,
                source_spec_path=self.source_spec_path,
                validate_only_status="failed",
                validate_only_errors=json.dumps(validate_errors),
                apply_status=STATUS_VALIDATION_FAILED,
                api_version=self.api_version,
                operator=self.operator,
            )
            return MutationResult(
                plan_id=plan_id,
                status=STATUS_VALIDATION_FAILED,
                validate_only_errors=validate_errors,
                plan_yaml=plan_yaml,
            )

        # 4: log the dry-run (validate passed)
        plan_id = log_mutation_plan(
            db_conn,
            writer=self.writer_name,
            customer_id=self.customer_id,
            plan_yaml=plan_yaml,
            plan_hash=plan_hash,
            source_finding_id=self.source_finding_id,
            source_spec_path=self.source_spec_path,
            validate_only_status="passed",
            validate_only_errors=None,
            apply_status=STATUS_DRY_RUN,
            api_version=self.api_version,
            operator=self.operator,
        )

        if not apply:
            print("---- DRY RUN: no changes applied. Re-run with --apply to execute. ----")
            return MutationResult(
                plan_id=plan_id,
                status=STATUS_DRY_RUN,
                plan_yaml=plan_yaml,
            )

        # 5: apply
        try:
            resource_names = self.execute_mutate(operations)
            status = STATUS_APPLIED
            apply_errors: list[str] = []
        except Exception as exc:
            status = STATUS_APPLIED_WITH_ERRORS
            apply_errors = [redact(str(exc))]
            resource_names = []

        mark_mutation_plan_applied(
            db_conn,
            plan_id,
            apply_status=status,
            apply_errors=json.dumps(apply_errors) if apply_errors else None,
            mutated_resource_names=json.dumps(resource_names) if resource_names else None,
        )
        print(f"---- {status.upper()}: {len(resource_names)} resource(s) ----")
        return MutationResult(
            plan_id=plan_id,
            status=status,
            apply_errors=apply_errors,
            mutated_resource_names=resource_names,
            plan_yaml=plan_yaml,
        )
