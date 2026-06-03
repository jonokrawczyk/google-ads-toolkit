"""OfflineConversionsWriter -- uploads click conversions from a CSV via ClickConversionUploadService.

Spec YAML (see specs/offline_conversions.schema.json):

    writer: offline_conversions
    csv_path: "sources/hubspot-conversions-2026-04-14.csv"
    default_conversion_action_id: "9876543210"
    currency_code: "USD"
    dedupe:
      check_mutation_plans: true

CSV columns expected:
    gclid OR wbraid OR gbraid    -- at least one click identifier per row
    conversion_action_id         -- override default; skipped rows count in rows_skipped_invalid
    conversion_date_time         -- "YYYY-MM-DD HH:MM:SS+00:00"
    conversion_value             -- float, currency amount (not micros)
    currency_code                -- optional, falls back to spec default
    order_id                     -- optional
    user_agent                   -- optional
    conversion_environment       -- optional ("WEB", "APP", "STORE")

All click identifiers are redacted to first-4-chars prefix in logs, plan_yaml,
and returned resource names. No raw gclid/wbraid/gbraid ever leaves this module
boundary in human-readable form.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema

from google_ads_toolkit.config import ToolkitConfig
from google_ads_toolkit.write.base import MutationPlan

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CLICK_ID_FIELDS = ("gclid", "wbraid", "gbraid")
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$"
)
_SCHEMA_PATH = Path(__file__).parent.parent / "specs" / "offline_conversions.schema.json"


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def _load_schema() -> dict:
    with _SCHEMA_PATH.open() as fh:
        return json.load(fh)


_SCHEMA = _load_schema()


def _validate_spec(spec: dict) -> None:
    jsonschema.validate(instance=spec, schema=_SCHEMA)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _prefix(click_id: str) -> str:
    """Return first 4 chars of a click identifier plus '...' for diagnostics."""
    return click_id[:4] + "..." if len(click_id) > 4 else click_id + "..."


def _extract_partial_failure_errors(response: Any, client: Any = None) -> list[str]:
    """Pull per-row errors from a partial_failure_error in an upload response.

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


def _conversion_action_resource(customer_id: str, action_id: str) -> str:
    return f"customers/{customer_id}/conversionActions/{action_id}"


# ---------------------------------------------------------------------------
# Row validation
# ---------------------------------------------------------------------------


def _validate_row(row: dict[str, str], spec_default_action: str | None, spec_currency: str) -> str | None:
    """Return None if valid, or an error string if the row should be skipped."""
    # Must have exactly one click identifier
    present = [f for f in _CLICK_ID_FIELDS if row.get(f, "").strip()]
    if len(present) != 1:
        return f"row must have exactly one of {_CLICK_ID_FIELDS}, found {present}"

    # Must have a conversion_action_id (from row or spec default)
    action_id = row.get("conversion_action_id", "").strip() or spec_default_action
    if not action_id:
        return "missing conversion_action_id and no spec default"

    # Validate datetime format
    dt = row.get("conversion_date_time", "").strip()
    if not _DATETIME_RE.match(dt):
        return f"conversion_date_time format invalid: {dt!r} (expected YYYY-MM-DD HH:MM:SS+HH:MM)"

    # Validate conversion_value
    raw_value = row.get("conversion_value", "").strip()
    try:
        val = float(raw_value)
    except ValueError:
        return f"conversion_value not a float: {raw_value!r}"
    if val < 0:
        return f"conversion_value must be non-negative: {val}"

    return None


# ---------------------------------------------------------------------------
# Writer
# ---------------------------------------------------------------------------


