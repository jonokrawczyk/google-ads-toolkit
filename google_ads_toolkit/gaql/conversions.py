"""GAQL module: conversion action snapshot (health / configuration).

Populates:
  - conversion_actions (dimension only — no fact table)

This is a health snapshot: one row per conversion action, no date segment.
Upsert on conversion_action_id.

parse_row returns a single dim dict.
"""
from __future__ import annotations

from typing import Any

RESOURCE = "conversion_action"
DIMENSION_TABLE: str | None = "conversion_actions"
FACT_TABLE: str | None = None

QUERY: str = """
SELECT
  conversion_action.id,
  conversion_action.name,
  conversion_action.status,
  conversion_action.type,
  conversion_action.category,
  conversion_action.origin,
  conversion_action.primary_for_goal,
  conversion_action.include_in_conversions_metric,
  conversion_action.counting_type,
  conversion_action.click_through_lookback_window_days,
  conversion_action.view_through_lookback_window_days,
  conversion_action.value_settings.default_value,
  conversion_action.value_settings.default_currency_code,
  customer.id
FROM conversion_action
WHERE conversion_action.status IN ('ENABLED', 'HIDDEN')
""".strip()


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a GoogleAdsRow for conversion_actions upsert."""
    ca = getattr(row, "conversion_action", None)
    customer = getattr(row, "customer", None)

    customer_id = str(getattr(customer, "id", "") or "")
    conversion_action_id = str(getattr(ca, "id", "") or "")

    # value_settings nested object
    value_settings = getattr(ca, "value_settings", None) if ca else None
    default_value = getattr(value_settings, "default_value", None) if value_settings else None
    default_currency_code = (
        getattr(value_settings, "default_currency_code", None) if value_settings else None
    )
    # default_value is a float (currency); store as micros
    default_value_micros: int | None = None
    if default_value is not None:
        default_value_micros = int(float(default_value) * 1_000_000)

    now_iso = "1970-01-01T00:00:00Z"

    return {
        "conversion_action_id": conversion_action_id,
        "customer_id": customer_id,
        "name": getattr(ca, "name", None) if ca else None,
        "category": _enum_name(getattr(ca, "category", None)) if ca else None,
        "status": _enum_name(getattr(ca, "status", None)) if ca else None,
        "type": _enum_name(getattr(ca, "type", None)) if ca else None,
        "origin": _enum_name(getattr(ca, "origin", None)) if ca else None,
        "primary_for_goal": _bool_to_int(
            getattr(ca, "primary_for_goal", None)
        ) if ca else None,
        "include_in_conversions_metric": _bool_to_int(
            getattr(ca, "include_in_conversions_metric", None)
        ) if ca else None,
        "counting_type": _enum_name(getattr(ca, "counting_type", None)) if ca else None,
        "click_through_lookback_window_days": _int_val(
            getattr(ca, "click_through_lookback_window_days", None)
        ) if ca else None,
        "view_through_lookback_window_days": _int_val(
            getattr(ca, "view_through_lookback_window_days", None)
        ) if ca else None,
        "default_value_micros": default_value_micros,
        "default_currency_code": default_currency_code,
        # last_conversion_date is not available directly on conversion_action;
        # would require a separate metrics query. Set to None here.
        "last_conversion_date": None,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }


def format_query(**kwargs: Any) -> str:
    """Fill QUERY template with provided parameters."""
    return QUERY.format(**kwargs)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _enum_name(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "name"):
        return value.name
    return str(value) if value != 0 else None


def _bool_to_int(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if value else 0


def _int_val(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)
