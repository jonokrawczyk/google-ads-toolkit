"""Customer Match writers — create a user list and upload hashed PII members.

Two writers:
    CustomerMatchCreateList  — creates a CRM_BASED UserList.
    CustomerMatchUploadMembers — hashes a CSV and uploads via OfflineUserDataJobService.

PII rules (CLAUDE.md §2):
    Raw emails/phones/names never appear in logs, stdout, YAML, or sqlite.
    Hashed values are sent over the wire but never stored in plan YAML.
    Only identifier counts appear in the plan dict.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema
import yaml
from rich.console import Console

from google_ads_toolkit.db.snapshot import (
    log_mutation_plan,
    mark_mutation_plan_applied,
    upsert_dim_generic,
)
from google_ads_toolkit.util.hashing import hash_email, hash_name, hash_phone
from google_ads_toolkit.util.secrets import redact, redact_dict
from google_ads_toolkit.write.base import (
    STATUS_APPLIED,
    STATUS_APPLIED_WITH_ERRORS,
    STATUS_DRY_RUN,
    STATUS_VALIDATION_FAILED,
    MutationPlan,
    MutationResult,
)
from google_ads_toolkit.write.negatives import _build_service_request

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient

logger = logging.getLogger(__name__)
console = Console()

_SCHEMA_PATH = Path(__file__).parent.parent / "specs" / "customer_match.schema.json"

# Seconds between LRO poll attempts (exponential backoff starting at 2s)
_POLL_BACKOFF_BASE = 2
_POLL_MAX_ATTEMPTS = 5


def _load_schema() -> dict:
    with _SCHEMA_PATH.open() as fh:
        return json.load(fh)


def _validate_spec(spec: dict) -> None:
    """Validate a spec dict against the JSON Schema. Raises jsonschema.ValidationError."""
    schema = _load_schema()
    jsonschema.validate(instance=spec, schema=schema)


def _parse_user_list_id(resource_name: str) -> str:
    """Extract the numeric user_list_id from a resource_name like 'customers/123/userLists/9876'."""
    return resource_name.rsplit("/", 1)[-1]


# ---------------------------------------------------------------------------
# CustomerMatchCreateList
# ---------------------------------------------------------------------------


class CustomerMatchCreateList(MutationPlan):
    """Create a CRM_BASED (Customer Match) UserList."""

    writer_name = "customer_match_create_list"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        spec: dict[str, Any],
        source_finding_id: int | None = None,
        source_spec_path: str | None = None,
        operator: str = "cli",
        db_conn: sqlite3.Connection | None = None,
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
        self.spec = spec
        self._db_conn = db_conn

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "writer": self.writer_name,
            "action": "create_list",
            "name": self.spec.get("name"),
            "description": self.spec.get("description"),
            "upload_key_type": self.spec.get("upload_key_type", "CONTACT_INFO"),
            "membership_life_span_days": self.spec.get("membership_life_span_days", 540),
            "data_source_type": self.spec.get("data_source_type", "FIRST_PARTY"),
            "customer_id": self.customer_id,
        }

    def build_operations(self) -> list[Any]:
        op = self.client.get_type("UserListOperation")
        ul = op.create
        ul.name = self.spec["name"]
        ul.description = self.spec.get("description", "")
        ul.membership_life_span = self.spec.get("membership_life_span_days", 540)

        # upload_key_type enum
        upload_key_type_enum = self.client.enums.CustomerMatchUploadKeyTypeEnum
        key_type_str = self.spec.get("upload_key_type", "CONTACT_INFO")
        ul.crm_based_user_list.upload_key_type = getattr(upload_key_type_enum, key_type_str)

        # data_source_type enum
        data_source_enum = self.client.enums.UserListCrmDataSourceTypeEnum
        src_type_str = self.spec.get("data_source_type", "FIRST_PARTY")
        ul.crm_based_user_list.data_source_type = getattr(data_source_enum, src_type_str)

        return [op]

    def validate_only(self, operations: list[Any]) -> list[str]:
        """SDK v30: route through UserListService.mutate_user_lists with a request object."""
        svc = self.client.get_service("UserListService")
        try:
            svc.mutate_user_lists(
                request=_build_service_request(
                    self.client,
                    "MutateUserListsRequest",
                    self.customer_id,
                    operations,
                    validate_only=True,
                    partial_failure=False,
                ),
            )
        except Exception as exc:
            from google.ads.googleads.errors import GoogleAdsException  # type: ignore

            if isinstance(exc, GoogleAdsException):
                errors = []
                for error in exc.failure.errors:
                    errors.append(error.message)
                return errors
            raise
        return []

    def execute_mutate(self, operations: list[Any]) -> list[str]:
        svc = self.client.get_service("UserListService")
        response = svc.mutate_user_lists(
            request=_build_service_request(
                self.client,
                "MutateUserListsRequest",
                self.customer_id,
                operations,
                validate_only=False,
                partial_failure=False,
            ),
        )
        resource_names = [r.resource_name for r in response.results]

        # Upsert into user_lists if we have a db connection
        if self._db_conn and resource_names:
            user_list_id = _parse_user_list_id(resource_names[0])
            upsert_dim_generic(
                self._db_conn,
                "user_lists",
                {
                    "user_list_id": user_list_id,
                    "customer_id": self.customer_id,
                    "name": self.spec.get("name"),
                    "description": self.spec.get("description"),
                    "type": "CRM_BASED",
                    "membership_status": "OPEN",
                    "membership_life_span_days": self.spec.get("membership_life_span_days", 540),
                    "upload_key_type": self.spec.get("upload_key_type", "CONTACT_INFO"),
                    "data_source_type": self.spec.get("data_source_type", "FIRST_PARTY"),
                },
            )

        return resource_names

    def run(self, db_conn: sqlite3.Connection, *, apply: bool) -> MutationResult:
        """Override run to ensure scrub_emails=True throughout the pipeline."""
        self._db_conn = db_conn

        plan_dict = redact_dict(self.to_plan_dict(), scrub_emails=True)
        plan_yaml = yaml.safe_dump(plan_dict, sort_keys=False, default_flow_style=False)
        plan_yaml = redact(plan_yaml, scrub_emails=True)
        plan_hash = hashlib.sha256(plan_yaml.encode("utf-8")).hexdigest()

        operations = self.build_operations()
        print("---- MUTATION PLAN ----")
        print(plan_yaml)
        print(f"---- hash: {plan_hash} ----")

        try:
            validate_errors = self.validate_only(operations)
        except Exception as exc:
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
                validate_only_errors=[redact(str(exc), scrub_emails=True)],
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

        try:
            resource_names = self.execute_mutate(operations)
            status = STATUS_APPLIED
            apply_errors_list: list[str] = []
        except Exception as exc:
            status = STATUS_APPLIED_WITH_ERRORS
            apply_errors_list = [redact(str(exc), scrub_emails=True)]
            resource_names = []

        mark_mutation_plan_applied(
            db_conn,
            plan_id,
            apply_status=status,
            apply_errors=json.dumps(apply_errors_list) if apply_errors_list else None,
            mutated_resource_names=json.dumps(resource_names) if resource_names else None,
        )
        print(f"---- {status.upper()}: {len(resource_names)} resource(s) ----")
        return MutationResult(
            plan_id=plan_id,
            status=status,
            apply_errors=apply_errors_list,
            mutated_resource_names=resource_names,
            plan_yaml=plan_yaml,
        )


# ---------------------------------------------------------------------------
# CustomerMatchUploadMembers
# ---------------------------------------------------------------------------

_HASH_COLS = frozenset({"email", "phone", "first_name", "last_name"})
_PLAIN_COLS = frozenset({"country_code", "postal_code"})


def _build_user_identifier(client: Any, row: dict[str, str], key_columns: list[str]) -> Any | None:
    """Build a UserIdentifier proto from a CSV row dict.

    Returns None if all identifier fields are empty.
    Raw PII is consumed here and immediately discarded; only hashed values are
    placed on the proto and returned.
    """
    has_contact_info = any(
        c in key_columns and row.get(c, "").strip()
        for c in ("email", "phone", "first_name", "last_name", "country_code", "postal_code")
    )
    if not has_contact_info:
        return None

    identifier = client.get_type("UserIdentifier")
    address_info = client.get_type("OfflineUserAddressInfo")

    populated = False

    if "email" in key_columns:
        raw = row.get("email", "").strip()
        if raw:
            identifier.hashed_email = hash_email(raw)
            populated = True

    if "phone" in key_columns:
        raw = row.get("phone", "").strip()
        if raw:
            identifier.hashed_phone_number = hash_phone(raw)
            populated = True

    # Name/address fields go into address_info sub-message
    if "first_name" in key_columns:
        raw = row.get("first_name", "").strip()
        if raw:
            address_info.hashed_first_name = hash_name(raw)
            populated = True

    if "last_name" in key_columns:
        raw = row.get("last_name", "").strip()
        if raw:
            address_info.hashed_last_name = hash_name(raw)
            populated = True

    if "country_code" in key_columns:
        raw = row.get("country_code", "").strip()
        if raw:
            address_info.country_code = raw
            populated = True

    if "postal_code" in key_columns:
        raw = row.get("postal_code", "").strip()
        if raw:
            address_info.postal_code = raw
            populated = True

    if not populated:
        return None

    # Attach address_info only if any of its fields were set
    has_addr_fields = any(
        c in key_columns and row.get(c, "").strip()
        for c in ("first_name", "last_name", "country_code", "postal_code")
    )
    if has_addr_fields:
        identifier.address_info.CopyFrom(address_info)

    return identifier


def _read_csv_identifiers(
    csv_path: Path, key_columns: list[str]
) -> tuple[list[Any], dict[str, int]]:
    """Read a CSV and return (list_of_row_dicts, identifier_counts).

    identifier_counts maps column name to number of non-empty values seen.
    Row dicts are returned as plain dicts — callers turn them into protos.
    This function never logs or prints raw values.
    """
    rows = []
    counts: dict[str, int] = {col: 0 for col in key_columns}

    with csv_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames or []
        missing = [c for c in key_columns if c not in header]
        if missing:
            raise ValueError(
                f"CSV is missing required columns: {missing}. "
                f"Found columns: {list(header)}"
            )

        for row in reader:
            # Count non-empty values per identifier column (no raw logging)
            row_has_any = False
            for col in key_columns:
                val = row.get(col, "").strip()
                if val:
                    counts[col] += 1
                    row_has_any = True
            if row_has_any:
                rows.append(dict(row))

    return rows, counts


class CustomerMatchUploadMembers(MutationPlan):
    """Upload hashed PII members to an existing Customer Match user list.

    The pipeline:
        1. Read and count the CSV rows (no raw PII logged anywhere).
        2. Build UserIdentifier protos with hashed values.
        3. Create an OfflineUserDataJob, add operations in batches, run it.
        4. Poll the LRO for completion with exponential backoff.
        5. Re-query the user_list for match_rate and upsert into user_lists.
    """

    writer_name = "customer_match_upload_members"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        spec: dict[str, Any],
        warehouse_dir: Path,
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
        self.spec = spec
        self.warehouse_dir = warehouse_dir

        csv_rel = spec["csv_path"]
        self.csv_path = warehouse_dir / csv_rel
        self.key_columns: list[str] = spec["key_columns"]
        self.user_list_id: str = str(spec["user_list_id"])
        self.operation_type: str = spec.get("operation_type", "add")
        self.batch_size: int = int(spec.get("batch_size", 10000))

        # These are populated during build_operations so run() can use them
        self._row_count: int = 0
        self._identifier_counts: dict[str, int] = {}
        self._csv_rows: list[dict[str, str]] = []

    def to_plan_dict(self) -> dict[str, Any]:
        # Only counts — never raw or hashed PII
        return {
            "writer": self.writer_name,
            "action": "upload_members",
            "user_list_id": self.user_list_id,
            "csv_path": self.spec["csv_path"],
            "row_count": self._row_count,
            "identifier_counts": dict(self._identifier_counts),
            "operation_type": self.operation_type,
            "batch_size": self.batch_size,
            "customer_id": self.customer_id,
        }

    def build_operations(self) -> list[Any]:
        """Read the CSV and count rows. Returns an empty list (LRO path, not mutation ops)."""
        rows, counts = _read_csv_identifiers(self.csv_path, self.key_columns)
        self._row_count = len(rows)
        self._identifier_counts = counts
        self._csv_rows = rows
        # The OfflineUserDataJob flow doesn't use the standard operations list.
        # We return [] here so the base class pipeline (validate_only / execute_mutate)
        # receives the same list we pass.
        return []

    def validate_only(self, operations: list[Any]) -> list[str]:
        # OfflineUserDataJobService has no validate_only mode.
        # The dry-run value here is the plan dict itself (counts, csv_path, etc.).
        return []

    def execute_mutate(self, operations: list[Any]) -> list[str]:
        """Create the job, add operations in batches, run, poll, upsert match rate."""
        svc = self.client.get_service("OfflineUserDataJobService")

        # 1. Create the job
        job = self.client.get_type("OfflineUserDataJob")

        job_type_enum = self.client.enums.OfflineUserDataJobTypeEnum
        job.type_ = job_type_enum.CUSTOMER_MATCH_USER_LIST

        ul_svc = self.client.get_service("UserListService")
        job.customer_match_user_list_metadata.user_list = ul_svc.user_list_path(
            self.customer_id, self.user_list_id
        )

        create_resp = svc.create_offline_user_data_job(
            customer_id=self.customer_id,
            job=job,
        )
        job_resource_name = create_resp.resource_name
        logger.info("Created OfflineUserDataJob: %s", job_resource_name)

        # 2. Add operations in batches
        if self.operation_type == "add":
            mutate_op_attr = "create"
        else:
            mutate_op_attr = "remove"

        total_rows = len(self._csv_rows)
        batches_sent = 0
        for batch_start in range(0, total_rows, self.batch_size):
            batch = self._csv_rows[batch_start : batch_start + self.batch_size]
            data_ops = []
            for row in batch:
                identifier = _build_user_identifier(self.client, row, self.key_columns)
                if identifier is None:
                    continue
                data_op = self.client.get_type("OfflineUserDataJobOperation")
                getattr(data_op, mutate_op_attr).user_identifiers.append(identifier)
                data_ops.append(data_op)

            if data_ops:
                svc.add_offline_user_data_job_operations(
                    resource_name=job_resource_name,
                    operations=data_ops,
                )
                batches_sent += 1

        logger.info(
            "Sent %d batch(es) covering %d rows to %s",
            batches_sent,
            total_rows,
            job_resource_name,
        )

        # 3. Run the job (returns a google.api_core LRO)
        lro = svc.run_offline_user_data_job(resource_name=job_resource_name)

        # 4. Poll with exponential backoff
        poll_errors = self._poll_lro(lro, job_resource_name)
        if poll_errors:
            raise RuntimeError(poll_errors)

        return [job_resource_name]

    def _poll_lro(self, lro: Any, job_resource_name: str) -> str | None:
        """Poll the LRO until done or max attempts exceeded.

        Returns None on success, or an error string that will be stored in
        apply_errors as 'poll_timeout' or an API error message.
        """
        delay = _POLL_BACKOFF_BASE
        for attempt in range(1, _POLL_MAX_ATTEMPTS + 1):
            if lro.done():
                if lro.exception():
                    return f"lro_error: {lro.exception()}"
                return None
            logger.info(
                "LRO poll %d/%d — waiting %ds before next check (%s)",
                attempt,
                _POLL_MAX_ATTEMPTS,
                delay,
                job_resource_name,
            )
            time.sleep(delay)
            delay *= 2

        # One final check after the last sleep
        if lro.done():
            if lro.exception():
                return f"lro_error: {lro.exception()}"
            return None

        return "poll_timeout"

    def run(
        self,
        db_conn: sqlite3.Connection,
        *,
        apply: bool,
    ) -> MutationResult:
        """Override run to handle the LRO pipeline and post-apply match-rate upsert."""
        # Build ops (reads CSV, populates counts) — must happen before to_plan_dict
        operations = self.build_operations()

        plan_dict = redact_dict(self.to_plan_dict(), scrub_emails=True)
        plan_yaml = yaml.safe_dump(plan_dict, sort_keys=False, default_flow_style=False)
        plan_yaml = redact(plan_yaml, scrub_emails=True)
        plan_hash = hashlib.sha256(plan_yaml.encode("utf-8")).hexdigest()

        print("---- MUTATION PLAN ----")
        print(plan_yaml)
        print(f"---- hash: {plan_hash} ----")

        # validate_only always returns [] for LRO-based service; no validate call needed
        plan_id = log_mutation_plan(
            db_conn,
            writer=self.writer_name,
            customer_id=self.customer_id,
            plan_yaml=plan_yaml,
            plan_hash=plan_hash,
            source_finding_id=self.source_finding_id,
            source_spec_path=self.source_spec_path,
            validate_only_status="skipped",
            validate_only_errors=None,
            apply_status="dry_run",
            api_version=self.api_version,
            operator=self.operator,
        )

        if not apply:
            print("---- DRY RUN: no changes applied. Re-run with --apply to execute. ----")
            return MutationResult(
                plan_id=plan_id,
                status="dry_run",
                plan_yaml=plan_yaml,
            )

        # Apply
        try:
            resource_names = self.execute_mutate(operations)
            status = STATUS_APPLIED
            apply_errors_list: list[str] = []

            # Re-query for match rate and upsert into user_lists
            self._refresh_user_list_stats(db_conn)

        except Exception as exc:
            error_str = redact(str(exc), scrub_emails=True)
            status = STATUS_APPLIED_WITH_ERRORS
            apply_errors_list = [error_str]
            resource_names = []

        mark_mutation_plan_applied(
            db_conn,
            plan_id,
            apply_status=status,
            apply_errors=json.dumps(apply_errors_list) if apply_errors_list else None,
            mutated_resource_names=json.dumps(resource_names) if resource_names else None,
        )
        print(f"---- {status.upper()}: {len(resource_names)} resource(s) ----")
        return MutationResult(
            plan_id=plan_id,
            status=status,
            apply_errors=apply_errors_list,
            mutated_resource_names=resource_names,
            plan_yaml=plan_yaml,
        )

    def _refresh_user_list_stats(self, db_conn: sqlite3.Connection) -> None:
        """Re-query the user list to get match rate and size fields, then upsert."""
        try:
            ga_svc = self.client.get_service("GoogleAdsService")
            query = (
                "SELECT user_list.id, user_list.name, "
                "user_list.size_for_search, user_list.size_for_display, "
                "user_list.eligible_for_search "
                f"FROM user_list "
                f"WHERE user_list.id = {self.user_list_id}"
            )
            response = ga_svc.search(customer_id=self.customer_id, query=query)
            for row in response:
                ul = row.user_list
                upsert_dim_generic(
                    db_conn,
                    "user_lists",
                    {
                        "user_list_id": self.user_list_id,
                        "customer_id": self.customer_id,
                        "name": ul.name,
                        "size_for_search": ul.size_for_search,
                        "size_for_display": ul.size_for_display,
                    },
                )
        except Exception:
            logger.warning(
                "Could not refresh match rate stats for user_list %s", self.user_list_id
            )
