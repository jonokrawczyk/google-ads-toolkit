"""Upsert helpers for dimension + daily fact tables.

Pullers in google_ads_toolkit/pull/ call these helpers inside a single
transaction per run. Each helper accepts an open sqlite3.Connection (so the
puller controls the transaction boundary) and a list of row dicts.

Conventions:
- Every dim table row auto-stamps first_seen_at / last_seen_at
- Every fact table is (date, entity_id) composite PK upsert
- Helpers use "INSERT ... ON CONFLICT(...) DO UPDATE SET ..." for upserts
- Callers pass dict rows keyed by the exact column names from schema.sql

This module deliberately has one helper per table so the column lists are
explicit. No dynamic SQL generation — it makes agent review and debugging
painful.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ============================================================
# Dimension upserts
# ============================================================


def upsert_account(conn: sqlite3.Connection, row: Mapping) -> None:
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO accounts (
            customer_id, descriptive_name, currency_code, time_zone,
            auto_tagging_enabled, test_account, manager,
            first_seen_at, last_seen_at
        ) VALUES (
            :customer_id, :descriptive_name, :currency_code, :time_zone,
            :auto_tagging_enabled, :test_account, :manager,
            :first_seen_at, :last_seen_at
        )
        ON CONFLICT(customer_id) DO UPDATE SET
            descriptive_name     = excluded.descriptive_name,
            currency_code        = excluded.currency_code,
            time_zone            = excluded.time_zone,
            auto_tagging_enabled = excluded.auto_tagging_enabled,
            test_account         = excluded.test_account,
            manager              = excluded.manager,
            last_seen_at         = excluded.last_seen_at
        """,
        {**row, "first_seen_at": now, "last_seen_at": now},
    )


def upsert_campaign(conn: sqlite3.Connection, row: Mapping) -> None:
    now = _now_iso()
    payload = {**row, "first_seen_at": now, "last_seen_at": now}
    conn.execute(
        """
        INSERT INTO campaigns (
            campaign_id, customer_id, name, status, serving_status,
            advertising_channel_type, advertising_channel_sub_type,
            bidding_strategy_type, bidding_strategy_id,
            target_cpa_micros, target_roas, maximize_conversions_target_cpa_micros,
            manual_cpc_enhanced, budget_id, start_date, end_date, optimization_score,
            network_settings_target_google_search,
            network_settings_target_search_network,
            network_settings_target_content_network,
            network_settings_target_partner_search_network,
            labels, first_seen_at, last_seen_at
        ) VALUES (
            :campaign_id, :customer_id, :name, :status, :serving_status,
            :advertising_channel_type, :advertising_channel_sub_type,
            :bidding_strategy_type, :bidding_strategy_id,
            :target_cpa_micros, :target_roas, :maximize_conversions_target_cpa_micros,
            :manual_cpc_enhanced, :budget_id, :start_date, :end_date, :optimization_score,
            :network_settings_target_google_search,
            :network_settings_target_search_network,
            :network_settings_target_content_network,
            :network_settings_target_partner_search_network,
            :labels, :first_seen_at, :last_seen_at
        )
        ON CONFLICT(campaign_id) DO UPDATE SET
            name = excluded.name,
            status = excluded.status,
            serving_status = excluded.serving_status,
            advertising_channel_type = excluded.advertising_channel_type,
            advertising_channel_sub_type = excluded.advertising_channel_sub_type,
            bidding_strategy_type = excluded.bidding_strategy_type,
            bidding_strategy_id = excluded.bidding_strategy_id,
            target_cpa_micros = excluded.target_cpa_micros,
            target_roas = excluded.target_roas,
            maximize_conversions_target_cpa_micros = excluded.maximize_conversions_target_cpa_micros,
            manual_cpc_enhanced = excluded.manual_cpc_enhanced,
            budget_id = excluded.budget_id,
            start_date = excluded.start_date,
            end_date = excluded.end_date,
            optimization_score = excluded.optimization_score,
            network_settings_target_google_search = excluded.network_settings_target_google_search,
            network_settings_target_search_network = excluded.network_settings_target_search_network,
            network_settings_target_content_network = excluded.network_settings_target_content_network,
            network_settings_target_partner_search_network = excluded.network_settings_target_partner_search_network,
            labels = excluded.labels,
            last_seen_at = excluded.last_seen_at
        """,
        payload,
    )


