"""GAQL module: audience (user_list) criterion performance + user list metadata.

Populates:
  - user_lists (dimension)
  - audience_daily (fact)

DESIGN NOTE: The Google Ads API does not let you join user_list metadata
(name, size, match_rate) with ad_group_criterion in a single GAQL query.
Two separate queries are required:

  1. QUERY (this module) — ad_group_criterion WHERE type = 'USER_LIST'
     with daily metrics → audience_daily fact.
  2. USER_LIST_QUERY — user_list resource → user_lists dimension.

The puller (pull/audiences.py) must issue both queries. This module
exposes both QUERY and USER_LIST_QUERY, and two parse functions:
parse_row (fact + partial dim) and parse_user_list_row (full dim).

parse_row returns a (dim_dict, fact_dict) tuple where dim_dict contains
only the columns derivable from the criterion row (user_list_id from
resource name). The full user_lists row is populated by parse_user_list_row.
"""
from __future__ import annotations

import re
from typing import Any

RESOURCE = "ad_group_audience_view"
DIMENSION_TABLE: str | None = "user_lists"
FACT_TABLE: str | None = "audience_daily"

# Query 1: audience performance via ad_group_audience_view
# ad_group_audience_view is the metrics-compatible resource for audience
# criterion performance. Dimension fields reference through ad_group_criterion.
QUERY: str = """
SELECT
  ad_group_criterion.criterion_id,
  ad_group_criterion.user_list.user_list,
  ad_group_criterion.bid_modifier,
  ad_group_criterion.status,
  ad_group.id,
  campaign.id,
  customer.id,
  segments.date,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions
FROM ad_group_audience_view
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
  AND ad_group_criterion.status != 'REMOVED'
""".strip()

# Query 2: user list metadata (sizes, match rate)
USER_LIST_QUERY: str = """
SELECT
  user_list.id,
  user_list.name,
  user_list.description,
  user_list.type,
  user_list.membership_status,
  user_list.membership_life_span,
  user_list.size_for_search,
  user_list.size_for_display,
  user_list.eligible_for_search,
  user_list.match_rate_percentage,
  user_list.crm_based_user_list.upload_key_type,
  user_list.crm_based_user_list.data_source_type,
  user_list.closing_reason,
  customer.id
FROM user_list
""".strip()

_USER_LIST_ID_PATTERN = re.compile(r"userLists/(\d+)")


def parse_row(row: Any) -> tuple[dict, dict]:
    """Parse a criterion row for audience_daily (and stub dim row)."""
    criterion = getattr(row, "ad_group_criterion", None)
    ad_group = getattr(row, "ad_group", None)
    campaign = getattr(row, "campaign", None)
    metrics = getattr(row, "metrics", None)
    segments = getattr(row, "segments", None)
    customer = getattr(row, "customer", None)

    criterion_id = str(getattr(criterion, "criterion_id", "") or "")
    ad_group_id = str(getattr(ad_group, "id", "") or "")
    campaign_id = str(getattr(campaign, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")
    date = getattr(segments, "date", None) if segments else None

    # Extract user_list_id from criterion's user_list.user_list resource name
    user_list_resource = ""
    user_list_obj = getattr(criterion, "user_list", None) if criterion else None
    if user_list_obj:
        user_list_resource = getattr(user_list_obj, "user_list", "") or ""
    m = _USER_LIST_ID_PATTERN.search(user_list_resource)
    user_list_id = m.group(1) if m else None

    now_iso = "1970-01-01T00:00:00Z"

    # Minimal dim stub — the real user_lists row comes from parse_user_list_row
    dim_dict: dict[str, Any] = {
        "user_list_id": user_list_id or "",
        "customer_id": customer_id,
        "name": None,
        "description": None,
        "type": None,
        "membership_status": None,
        "membership_life_span_days": None,
        "size_for_search": None,
        "size_for_display": None,
        "match_rate_percentage": None,
        "upload_key_type": None,
        "data_source_type": None,
        "closing_reason": None,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }

    fact_dict: dict[str, Any] = {
        "date": date,
        "criterion_id": criterion_id,
        "ad_group_id": ad_group_id,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "user_list_id": user_list_id,
        "bid_modifier": _float_val(getattr(criterion, "bid_modifier", None)) if criterion else None,
        "impressions": _int_metric(metrics, "impressions"),
        "clicks": _int_metric(metrics, "clicks"),
        "cost_micros": _int_metric(metrics, "cost_micros"),
        "conversions": _float_metric(metrics, "conversions"),
    }

    return dim_dict, fact_dict


def parse_user_list_row(row: Any) -> dict[str, Any]:
    """Parse a user_list resource row for user_lists dimension upsert."""
    ul = getattr(row, "user_list", None)
    customer = getattr(row, "customer", None)

    user_list_id = str(getattr(ul, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")

    crm = getattr(ul, "crm_based_user_list", None) if ul else None

    now_iso = "1970-01-01T00:00:00Z"

    return {
        "user_list_id": user_list_id,
        "customer_id": customer_id,
        "name": getattr(ul, "name", None) if ul else None,
        "description": getattr(ul, "description", None) if ul else None,
        "type": _enum_name(getattr(ul, "type", None)) if ul else None,
        "membership_status": _enum_name(
            getattr(ul, "membership_status", None)
        ) if ul else None,
        "membership_life_span_days": _int_val(
            getattr(ul, "membership_life_span", None)
        ) if ul else None,
        "size_for_search": _int_val(getattr(ul, "size_for_search", None)) if ul else None,
        "size_for_display": _int_val(getattr(ul, "size_for_display", None)) if ul else None,
        "match_rate_percentage": _float_val(
            getattr(ul, "match_rate_percentage", None)
        ) if ul else None,
        "upload_key_type": _enum_name(
            getattr(crm, "upload_key_type", None)
        ) if crm else None,
        "data_source_type": _enum_name(
            getattr(crm, "data_source_type", None)
        ) if crm else None,
        "closing_reason": _enum_name(getattr(ul, "closing_reason", None)) if ul else None,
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
