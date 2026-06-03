"""Pull base layer — shared machinery for all pull orchestrators.

Provides:
- PullContext: per-run dataclass
- run_query: search_stream wrapper with retry on transient errors
- begin_run / finalize_run: pull_runs provenance helpers
- run_puller_module: per-gaql-module wrapper (handles NotImplementedError +
  GoogleAdsException gracefully per GA-1 gap rules)

Single transaction rule:
    begin_run opens the sqlite connection and starts a transaction.
    finalize_run commits (or the caller rolls back on hard failure).
    All sub-module upserts run inside that transaction.
"""
from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import ModuleType
from typing import TYPE_CHECKING, Any

from rich.console import Console

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.db.snapshot import finish_pull_run, start_pull_run
from google_ads_toolkit.util.secrets import redact

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)
console = Console(stderr=True)

# Transient gRPC status codes that warrant a retry
_RETRYABLE_CODES = frozenset({"UNAVAILABLE", "DEADLINE_EXCEEDED", "RESOURCE_EXHAUSTED"})
_MAX_RETRIES = 3
_BACKOFF_START = 2.0  # seconds


@dataclass
class PullContext:
    """Runtime context shared across all sub-module pulls within a single run."""

    db_path: object  # Path
    client: Any  # GoogleAdsClient
    customer_id: str
    started_at: datetime
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    # Open connection + transaction for the entire run
    conn: sqlite3.Connection | None = field(default=None, repr=False)


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_retryable(exc: Exception) -> bool:
    """Return True if exc is a GoogleAdsException with a retryable status code."""
    # We check for the attribute pattern rather than importing the class
    # to keep the module importable when the SDK is not installed (test mode).
    msg = str(exc)
    for code in _RETRYABLE_CODES:
        if code in msg:
            return True
    status = getattr(exc, "status", None)
    if status is not None:
        status_name = getattr(status, "name", str(status))
        if status_name in _RETRYABLE_CODES:
            return True
    # google-ads-python wraps errors; check failure field
    error = getattr(exc, "error", None)
    if error is not None:
        code_val = getattr(error, "code", None)
        if code_val is not None:
            code_name = getattr(code_val, "name", str(code_val))
            if code_name in _RETRYABLE_CODES:
                return True
    return False


def run_query(
    ctx: PullContext,
    query: str,
) -> Iterator[Any]:
    """Wrap GoogleAdsService.search_stream with retries for transient errors.

    Yields GoogleAdsRow objects. Raises on non-retryable GoogleAdsException
    (caller logs and continues). After _MAX_RETRIES the last exception re-raises.

    Note: search_stream does not support page_size — all results arrive in a
    single streaming response. Use search() with page_size for paginated calls.
    """
    ga_service = ctx.client.get_service("GoogleAdsService")
    attempt = 0
    delay = _BACKOFF_START
    last_exc: Exception | None = None

    while attempt <= _MAX_RETRIES:
        try:
            request = ctx.client.get_type("SearchGoogleAdsStreamRequest")
            request.customer_id = ctx.customer_id
            request.query = query

            stream = ga_service.search_stream(request=request)
            for batch in stream:
                yield from batch.results
            return
        except Exception as exc:  # noqa: BLE001
            # Identify GoogleAdsException by class name to avoid hard import
            is_google_ads_exc = type(exc).__name__ in (
                "GoogleAdsException",
                "GoogleAdsFailure",
            ) or hasattr(exc, "failure")
            if is_google_ads_exc and _is_retryable(exc):
                last_exc = exc
                attempt += 1
                if attempt > _MAX_RETRIES:
                    break
                console.print(
                    f"[yellow]transient error (attempt {attempt}/{_MAX_RETRIES}), "
                    f"retrying in {delay:.0f}s:[/yellow] {type(exc).__name__}"
                )
                time.sleep(delay)
                delay *= 2
                continue
            # Non-retryable: re-raise to outer caller
            raise

    # Exhausted retries
    if last_exc is not None:
        raise last_exc


def begin_run(
    db_path: object,
    puller_name: str,
    customer_id: str,
    api_version: str,
    date_range_start: str | None = None,
    date_range_end: str | None = None,
) -> tuple[sqlite3.Connection, int]:
    """Open a connection, ensure schema, begin a transaction, insert pull_runs row.

    Returns (conn, run_id). Caller must call finalize_run when done.
    The connection is left open with an active transaction.
    """
    apply_schema(db_path)
    conn = get_connection(db_path)
    conn.execute("BEGIN")
    run_id = start_pull_run(
        conn,
        puller=puller_name,
        customer_id=customer_id,
        api_version=api_version,
        date_range_start=date_range_start,
        date_range_end=date_range_end,
    )
    return conn, run_id