# ============================================================
# Daily fact upserts (idempotent backfill-safe)
# ============================================================


def upsert_campaign_daily(conn: sqlite3.Connection, row: Mapping) -> None:
    conn.execute(
        """
        INSERT INTO campaign_daily (
            date, campaign_id, customer_id,
            impressions, clicks, cost_micros,
            conversions, conversions_value_micros, all_conversions, view_through_conversions,
            ctr, average_cpc_micros, average_cpm_micros,
            search_impression_share,
            search_budget_lost_impression_share,
            search_rank_lost_impression_share,
            search_top_impression_share,
            search_absolute_top_impression_share,
            interactions, interaction_rate,
            cost_per_conversion_micros
        ) VALUES (
            :date, :campaign_id, :customer_id,
            :impressions, :clicks, :cost_micros,
            :conversions, :conversions_value_micros, :all_conversions, :view_through_conversions,
            :ctr, :average_cpc_micros, :average_cpm_micros,
            :search_impression_share,
            :search_budget_lost_impression_share,
            :search_rank_lost_impression_share,
            :search_top_impression_share,
            :search_absolute_top_impression_share,
            :interactions, :interaction_rate,
            :cost_per_conversion_micros
        )
        ON CONFLICT(date, campaign_id) DO UPDATE SET
            impressions = excluded.impressions,
            clicks = excluded.clicks,
            cost_micros = excluded.cost_micros,
            conversions = excluded.conversions,
            conversions_value_micros = excluded.conversions_value_micros,
            all_conversions = excluded.all_conversions,
            view_through_conversions = excluded.view_through_conversions,
            ctr = excluded.ctr,
            average_cpc_micros = excluded.average_cpc_micros,
            average_cpm_micros = excluded.average_cpm_micros,
            search_impression_share = excluded.search_impression_share,
            search_budget_lost_impression_share = excluded.search_budget_lost_impression_share,
            search_rank_lost_impression_share = excluded.search_rank_lost_impression_share,
            search_top_impression_share = excluded.search_top_impression_share,
            search_absolute_top_impression_share = excluded.search_absolute_top_impression_share,
            interactions = excluded.interactions,
            interaction_rate = excluded.interaction_rate,
            cost_per_conversion_micros = excluded.cost_per_conversion_micros
        """,
        row,
    )


# ---------------- Provenance helpers ----------------


def start_pull_run(
    conn: sqlite3.Connection,
    *,
    puller: str,
    customer_id: str,
    api_version: str,
    date_range_start: str | None = None,
    date_range_end: str | None = None,
) -> int:
    """Insert a pull_runs row with status='running' and return the row id."""
    cur = conn.execute(
        """
        INSERT INTO pull_runs (
            started_at, puller, customer_id, api_version,
            date_range_start, date_range_end, status, rows_written
        ) VALUES (
            :started_at, :puller, :customer_id, :api_version,
            :date_range_start, :date_range_end, 'running', 0
        )
        """,
        {
            "started_at": _now_iso(),
            "puller": puller,
            "customer_id": customer_id,
            "api_version": api_version,
            "date_range_start": date_range_start,
            "date_range_end": date_range_end,
        },
    )
    return int(cur.lastrowid or 0)


def finish_pull_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    rows_written: int,
    tables_touched: Iterable[str],
    duration_ms: int,
    error: str | None = None,
) -> None:
    """Update a pull_runs row to mark completion."""
    import json

    conn.execute(
        """
        UPDATE pull_runs
        SET ended_at = :ended_at,
            status = :status,
            rows_written = :rows_written,
            tables_touched = :tables_touched,
            duration_ms = :duration_ms,
            error = :error
        WHERE id = :run_id
        """,
        {
            "ended_at": _now_iso(),
            "status": status,
            "rows_written": rows_written,
            "tables_touched": json.dumps(list(tables_touched)),
            "duration_ms": duration_ms,
            "error": error,
            "run_id": run_id,
        },
    )