class OfflineConversionsWriter(MutationPlan):
    """Upload click conversions from a HubSpot-style CSV.

    Reads the CSV once during __init__ to build the validated row list and
    plan summary. The actual proto building happens in build_operations().
    """

    writer_name = "offline_conversions"

    def __init__(
        self,
        *,
        client: GoogleAdsClient,
        customer_id: str,
        api_version: str,
        spec: dict,
        cfg: ToolkitConfig,
        db_conn_for_dedupe: sqlite3.Connection | None = None,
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
        self._cfg = cfg

        csv_rel = spec["csv_path"]
        self._csv_path = cfg.warehouse_dir / csv_rel
        self._default_action_id: str | None = spec.get("default_conversion_action_id")
        self._default_currency: str = spec.get("currency_code", "USD")

        dedupe_cfg = spec.get("dedupe", {})
        self._dedupe_enabled: bool = bool(dedupe_cfg.get("check_mutation_plans", False))

        # Load prior applied prefixes if dedupe is on
        self._prior_prefixes: set[str] = set()
        if self._dedupe_enabled and db_conn_for_dedupe is not None:
            self._prior_prefixes = _load_prior_prefixes(db_conn_for_dedupe, self.customer_id)

        self._valid_rows, self._skipped = self._parse_csv()

    # ---- CSV parsing ----

    def _parse_csv(self) -> tuple[list[dict[str, str]], list[str]]:
        """Read and validate the CSV. Returns (valid_rows, skip_reasons)."""
        valid: list[dict[str, str]] = []
        skipped: list[str] = []

        with self._csv_path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for i, row in enumerate(reader, start=1):
                err = _validate_row(row, self._default_action_id, self._default_currency)
                if err:
                    skipped.append(f"row {i}: {err}")
                    continue

                # Dedupe check against prior applied resource names (prefix-based).
                # Prefix-based dedupe trades precision for privacy: 4 chars of base64url gives
                # ~16M combinations, so false-positive skips are possible but rare in practice.
                # A full hash would be safer but would require storing PII-adjacent data.
                present = [f for f in _CLICK_ID_FIELDS if row.get(f, "").strip()]
                click_id = row[present[0]].strip()
                pfx = _prefix(click_id)
                if pfx in self._prior_prefixes:
                    skipped.append(f"row {i}: dedupe skip (prefix {pfx} already in applied plan)")
                    continue

                valid.append(dict(row))

        return valid, skipped

    # ---- MutationPlan interface ----

    def to_plan_dict(self) -> dict[str, Any]:
        """Summary counts only. No gclids, no order_ids, no user_agents."""
        total_value = 0.0
        rows_with: dict[str, int] = {f: 0 for f in _CLICK_ID_FIELDS}
        actions: set[str] = set()

        for row in self._valid_rows:
            for field in _CLICK_ID_FIELDS:
                if row.get(field, "").strip():
                    rows_with[field] += 1
            raw_val = row.get("conversion_value", "0").strip()
            try:
                total_value += float(raw_val)
            except ValueError:
                pass
            action_id = row.get("conversion_action_id", "").strip() or self._default_action_id or ""
            if action_id:
                actions.add(action_id)

        return {
            "writer": self.writer_name,
            "csv_path": self._spec["csv_path"],
            "row_count": len(self._valid_rows),
            "rows_with_gclid": rows_with["gclid"],
            "rows_with_wbraid": rows_with["wbraid"],
            "rows_with_gbraid": rows_with["gbraid"],
            "rows_skipped_invalid": len(self._skipped),
            "distinct_conversion_actions": len(actions),
            "total_value": round(total_value, 2),
            "currency": self._default_currency,
            "dedupe_enabled": self._dedupe_enabled,
        }

    def build_operations(self) -> list[Any]:
        """Return validated row dicts. Proto building deferred to upload methods.

        Returning plain dicts keeps this method pure (no API types) and makes
        testing straightforward. The actual ClickConversion protos are built
        inside _upload().
        """
        return list(self._valid_rows)

    def _build_click_conversion(self, row: dict[str, str]) -> Any:
        """Build a single ClickConversion proto from a validated row dict."""
        cc = self.client.get_type("ClickConversion")

        present = [f for f in _CLICK_ID_FIELDS if row.get(f, "").strip()]
        field = present[0]
        setattr(cc, field, row[field].strip())

        action_id = row.get("conversion_action_id", "").strip() or self._default_action_id or ""
        cc.conversion_action = _conversion_action_resource(self.customer_id, action_id)
        cc.conversion_date_time = row["conversion_date_time"].strip()

        raw_val = row.get("conversion_value", "0").strip()
        cc.conversion_value = float(raw_val)

        currency = row.get("currency_code", "").strip() or self._default_currency
        cc.currency_code = currency

        order_id = row.get("order_id", "").strip()
        if order_id:
            cc.order_id = order_id

        user_agent = row.get("user_agent", "").strip()
        if user_agent:
            cc.user_agent = user_agent

        env_str = row.get("conversion_environment", "").strip()
        if env_str:
            # SDK v30: drop the inner enum hop — ``client.enums.<EnumName>``
            # is already the enum class for use_proto_plus=True clients.
            env_enum = self.client.enums.ConversionEnvironmentEnum
            if hasattr(env_enum, env_str):
                cc.conversion_environment = getattr(env_enum, env_str)

        return cc

    def _upload(self, row_dicts: list[Any], *, validate_only: bool) -> Any:
        """Build protos and call upload_click_conversions.

        SDK v30: ``upload_click_conversions`` no longer accepts
        ``validate_only`` / ``partial_failure`` as direct kwargs — those live
        on the ``UploadClickConversionsRequest`` message.
        """
        svc = self.client.get_service("ConversionUploadService", version=self.api_version)
        conversions = [self._build_click_conversion(r) for r in row_dicts]
        req = self.client.get_type("UploadClickConversionsRequest")
        req.customer_id = self.customer_id
        req.validate_only = validate_only
        req.partial_failure = True
        for c in conversions:
            req.conversions.append(c)
        response = svc.upload_click_conversions(request=req)
        return response

    def validate_only(self, operations: list[Any]) -> list[str]:
        """Call upload_click_conversions with validate_only=True. Returns error strings."""
        response = self._upload(operations, validate_only=True)
        errors = _extract_partial_failure_errors(response, self.client)
        return [_redact_gclids_in_error(e) for e in errors]

    def execute_mutate(self, operations: list[Any]) -> list[str]:
        """Call upload_click_conversions with validate_only=False. Returns redacted resource strings."""
        response = self._upload(operations, validate_only=False)

        # Collect accepted results as redacted references
        accepted: list[str] = []
        for result in response.results:
            for field in _CLICK_ID_FIELDS:
                val = getattr(result, field, "")
                if val:
                    accepted.append(f"conversion:{_prefix(val)}")
                    break

        # Surface partial failure errors alongside accepted count
        pf_errors = _extract_partial_failure_errors(response, self.client)
        if pf_errors:
            # Stored in apply_errors by the base class when we raise or return
            # We need to surface them — raise a special exception so the pipeline
            # captures applied_with_errors status while still returning accepted rows.
            # Instead: encode them onto self for retrieval in _post_mutate_errors.
            self._post_mutate_errors = [_redact_gclids_in_error(e) for e in pf_errors]
        else:
            self._post_mutate_errors = []

        return accepted

    def run(self, db_conn: sqlite3.Connection, *, apply: bool) -> Any:
        """Override run() to surface post-mutate partial failure errors correctly."""
        self._post_mutate_errors = []
        result = super().run(db_conn, apply=apply)

        if self._post_mutate_errors and result.status == "applied":
            # Patch the result to applied_with_errors and persist
            result.status = "applied_with_errors"
            result.apply_errors = self._post_mutate_errors
            db_conn.execute(
                """
                UPDATE mutation_plans
                SET apply_status = 'applied_with_errors',
                    apply_errors = ?
                WHERE id = ?
                """,
                (json.dumps(self._post_mutate_errors), result.plan_id),
            )
            db_conn.commit()

        return result


# ---------------------------------------------------------------------------
# Dedupe helpers
# ---------------------------------------------------------------------------


def _load_prior_prefixes(conn: sqlite3.Connection, customer_id: str) -> set[str]:
    """Read gclid prefixes from prior applied offline_conversions plans for this customer."""
    rows = conn.execute(
        """
        SELECT mutated_resource_names
        FROM mutation_plans
        WHERE writer = 'offline_conversions'
          AND customer_id = ?
          AND applied = 1
          AND mutated_resource_names IS NOT NULL
        """,
        (customer_id,),
    ).fetchall()

    prefixes: set[str] = set()
    for (json_blob,) in rows:
        try:
            names = json.loads(json_blob)
            for name in names:
                # Format: "conversion:Cj0K..."
                if name.startswith("conversion:"):
                    pfx = name.split(":", 1)[1]
                    prefixes.add(pfx)
        except (json.JSONDecodeError, ValueError):
            pass
    return prefixes


# ---------------------------------------------------------------------------
# Gclid redaction in error strings
# ---------------------------------------------------------------------------

# gclid-like tokens: 20+ base64url chars
_CLICK_ID_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{20,}")


def _redact_gclids_in_error(error_str: str) -> str:
    """Replace long opaque tokens in error messages with a 4-char prefix."""

    def _shorten(m: re.Match) -> str:
        token = m.group(0)
        return _prefix(token)

    return _CLICK_ID_TOKEN_RE.sub(_shorten, error_str)
