"""GAQL module: campaign structure + daily performance + impression share.

Populates:
  - campaigns (dimension)
  - campaign_daily (fact)

parse_row returns a (dim_dict, fact_dict) tuple.
"""
from __future__ import annotations

import json
import re
from typing import Any

RESOURCE = "campaign"
DIMENSION_TABLE: str | None = "campaigns"
FACT_TABLE: str | None = "campaign_daily"

QUERY: str = """
SELECT
  campaign.id,
  campaign.resource_name,
  campaign.name,
  campaign.status,
  campaign.serving_status,
  campaign.advertising_channel_type,
  campaign.advertising_channel_sub_type,
  campaign.bidding_strategy_type,
  campaign.bidding_strategy,
  campaign.target_cpa.target_cpa_micros,
  campaign.target_roas.target_roas,
  campaign.maximize_conversions.target_cpa_micros,
  campaign.manual_cpc.enhanced_cpc_enabled,
  campaign.campaign_budget,
  campaign.start_date,
  campaign.end_date,
  campaign.optimization_score,
  campaign.network_settings.target_google_search,
  campaign.network_settings.target_search_network,
  campaign.network_settings.target_content_network,
  campaign.network_settings.target_partner_search_network,
  campaign.labels,
  customer.id,
  segments.date,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions,
  metrics.conversions_value,
  metrics.all_conversions,
  metrics.view_through_conversions,
  metrics.ctr,
  metrics.average_cpc,
  metrics.average_cpm,
  metrics.search_impression_share,
  metrics.search_budget_lost_impression_share,
  metrics.search_rank_lost_impression_share,
  metrics.search_top_impression_share,
  metrics.search_absolute_top_impression_share,
  metrics.interactions,
  metrics.interaction_rate,
  metrics.cost_per_conversion
FROM campaign
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
""".strip()


# Dim-only refresh query: no date segments, no metrics. Pulls every non-REMOVED
# campaign so dim rows exist in SQLite even for campaigns with zero activity on
# the pull date (new launches, paused campaigns, etc.).
DIM_QUERY: str = """
SELECT
  campaign.id,
  campaign.resource_name,
  campaign.name,
  campaign.status,
  campaign.serving_status,
  campaign.advertising_channel_type,
  campaign.advertising_channel_sub_type,
  campaign.bidding_strategy_type,
  campaign.bidding_strategy,
  campaign.target_cpa.target_cpa_micros,
  campaign.target_roas.target_roas,
  campaign.maximize_conversions.target_cpa_micros,
  campaign.manual_cpc.enhanced_cpc_enabled,
  campaign.campaign_budget,
  campaign.start_date,
  campaign.end_date,
  campaign.optimization_score,
  campaign.network_settings.target_google_search,
  campaign.network_settings.target_search_network,
  campaign.network_settings.target_content_network,
  campaign.network_settings.target_partner_search_network,
  campaign.labels,
  customer.id
FROM campaign
WHERE campaign.status != 'REMOVED'
""".strip()


def _extract_id_from_resource_name(resource_name: str, resource_type: str) -> str | None:
    """Extract numeric ID from a resource name like 'customers/X/campaigns/Y'."""
    if not resource_name:
        return None
    pattern = rf"{resource_type}/(\d+)"
    match = re.search(pattern, resource_name)
    return match.group(1) if match else None