def log_mutation_plan(
    conn: sqlite3.Connection,
    *,
    writer: str,
    customer_id: str | None,
    plan_yaml: str,
    plan_hash: str,
    source_finding_id: int | None,
    source_spec_path: str | None,
    validate_only_status: str,
    validate_only_errors: str | None,
    apply_status: str,
    api_version: str,
    operator: str,
) -> int:
    """Insert a new row into mutation_plans for a dry-run. Returns the row id."""
    cur = conn.execute(
        """
        INSERT INTO mutation_plans (
            created_at, writer, customer_id, plan_yaml, plan_hash,
            source_finding_id, source_spec_path,
            validate_only_status, validate_only_errors,
            applied, apply_status, api_version, operator
        ) VALUES (
            :created_at, :writer, :customer_id, :plan_yaml, :plan_hash,
            :source_finding_id, :source_spec_path,
            :validate_only_status, :validate_only_errors,
            0, :apply_status, :api_version, :operator
        )
        """,
        {
            "created_at": _now_iso(),
            "writer": writer,
            "customer_id": customer_id,
            "plan_yaml": plan_yaml,
            "plan_hash": plan_hash,
            "source_finding_id": source_finding_id,
            "source_spec_path": source_spec_path,
            "validate_only_status": validate_only_status,
            "validate_only_errors": validate_only_errors,
            "apply_status": apply_status,
            "api_version": api_version,
            "operator": operator,
        },
    )
    return int(cur.lastrowid or 0)


def mark_mutation_plan_applied(
    conn: sqlite3.Connection,
    plan_id: int,
    *,
    apply_status: str,
    apply_errors: str | None,
    mutated_resource_names: str | None,
) -> None:
    """Update a mutation_plans row after an --apply execution."""
    conn.execute(
        """
        UPDATE mutation_plans
        SET applied = 1,
            applied_at = :applied_at,
            apply_status = :apply_status,
            apply_errors = :apply_errors,
            mutated_resource_names = :mutated_resource_names
        WHERE id = :plan_id
        """,
        {
            "applied_at": _now_iso(),
            "apply_status": apply_status,
            "apply_errors": apply_errors,
            "mutated_resource_names": mutated_resource_names,
            "plan_id": plan_id,
        },
    )


# ============================================================
# Generic dim / fact upsert helpers (used by pull/base.py for tables
# not yet covered by a named helper above)
# ============================================================

# Table → primary key column(s).  Composite PKs are expressed as tuples.
# Read from schema.sql — keep in sync when the schema changes.
_DIM_PKS: dict[str, str | tuple[str, ...]] = {
    "accounts": "customer_id",
    "campaigns": "campaign_id",
    "campaign_budgets": "budget_id",
    "ad_groups": "ad_group_id",
    "keywords": ("ad_group_id", "criterion_id"),
    "ads": ("ad_group_id", "ad_id"),
    "extensions": ("feed_item_id", "attached_entity_id"),
    "conversion_actions": "conversion_action_id",
    "user_lists": "user_list_id",
    "shared_sets": "shared_set_id",
    "shared_criteria": ("shared_set_id", "criterion_id"),
    "campaign_shared_sets": ("campaign_id", "shared_set_id"),
    "customer_negative_criteria": "criterion_id",
    "campaign_negative_criteria": ("campaign_id", "criterion_id"),
    "ad_group_negative_criteria": ("ad_group_id", "criterion_id"),
}

_FACT_PKS: dict[str, tuple[str, ...]] = {
    "campaign_daily": ("date", "campaign_id"),
    "ad_group_daily": ("date", "ad_group_id"),
    "keyword_daily": ("date", "ad_group_id", "criterion_id"),
    "ad_daily": ("date", "ad_group_id", "ad_id"),
    "search_term_daily": ("date", "ad_group_id", "search_term"),
    "extension_daily": ("date", "feed_item_id", "attached_entity_id"),
    "audience_daily": ("date", "ad_group_id", "criterion_id"),
    "campaign_segmented_daily": ("date", "campaign_id", "segment_type", "segment_value"),
    "pacing_events": ("captured_at", "campaign_id"),
}


