"""GAQL module: historical Quality Score via keyword_view.

STATUS: Thin alias of keywords.py with an extended docstring explaining
the overlap and the reason for this module's existence.

DESIGN DECISION: The `keyword_view` resource exposes the same historical
QS fields as `ad_group_criterion` when segmented by date:
  - metrics.historical_quality_score
  - metrics.historical_creative_quality_score
  - metrics.historical_landing_page_quality_score
  - metrics.historical_search_predicted_ctr

The `keywords.py` module already fetches these fields from
`ad_group_criterion` and writes them into `keyword_daily`. A separate
`keyword_view` query would produce duplicate rows for the same
(date, ad_group_id, criterion_id) composite PK and would be
a no-op upsert at best or a confusing redundancy at worst.

CONCLUSION: This module re-exports the parse_row and format_query from
keywords.py with a different QUERY targeting `keyword_view`. The RESOURCE
and QUERY are distinct so that the puller can optionally run a standalone
QS backfill without the full keyword structure pull. DIMENSION_TABLE is
None because this query does not upsert the keywords dimension — it only
populates keyword_daily QS columns.

If the account has a keyword_view-only access pattern (rare), use this
module; otherwise prefer keywords.py.
"""
from __future__ import annotations

from typing import Any

from google_ads_toolkit.gaql.keywords import (
    _float_metric,
    _int_metric,
    _micros_from_value,
    _qs_component_int,  # noqa: PLC2701 — intentional private import
)

RESOURCE = "keyword_view"
DIMENSION_TABLE: str | None = None  # does not upsert the keywords dim table
FACT_TABLE: str | None = "keyword_daily"

QUERY: str = """
SELECT
  keyword_view.resource_name,
  ad_group_criterion.criterion_id,
  ad_group.id,
  campaign.id,
  customer.id,
  segments.date,
  metrics.historical_quality_score,
  metrics.historical_creative_quality_score,
  metrics.historical_landing_page_quality_score,
  metrics.historical_search_predicted_ctr,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions,
  metrics.conversions_value,
  metrics.ctr,
  metrics.average_cpc,
  metrics.search_impression_share,
  metrics.search_rank_lost_impression_share
FROM keyword_view
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
""".strip()


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a keyword_view row for keyword_daily upsert (QS columns only)."""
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

    return {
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
        "historical_quality_score": _int_metric(metrics, "historical_quality_score"),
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


def format_query(**kwargs: Any) -> str:
    """Fill QUERY template with provided parameters."""
    return QUERY.format(**kwargs)