def finalize_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    rows_written: int,
    tables_touched: list[str],
    started_at: datetime,
    error: str | None = None,
) -> None:
    """Update pull_runs and commit (or keep the transaction for the caller to ROLLBACK)."""
    ended_at = datetime.now(UTC)
    duration_ms = int((ended_at - started_at).total_seconds() * 1000)
    finish_pull_run(
        conn,
        run_id,
        status=status,
        rows_written=rows_written,
        tables_touched=tables_touched,
        duration_ms=duration_ms,
        error=error,
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Per-gaql-module snapshot helpers
# ---------------------------------------------------------------------------


def _upsert_dim_row(conn: sqlite3.Connection, module: ModuleType, dim: dict) -> None:
    """Dispatch dim dict to the correct snapshot helper."""
    from google_ads_toolkit.db import snapshot as snap

    table = getattr(module, "DIMENSION_TABLE", None)
    if not table or not dim:
        return

    # Dispatch to named helpers for tables that have them
    _NAMED: dict[str, Any] = {
        "accounts": snap.upsert_account,
        "campaigns": snap.upsert_campaign,
    }
    helper = _NAMED.get(table)
    if helper:
        helper(conn, dim)
    else:
        snap.upsert_dim_generic(conn, table, dim)


def _upsert_fact_row(conn: sqlite3.Connection, module: ModuleType, fact: dict) -> None:
    """Dispatch fact dict to the correct snapshot helper."""
    from google_ads_toolkit.db import snapshot as snap

    table = getattr(module, "FACT_TABLE", None)
    if not table or not fact:
        return

    _NAMED_FACT: dict[str, Any] = {
        "campaign_daily": snap.upsert_campaign_daily,
    }
    helper = _NAMED_FACT.get(table)
    if helper:
        helper(conn, fact)
    else:
        snap.upsert_fact_generic(conn, table, fact)


def _upsert_finding_row(conn: sqlite3.Connection, finding: dict) -> None:
    """Insert a finding row (for recommendations module)."""
    from google_ads_toolkit.db.snapshot import insert_finding

    insert_finding(
        conn,
        detector=finding.get("detector", "recommendations"),
        severity=finding.get("severity", "info"),
        scope=finding.get("scope"),
        entity_type=finding.get("entity_type"),
        entity_id=finding.get("entity_id"),
        entity_name=finding.get("entity_name"),
        customer_id=finding.get("customer_id"),
        summary=finding.get("summary", ""),
        details=finding.get("details"),
        recommended_action=finding.get("recommended_action"),
    )


def _insert_change_event_row(conn: sqlite3.Connection, row: dict) -> None:
    """Insert a change_events row (INSERT OR IGNORE on composite PK)."""
    conn.execute(
        """
        INSERT OR IGNORE INTO change_events (
            change_date_time, customer_id, resource_type, resource_name,
            change_type, changed_fields, old_resource_json, new_resource_json,
            user_email, client_type
        ) VALUES (
            :change_date_time, :customer_id, :resource_type, :resource_name,
            :change_type, :changed_fields, :old_resource_json, :new_resource_json,
            :user_email, :client_type
        )
        """,
        row,
    )


# ---------------------------------------------------------------------------
# Module-level runner
# ---------------------------------------------------------------------------


def run_dim_refresh_module(
    ctx: PullContext,
    gaql_module: ModuleType,
) -> tuple[int, str, str | None]:
    """Run the dim-only refresh query for a module, upserting dim rows only.

    This ensures dim tables contain every non-REMOVED entity regardless of
    whether that entity had any activity on the pull date. New campaigns,
    ad groups, keywords, ads, or extensions created but not yet serving
    would otherwise be invisible to downstream diagnose/report queries.

    A module "supports" dim refresh if it defines `format_dim_query()` and
    `parse_dim_row(row)`. Modules without these attributes are skipped.

    Soft failures (NotImplementedError, GoogleAdsException) are returned as
    status tuples — they do NOT roll back the enclosing transaction.

    Returns (rows_written, status, error_str) where status is one of:
      'ok', 'skipped', 'partial_failure'
    """
    module_name = gaql_module.__name__.split(".")[-1]
    conn = ctx.conn
    if conn is None:
        raise RuntimeError("PullContext.conn must be set before calling run_dim_refresh_module")

    format_dim_query = getattr(gaql_module, "format_dim_query", None)
    parse_dim_row = getattr(gaql_module, "parse_dim_row", None)
    if format_dim_query is None or parse_dim_row is None:
        return 0, "skipped", "module does not support dim-refresh"

    try:
        query = format_dim_query()
    except NotImplementedError as exc:
        reason = redact(str(exc))
        logger.info("skipped dim-refresh %s: %s", module_name, reason)
        return 0, "skipped", reason

    rows_written = 0
    try:
        for api_row in run_query(ctx, query):
            dim = parse_dim_row(api_row)
            _upsert_dim_row(conn, gaql_module, dim)
            rows_written += 1
    except Exception as exc:  # noqa: BLE001
        is_google_ads_exc = type(exc).__name__ in (
            "GoogleAdsException",
            "GoogleAdsFailure",
        ) or hasattr(exc, "failure")
        if is_google_ads_exc:
            err = redact(str(exc))
            logger.warning("GoogleAdsException in dim-refresh %s: %s", module_name, err)
            return rows_written, "partial_failure", err
        # Non-google-ads exception: re-raise to roll back the whole transaction
        raise

    return rows_written, "ok", None


def run_puller_module(
    ctx: PullContext,
    gaql_module: ModuleType,
    query_kwargs: dict[str, Any],
) -> tuple[int, str, str | None]:
    """Run a single gaql module against the API and upsert results.

    Returns (rows_written, status, error_str) where status is one of:
      'ok', 'skipped', 'partial_failure'

    Soft failures (NotImplementedError, GoogleAdsException) are returned as
    status tuples — they do NOT roll back the enclosing transaction.
    """
    module_name = gaql_module.__name__.split(".")[-1]
    conn = ctx.conn
    if conn is None:
        raise RuntimeError("PullContext.conn must be set before calling run_puller_module")

    # ---- format_query: NotImplementedError → skipped ----
    try:
        query = gaql_module.format_query(**query_kwargs)
    except NotImplementedError as exc:
        reason = redact(str(exc))
        logger.info("skipped %s: %s", module_name, reason)
        return 0, "skipped", reason

    # ---- Special handling: change_history wraps in try/except GoogleAdsException ----
    is_change_history = module_name == "change_history"

    rows_written = 0
    is_recommendations = module_name == "recommendations"
    is_audiences = module_name == "audiences"

    try:
        for api_row in run_query(ctx, query):
            # Recommendations write to findings, not dim/fact
            if is_recommendations:
                parsed = gaql_module.parse_row(api_row)
                _upsert_finding_row(conn, parsed)
                rows_written += 1
                continue

            # change_history writes to change_events
            if is_change_history:
                parsed = gaql_module.parse_row(api_row)
                _insert_change_event_row(conn, parsed)
                rows_written += 1
                continue

            parsed = gaql_module.parse_row(api_row)

            if isinstance(parsed, tuple):
                dim, fact = parsed
                _upsert_dim_row(conn, gaql_module, dim)
                _upsert_fact_row(conn, gaql_module, fact)
            else:
                # Single dict: could be dim-only or fact-only
                dim_table = getattr(gaql_module, "DIMENSION_TABLE", None)
                fact_table = getattr(gaql_module, "FACT_TABLE", None)
                if dim_table and not fact_table:
                    _upsert_dim_row(conn, gaql_module, parsed)
                elif fact_table and not dim_table:
                    _upsert_fact_row(conn, gaql_module, parsed)
                else:
                    # Shouldn't happen, but upsert as dim as fallback
                    _upsert_dim_row(conn, gaql_module, parsed)

            rows_written += 1

        # Audiences module also needs a second query for user_list metadata
        if is_audiences:
            from google_ads_toolkit.gaql import audiences as aud_mod

            ul_query = aud_mod.USER_LIST_QUERY
            for api_row in run_query(ctx, ul_query):
                dim = aud_mod.parse_user_list_row(api_row)
                from google_ads_toolkit.db.snapshot import upsert_dim_generic

                upsert_dim_generic(conn, "user_lists", dim)
                rows_written += 1

    except Exception as exc:  # noqa: BLE001
        is_google_ads_exc = type(exc).__name__ in (
            "GoogleAdsException",
            "GoogleAdsFailure",
        ) or hasattr(exc, "failure")

        if is_change_history and is_google_ads_exc:
            err = redact(str(exc))
            logger.warning("partial_failure in change_history: %s", err)
            return rows_written, "partial_failure", err

        if is_google_ads_exc:
            err = redact(str(exc))
            logger.warning("GoogleAdsException in %s: %s", module_name, err)
            return rows_written, "partial_failure", err

        # Non-google-ads exception: re-raise to roll back the whole transaction
        raise

    return rows_written, "ok", None