def upsert_dim_generic(conn: sqlite3.Connection, table: str, row: Mapping) -> None:
    """Generic dim upsert: preserves first_seen_at, updates last_seen_at.

    Uses INSERT ... ON CONFLICT(pk) DO UPDATE SET for idempotency.
    The row dict must contain all required columns; missing optional columns
    default to None via the parameter binding.
    """
    now = _now_iso()
    payload = dict(row)
    payload.setdefault("first_seen_at", now)
    payload["last_seen_at"] = now

    pk = _DIM_PKS.get(table)
    if pk is None:
        # Fall back to a plain INSERT OR REPLACE if we don't know the PK
        cols = ", ".join(payload.keys())
        placeholders = ", ".join(f":{k}" for k in payload.keys())
        conn.execute(
            f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({placeholders})",
            payload,
        )
        return

    pk_cols: tuple[str, ...]
    if isinstance(pk, str):
        pk_cols = (pk,)
    else:
        pk_cols = pk

    cols = list(payload.keys())
    col_str = ", ".join(cols)
    placeholder_str = ", ".join(f":{c}" for c in cols)
    # All non-PK columns get updated on conflict; first_seen_at is preserved
    update_cols = [
        c for c in cols if c not in pk_cols and c != "first_seen_at"
    ]
    if not update_cols:
        # Nothing to update — just ignore conflicts
        conn.execute(
            f"INSERT OR IGNORE INTO {table} ({col_str}) VALUES ({placeholder_str})",
            payload,
        )
        return

    conflict_target = ", ".join(pk_cols)
    update_str = ", ".join(f"{c} = excluded.{c}" for c in update_cols)
    sql = (
        f"INSERT INTO {table} ({col_str}) VALUES ({placeholder_str}) "
        f"ON CONFLICT({conflict_target}) DO UPDATE SET {update_str}"
    )
    conn.execute(sql, payload)


def upsert_fact_generic(conn: sqlite3.Connection, table: str, row: Mapping) -> None:
    """Generic fact upsert: overwrites all metrics on composite PK conflict."""
    pk_cols = _FACT_PKS.get(table)
    if pk_cols is None:
        # Unknown table — plain INSERT OR REPLACE
        payload = dict(row)
        cols = ", ".join(payload.keys())
        placeholders = ", ".join(f":{k}" for k in payload.keys())
        conn.execute(
            f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({placeholders})",
            payload,
        )
        return

    payload = dict(row)
    cols = list(payload.keys())
    col_str = ", ".join(cols)
    placeholder_str = ", ".join(f":{c}" for c in cols)
    update_cols = [c for c in cols if c not in pk_cols]
    conflict_target = ", ".join(pk_cols)

    if not update_cols:
        conn.execute(
            f"INSERT OR IGNORE INTO {table} ({col_str}) VALUES ({placeholder_str})",
            payload,
        )
        return

    update_str = ", ".join(f"{c} = excluded.{c}" for c in update_cols)
    sql = (
        f"INSERT INTO {table} ({col_str}) VALUES ({placeholder_str}) "
        f"ON CONFLICT({conflict_target}) DO UPDATE SET {update_str}"
    )
    conn.execute(sql, payload)


def insert_finding(
    conn: sqlite3.Connection,
    *,
    detector: str,
    severity: str,
    scope: str | None,
    entity_type: str | None,
    entity_id: str | None,
    entity_name: str | None,
    customer_id: str | None,
    summary: str,
    details: str | None,
    recommended_action: str | None,
) -> int:
    """Insert a findings row. Returns the row id."""
    cur = conn.execute(
        """
        INSERT INTO findings (
            detected_at, detector, severity, scope,
            entity_type, entity_id, entity_name, customer_id,
            summary, details, recommended_action, status
        ) VALUES (
            :detected_at, :detector, :severity, :scope,
            :entity_type, :entity_id, :entity_name, :customer_id,
            :summary, :details, :recommended_action, 'new'
        )
        """,
        {
            "detected_at": _now_iso(),
            "detector": detector,
            "severity": severity,
            "scope": scope,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "entity_name": entity_name,
            "customer_id": customer_id,
            "summary": summary,
            "details": details,
            "recommended_action": recommended_action,
        },
    )
    return int(cur.lastrowid or 0)
