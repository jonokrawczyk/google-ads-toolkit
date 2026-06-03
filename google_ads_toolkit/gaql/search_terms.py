"""GAQL module: search term view daily performance.

Populates:
  - search_term_daily (fact only — no standalone dimension table)

The resource_name encodes campaign/ad_group/keyword IDs in the form:
  customers/{cid}/searchTermViews/{campaign_id}~{ad_group_id}~{criterion_id}

parse_row returns a single fact dict.
"""
from __future__ import annotations

import re
from typing import Any

RESOURCE = "search_term_view"
DIMENSION_TABLE: str | None = None
FACT_TABLE: str | None = "search_term_daily"

QUERY: str = """
SELECT
  search_term_view.search_term,
  search_term_view.status,
  search_term_view.resource_name,
  ad_group.id,
  campaign.id,
  customer.id,
  segments.date,
  segments.keyword.ad_group_criterion,
  segments.keyword.info.text,
  segments.keyword.info.match_type,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions,
  metrics.ctr
FROM search_term_view
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
""".strip()

# Resource name pattern: customers/{cid}/searchTermViews/{campaign_id}~{ad_group_id}~{criterion_id}
_RESOURCE_PATTERN = re.compile(
    r"customers/\d+/searchTermViews/(\d+)~(\d+)~(\d+)"
)


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a GoogleAdsRow for search_term_daily upsert."""
    stv = getattr(row, "search_term_view", None)
    ad_group = getattr(row, "ad_group", None)
    campaign = getattr(row, "campaign", None)
    metrics = getattr(row, "metrics", None)
    segments = getattr(row, "segments", None)
    customer = getattr(row, "customer", None)

    ad_group_id = str(getattr(ad_group, "id", "") or "")
    campaign_id = str(getattr(campaign, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")
    date = getattr(segments, "date", None) if segments else None

    search_term = getattr(stv, "search_term", None) if stv else None
    status = _enum_name(getattr(stv, "status", None)) if stv else None

    # Extract matched keyword info from segments
    matched_keyword_id: str | None = None
    matched_keyword_text: str | None = None
    matched_keyword_match_type: str | None = None

    if segments:
        kw_segment = getattr(segments, "keyword", None)
        if kw_segment:
            # criterion resource name → criterion_id
            criterion_resource = getattr(kw_segment, "ad_group_criterion", "") or ""
            crit_match = re.search(r"adGroupCriteria/(\d+)", criterion_resource)
            if crit_match:
                matched_keyword_id = crit_match.group(1)
            kw_info = getattr(kw_segment, "info", None)
            if kw_info:
                matched_keyword_text = getattr(kw_info, "text", None)
                matched_keyword_match_type = _enum_name(
                    getattr(kw_info, "match_type", None)
                )

    return {
        "date": date,
        "ad_group_id": ad_group_id,
        "search_term": search_term,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "matched_keyword_id": matched_keyword_id,
        "matched_keyword_text": matched_keyword_text,
        "matched_keyword_match_type": matched_keyword_match_type,
        "status": status,
        "impressions": _int_metric(metrics, "impressions"),
        "clicks": _int_metric(metrics, "clicks"),
        "cost_micros": _int_metric(metrics, "cost_micros"),
        "conversions": _float_metric(metrics, "conversions"),
        "ctr": _float_metric(metrics, "ctr"),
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
