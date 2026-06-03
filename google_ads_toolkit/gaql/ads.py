"""GAQL module: ad structure + daily performance.

Populates:
  - ads (dimension)
  - ad_daily (fact)

Policy topics are fetched via the parent ad_group_ad.policy_summary and
walked in Python per CLAUDE.md rule 7 ("policy_summary queries select the
parent, never sub-fields").

RSA-specific fields (headlines, descriptions) are repeated messages and
must be fetched at the parent level then walked in Python (CLAUDE.md rule 8).

parse_row returns a (dim_dict, fact_dict) tuple.
"""
from __future__ import annotations

import json
from typing import Any

RESOURCE = "ad_group_ad"
DIMENSION_TABLE: str | None = "ads"
FACT_TABLE: str | None = "ad_daily"

QUERY: str = """
SELECT
  ad_group_ad.ad.id,
  ad_group_ad.ad.type,
  ad_group_ad.ad.final_urls,
  ad_group_ad.ad.tracking_url_template,
  ad_group_ad.ad.responsive_search_ad.path1,
  ad_group_ad.ad.responsive_search_ad.path2,
  ad_group_ad.status,
  ad_group_ad.ad_strength,
  ad_group_ad.policy_summary.approval_status,
  ad_group_ad.policy_summary.review_status,
  ad_group_ad.policy_summary.policy_topic_entries,
  ad_group.id,
  campaign.id,
  customer.id,
  segments.date,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions,
  metrics.ctr,
  metrics.average_cpc
FROM ad_group_ad
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
""".strip()


# Dim-only refresh query: no date segments, no metrics. Pulls every non-REMOVED
# ad so dim rows exist even for ads with zero activity on the pull date.
DIM_QUERY: str = """
SELECT
  ad_group_ad.ad.id,
  ad_group_ad.ad.type,
  ad_group_ad.ad.final_urls,
  ad_group_ad.ad.tracking_url_template,
  ad_group_ad.ad.responsive_search_ad.path1,
  ad_group_ad.ad.responsive_search_ad.path2,
  ad_group_ad.status,
  ad_group_ad.ad_strength,
  ad_group_ad.policy_summary.approval_status,
  ad_group_ad.policy_summary.review_status,
  ad_group_ad.policy_summary.policy_topic_entries,
  ad_group.id,
  campaign.id,
  customer.id
FROM ad_group_ad
WHERE ad_group_ad.status != 'REMOVED'
""".strip()


def parse_row(row: Any) -> tuple[dict, dict]:
    """Parse a GoogleAdsRow for ads + ad_daily upsert."""
    ad_group_ad = getattr(row, "ad_group_ad", None)
    ad_group = getattr(row, "ad_group", None)
    campaign = getattr(row, "campaign", None)
    metrics = getattr(row, "metrics", None)
    segments = getattr(row, "segments", None)
    customer = getattr(row, "customer", None)

    ad_obj = getattr(ad_group_ad, "ad", None) if ad_group_ad else None
    ad_id = str(getattr(ad_obj, "id", "") or "")
    ad_group_id = str(getattr(ad_group, "id", "") or "")
    campaign_id = str(getattr(campaign, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")

    # Final URLs — repeated field
    final_urls_raw = getattr(ad_obj, "final_urls", []) if ad_obj else []
    final_urls = json.dumps(list(final_urls_raw)) if final_urls_raw else None

    # Policy topics — walk in Python, serialize to JSON
    policy_summary = getattr(ad_group_ad, "policy_summary", None) if ad_group_ad else None
    policy_topics = _serialize_policy_topics(policy_summary)

    # RSA fields
    rsa = getattr(ad_obj, "responsive_search_ad", None) if ad_obj else None
    rsa_path1 = getattr(rsa, "path1", None) if rsa else None
    rsa_path2 = getattr(rsa, "path2", None) if rsa else None
    # Headlines and descriptions are repeated messages — walk in Python
    rsa_headlines = _serialize_rsa_assets(rsa, "headlines") if rsa else None
    rsa_descriptions = _serialize_rsa_assets(rsa, "descriptions") if rsa else None

    now_iso = "1970-01-01T00:00:00Z"

    dim_dict: dict[str, Any] = {
        "ad_group_id": ad_group_id,
        "ad_id": ad_id,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "type": _enum_name(getattr(ad_obj, "type", None)) if ad_obj else None,
        "status": _enum_name(getattr(ad_group_ad, "status", None)) if ad_group_ad else None,
        "ad_strength": _enum_name(
            getattr(ad_group_ad, "ad_strength", None)
        ) if ad_group_ad else None,
        "approval_status": _enum_name(
            getattr(policy_summary, "approval_status", None)
        ) if policy_summary else None,
        "review_status": _enum_name(
            getattr(policy_summary, "review_status", None)
        ) if policy_summary else None,
        "policy_topics": policy_topics,
        "final_urls": final_urls,
        "tracking_url_template": (
            getattr(ad_obj, "tracking_url_template", None) if ad_obj else None
        ),
        "rsa_headlines": rsa_headlines,
        "rsa_descriptions": rsa_descriptions,
        "rsa_path1": rsa_path1,
        "rsa_path2": rsa_path2,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }

    date = getattr(segments, "date", None) if segments else None

    fact_dict: dict[str, Any] = {
        "date": date,
        "ad_group_id": ad_group_id,
        "ad_id": ad_id,
        "campaign_id": campaign_id,
        "customer_id": customer_id,
        "impressions": _int_metric(metrics, "impressions"),
        "clicks": _int_metric(metrics, "clicks"),
        "cost_micros": _int_metric(metrics, "cost_micros"),
        "conversions": _float_metric(metrics, "conversions"),
        "ctr": _float_metric(metrics, "ctr"),
        "average_cpc_micros": _int_metric(metrics, "average_cpc"),
    }

    return dim_dict, fact_dict


def parse_dim_row(row: Any) -> dict:
    """Parse a dim-only (DIM_QUERY) row into an ads dim dict."""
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


def _serialize_policy_topics(policy_summary: Any) -> str | None:
    """Walk policy_topic_entries repeated field and serialize to JSON."""
    if policy_summary is None:
        return None
    entries = getattr(policy_summary, "policy_topic_entries", [])
    if not entries:
        return None
    result = []
    for entry in entries:
        result.append(
            {
                "topic": getattr(entry, "topic", None),
                "type": _enum_name(getattr(entry, "type_", None)),
            }
        )
    return json.dumps(result)


def _serialize_rsa_assets(rsa: Any, field: str) -> str | None:
    """Walk RSA headline/description repeated field and serialize to JSON."""
    assets = getattr(rsa, field, [])
    if not assets:
        return None
    result = []
    for asset in assets:
        result.append(
            {
                "text": getattr(asset, "text", None),
                "pinned_field": _enum_name(getattr(asset, "pinned_field", None)),
                "asset_id": str(getattr(asset, "asset", "") or ""),
            }
        )
    return json.dumps(result)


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
