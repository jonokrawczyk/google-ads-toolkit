"""GAQL module: ad group structure + daily performance.

Populates:
  - ad_groups (dimension)
  - ad_group_daily (fact)

parse_row returns a (dim_dict, fact_dict) tuple.
"""
from __future__ import annotations

import json
from typing import Any

RESOURCE = "ad_group"
DIMENSION_TABLE: str | None = "ad_groups"
FACT_TABLE: str | None = "ad_group_daily"

QUERY: str = """
SELECT
  ad_group.id,
  ad_group.name,
  ad_group.status,
  ad_group.type,
  ad_group.cpc_bid_micros,
  ad_group.target_cpa_micros,
  ad_group.target_roas,
  ad_group.labels,
  campaign.id,
  customer.id,
  segments.date,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions,
  metrics.conversions_value,
  metrics.ctr,
  metrics.average_cpc
FROM ad_group
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
""".strip()


# Dim-only refresh query: no date segments, no metrics. Pulls every non-REMOVED
# ad group so dim rows exist even for groups with zero activity on the pull date.
DIM_QUERY: str = """
SELECT
  ad_group.id,
  ad_group.name,
  ad_group.status,
  ad_group.type,
  ad_group.cpc_bid_micros,
  ad_group.target_cpa_micros,
  ad_group.target_roas,
  ad_group.labels,
  campaign.id,
  customer.id
FROM ad_group
WHERE ad_group.status != 'REMOVED'
""".strip()


def parse_row(row: Any) -> tuple[dict, dict]:
    """Parse a GoogleAdsRow for ad_groups + ad_group_daily upsert."""
    ad_group = getattr(row, "ad_group", None)
    campaign = getattr(row, "campaign", None)
    metrics = getattr(row, "metrics", None)
    segments = getattr(row, "segments", None)
    customer = getattr(row, "customer", None)

    ad_group_id = str(getattr(ad_group, "id", "") or "")
    campaign_id = str(getattr(campaign, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")

    labels_raw = getattr(ad_group, "labels", [])
    labels = json.dumps(list(labels_raw)) if labels_raw else None

    now_iso = "1970-01-01T00:00:00Z"

    dim_dict: dict[str, Any] = {
        "ad_group_id": ad_group_id,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "name": getattr(ad_group, "name", None),
        "status": _enum_name(getattr(ad_group, "status", None)),
        "type": _enum_name(getattr(ad_group, "type", None)),
        "cpc_bid_micros": _int_val(getattr(ad_group, "cpc_bid_micros", None)),
        "target_cpa_micros": _int_val(getattr(ad_group, "target_cpa_micros", None)),
        "target_roas": _float_val(getattr(ad_group, "target_roas", None)),
        "labels": labels,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }

    date = getattr(segments, "date", None) if segments else None

    fact_dict: dict[str, Any] = {
        "date": date,
        "ad_group_id": ad_group_id,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "impressions": _int_metric(metrics, "impressions"),
        "clicks": _int_metric(metrics, "clicks"),
        "cost_micros": _int_metric(metrics, "cost_micros"),
        "conversions": _float_metric(metrics, "conversions"),
        "conversions_value_micros": _micros_from_value(metrics, "conversions_value"),
        "ctr": _float_metric(metrics, "ctr"),
        "average_cpc_micros": _int_metric(metrics, "average_cpc"),
    }

    return dim_dict, fact_dict


def parse_dim_row(row: Any) -> dict:
    """Parse a dim-only (DIM_QUERY) row into an ad_groups dim dict."""
    dim, _ = parse_row(row)
    return dim


def format_query(**kwargs: Any) -> str:
    """Fill QUERY template with provided parameters."""
    return QUERY.format(**kwargs)


def format_dim_query() -> str:
    """Return the dim-only refresh query. No parameters."""
    return DIM_QUERY


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _enum_name(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "name"):
        return value.name
    return str(value) if value != 0 else None


def _int_val(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def _float_val(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _int_metric(metrics: Any, field: str) -> int | None:
    if metrics is None:
        return None
    val = getattr(metrics, field, None)
    if val is None:
        return None
    return int(val)


def _float_metric(metrics: Any, field: str) -> float | None:
    if metrics is None:
        return None
    val = getattr(metrics, field, None)
    if val is None:
        return None
    return float(val)


def _micros_from_value(metrics: Any, field: str) -> int | None:
    if metrics is None:
        return None
    val = getattr(metrics, field, None)
    if val is None:
        return None
    return int(float(val) * 1_000_000)
