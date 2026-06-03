"""GAQL module: keyword criterion structure + daily performance + Quality Score.

Populates:
  - keywords (dimension)
  - keyword_daily (fact)

Quality Score components in keyword_daily are INTEGERS (1–10 scale) per schema.
The API returns `quality_score` as an integer directly; `post_click_quality_score`,
`creative_quality_score`, and `search_predicted_ctr` are enums
(BELOW_AVERAGE=1, AVERAGE=2, ABOVE_AVERAGE=3) — stored as their numeric values.

parse_row returns a (dim_dict, fact_dict) tuple.
"""
from __future__ import annotations

import json
from typing import Any

RESOURCE = "keyword_view"
DIMENSION_TABLE: str | None = "keywords"
FACT_TABLE: str | None = "keyword_daily"

QUERY: str = """
SELECT
  ad_group_criterion.criterion_id,
  ad_group_criterion.keyword.text,
  ad_group_criterion.keyword.match_type,
  ad_group_criterion.status,
  ad_group_criterion.system_serving_status,
  ad_group_criterion.approval_status,
  ad_group_criterion.disapproval_reasons,
  ad_group_criterion.cpc_bid_micros,
  ad_group_criterion.final_urls,
  ad_group.id,
  campaign.id,
  customer.id,
  segments.date,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions,
  metrics.conversions_value,
  metrics.ctr,
  metrics.average_cpc,
  metrics.historical_quality_score,
  metrics.historical_creative_quality_score,
  metrics.historical_landing_page_quality_score,
  metrics.historical_search_predicted_ctr,
  metrics.search_impression_share,
  metrics.search_rank_lost_impression_share
FROM keyword_view
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
  AND ad_group_criterion.status != 'REMOVED'
""".strip()


# Dim-only refresh query: no date segments, no metrics. Pulls every non-REMOVED
# keyword criterion so dim rows exist even for keywords with zero activity on
# the pull date. Uses ad_group_criterion (not keyword_view) because pure-dim
# queries should not join to the metrics-compatible view.
DIM_QUERY: str = """
SELECT
  ad_group_criterion.criterion_id,
  ad_group_criterion.type,
  ad_group_criterion.keyword.text,
  ad_group_criterion.keyword.match_type,
  ad_group_criterion.status,
  ad_group_criterion.system_serving_status,
  ad_group_criterion.approval_status,
  ad_group_criterion.disapproval_reasons,
  ad_group_criterion.cpc_bid_micros,
  ad_group_criterion.final_urls,
  ad_group.id,
  campaign.id,
  customer.id
FROM ad_group_criterion
WHERE ad_group_criterion.type = 'KEYWORD'
  AND ad_group_criterion.status != 'REMOVED'
""".strip()


def parse_row(row: Any) -> tuple[dict, dict]:
    """Parse a GoogleAdsRow for keywords + keyword_daily upsert."""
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

    keyword = getattr(criterion, "keyword", None)
    text = getattr(keyword, "text", None) if keyword else None
    match_type = _enum_name(getattr(keyword, "match_type", None)) if keyword else None

    disapproval_reasons_raw = getattr(criterion, "disapproval_reasons", [])
    disapproval_reasons = (
        json.dumps(list(disapproval_reasons_raw)) if disapproval_reasons_raw else None
    )

    final_urls_raw = getattr(criterion, "final_urls", [])
    final_urls = json.dumps(list(final_urls_raw)) if final_urls_raw else None

    now_iso = "1970-01-01T00:00:00Z"

    dim_dict: dict[str, Any] = {
        "ad_group_id": ad_group_id,
        "criterion_id": criterion_id,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "text": text,
        "match_type": match_type,
        "status": _enum_name(getattr(criterion, "status", None)),
        "system_serving_status": _enum_name(
            getattr(criterion, "system_serving_status", None)
        ),
        "approval_status": _enum_name(getattr(criterion, "approval_status", None)),
        "disapproval_reasons": disapproval_reasons,
        "cpc_bid_micros": _int_val(getattr(criterion, "cpc_bid_micros", None)),
        "final_urls": final_urls,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }

    date = getattr(segments, "date", None) if segments else None

    fact_dict: dict[str, Any] = {
        "date": date,
        "ad_group_id": ad_group_id,
        "criterion_id": criterion_id,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "impressions": _int_metric(metrics, "impressions"),
        "clicks": _int_metric(metrics, "clicks"),
        "cost_micros": _int_metric(metrics, "cost_micros"),
        "conversions": _float_metric(metrics, "conversions"),
        "conversions_value_micros": _micros_from_value(metrics, "conversions_value"),
        "ctr": _float_metric(metrics, "ctr"),
        "average_cpc_micros": _int_metric(metrics, "average_cpc"),
        # Quality Score: integer 1-10 from the API
        "historical_quality_score": _int_metric(metrics, "historical_quality_score"),
        # These are enum-based QS components; store as integer enum value
        "historical_creative_quality_score": _qs_component_int(
            metrics, "historical_creative_quality_score"
        ),
        "historical_landing_page_quality_score": _qs_component_int(
            metrics, "historical_landing_page_quality_score"
        ),
        "historical_search_predicted_ctr": _qs_component_int(
            metrics, "historical_search_predicted_ctr"
        ),
        "search_impression_share": _float_metric(metrics, "search_impression_share"),
        "search_rank_lost_impression_share": _float_metric(
            metrics, "search_rank_lost_impression_share"
        ),
    }

    return dim_dict, fact_dict


def parse_dim_row(row: Any) -> dict:
    """Parse a dim-only (DIM_QUERY) row into a keywords dim dict."""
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


def _qs_component_int(metrics: Any, field: str) -> int | None:
    """QS component fields are QualityScoreBucket enums; store integer value."""
    if metrics is None:
        return None
    val = getattr(metrics, field, None)
    if val is None:
        return None
    # Proto enum: has .value attribute (int), or may be already an int in tests
    if hasattr(val, "value"):
        return int(val.value)
    return int(val)


def _micros_from_value(metrics: Any, field: str) -> int | None:
    if metrics is None:
        return None
    val = getattr(metrics, field, None)
    if val is None:
        return None
    return int(float(val) * 1_000_000)