def parse_row(row: Any) -> tuple[dict, dict]:
    """Parse a GoogleAdsRow for campaign + campaign_daily upsert."""
    campaign = getattr(row, "campaign", None)
    metrics = getattr(row, "metrics", None)
    segments = getattr(row, "segments", None)
    customer = getattr(row, "customer", None)

    campaign_id = str(getattr(campaign, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")

    # Budget ID from resource name like "customers/X/campaignBudgets/Y"
    budget_resource = getattr(campaign, "campaign_budget", "") or ""
    budget_id = _extract_id_from_resource_name(budget_resource, "campaignBudgets")

    # Bidding strategy ID from resource name
    bidding_strategy_resource = getattr(campaign, "bidding_strategy", "") or ""
    bidding_strategy_id = _extract_id_from_resource_name(
        bidding_strategy_resource, "biddingStrategies"
    )

    # Labels: iterate repeated field
    labels_raw = getattr(campaign, "labels", [])
    labels = json.dumps(list(labels_raw)) if labels_raw else None

    now_iso = "1970-01-01T00:00:00Z"  # placeholder; pull layer overwrites this

    dim_dict: dict[str, Any] = {
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "name": getattr(campaign, "name", None),
        "status": _enum_name(getattr(campaign, "status", None)),
        "serving_status": _enum_name(getattr(campaign, "serving_status", None)),
        "advertising_channel_type": _enum_name(
            getattr(campaign, "advertising_channel_type", None)
        ),
        "advertising_channel_sub_type": _enum_name(
            getattr(campaign, "advertising_channel_sub_type", None)
        ),
        "bidding_strategy_type": _enum_name(
            getattr(campaign, "bidding_strategy_type", None)
        ),
        "bidding_strategy_id": bidding_strategy_id,
        "target_cpa_micros": _getattr_nested(campaign, "target_cpa", "target_cpa_micros"),
        "target_roas": _getattr_nested(campaign, "target_roas", "target_roas"),
        "maximize_conversions_target_cpa_micros": _getattr_nested(
            campaign, "maximize_conversions", "target_cpa_micros"
        ),
        "manual_cpc_enhanced": _bool_to_int(
            _getattr_nested(campaign, "manual_cpc", "enhanced_cpc_enabled")
        ),
        "budget_id": budget_id,
        # campaign.start_date / end_date are DATE strings (YYYY-MM-DD). The pre-v23
        # start_date_time/end_date_time TIMESTAMP fields were removed, so we now read
        # the DATE fields directly. _date_only is defensive in case the proto ever
        # surfaces a trailing time component.
        "start_date": _date_only(getattr(campaign, "start_date", None)),
        "end_date": _date_only(getattr(campaign, "end_date", None)),
        "optimization_score": getattr(campaign, "optimization_score", None),
        "network_settings_target_google_search": _bool_to_int(
            _getattr_nested(campaign, "network_settings", "target_google_search")
        ),
        "network_settings_target_search_network": _bool_to_int(
            _getattr_nested(campaign, "network_settings", "target_search_network")
        ),
        "network_settings_target_content_network": _bool_to_int(
            _getattr_nested(campaign, "network_settings", "target_content_network")
        ),
        "network_settings_target_partner_search_network": _bool_to_int(
            _getattr_nested(campaign, "network_settings", "target_partner_search_network")
        ),
        "labels": labels,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }

    date = getattr(segments, "date", None) if segments else None

    fact_dict: dict[str, Any] = {
        "date": date,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "impressions": _int_metric(metrics, "impressions"),
        "clicks": _int_metric(metrics, "clicks"),
        "cost_micros": _int_metric(metrics, "cost_micros"),
        "conversions": _float_metric(metrics, "conversions"),
        "conversions_value_micros": _micros_from_value(metrics, "conversions_value"),
        "all_conversions": _float_metric(metrics, "all_conversions"),
        "view_through_conversions": _float_metric(metrics, "view_through_conversions"),
        "ctr": _float_metric(metrics, "ctr"),
        "average_cpc_micros": _int_metric(metrics, "average_cpc"),
        "average_cpm_micros": _int_metric(metrics, "average_cpm"),
        "search_impression_share": _float_metric(metrics, "search_impression_share"),
        "search_budget_lost_impression_share": _float_metric(
            metrics, "search_budget_lost_impression_share"
        ),
        "search_rank_lost_impression_share": _float_metric(
            metrics, "search_rank_lost_impression_share"
        ),
        "search_top_impression_share": _float_metric(metrics, "search_top_impression_share"),
        "search_absolute_top_impression_share": _float_metric(
            metrics, "search_absolute_top_impression_share"
        ),
        "interactions": _int_metric(metrics, "interactions"),
        "interaction_rate": _float_metric(metrics, "interaction_rate"),
        "cost_per_conversion_micros": _int_metric(metrics, "cost_per_conversion"),
    }

    return dim_dict, fact_dict


def parse_dim_row(row: Any) -> dict:
    """Parse a dim-only (DIM_QUERY) row into a campaigns dim dict.

    DIM_QUERY has no segments/metrics, so reuse parse_row and drop the fact.
    """
    dim, _ = parse_row(row)
    return dim


def format_query(**kwargs: Any) -> str:
    """Fill QUERY template with provided parameters."""
    return QUERY.format(**kwargs)


def format_dim_query() -> str:
    """Return the dim-only refresh query. No parameters."""
    return DIM_QUERY


# ---------------------------------------------------------------------------
# Helpers (private to this module)
# ---------------------------------------------------------------------------


def _enum_name(value: Any) -> str | None:
    """Return the string name of a proto enum value, or None."""
    if value is None:
        return None
    if hasattr(value, "name"):
        return value.name
    return str(value) if value != 0 else None


def _date_only(value: Any) -> str | None:
    """Return a YYYY-MM-DD date string, or None.

    campaign.start_date / end_date are DATE strings in YYYY-MM-DD form. This
    helper is defensive: it tolerates an unexpected trailing time component
    (space or 'T' separator) by keeping the leading 10 chars.
    """
    if value is None:
        return None
    s = str(value)
    if not s:
        return None
    # Keep just the YYYY-MM-DD prefix regardless of space or 'T' separator
    return s[:10]


def _getattr_nested(obj: Any, attr1: str, attr2: str) -> Any:
    inner = getattr(obj, attr1, None)
    if inner is None:
        return None
    return getattr(inner, attr2, None)


def _bool_to_int(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if value else 0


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
    # Impression share can be sentinel 0.0 for "< 10%" — keep as-is
    return float(val)


def _micros_from_value(metrics: Any, field: str) -> int | None:
    """conversions_value is in the account currency; store as micros (x1M)."""
    if metrics is None:
        return None
    val = getattr(metrics, field, None)
    if val is None:
        return None
    return int(float(val) * 1_000_000)
