"""GAQL module: extension/asset structure + daily performance.

Populates:
  - extensions (dimension)
  - extension_daily (fact)

DEPRECATION NOTE (v21+): feed_item_view and feed_item are removed from
the Google Ads API v21. The modern replacement is asset-based extensions
(campaign_asset, ad_group_asset). This module uses campaign_asset as the
FROM clause. Accounts that used feed-based extensions were auto-migrated
by Google.

parse_row returns a (dim_dict, fact_dict) tuple.
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

RESOURCE = "campaign_asset"
DIMENSION_TABLE: str | None = "extensions"
FACT_TABLE: str | None = "extension_daily"

QUERY: str = """
SELECT
  asset.id,
  asset.type,
  asset.name,
  asset.final_urls,
  campaign_asset.status,
  campaign_asset.field_type,
  campaign.id,
  customer.id,
  segments.date,
  metrics.impressions,
  metrics.clicks,
  metrics.cost_micros,
  metrics.ctr
FROM campaign_asset
WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
  AND campaign_asset.status != 'REMOVED'
""".strip()


# Dim-only refresh query: no date segments, no metrics. Pulls every non-REMOVED
# campaign_asset (extension) so dim rows exist even for extensions with zero
# activity on the pull date.
DIM_QUERY: str = """
SELECT
  asset.id,
  asset.type,
  asset.name,
  asset.final_urls,
  campaign_asset.status,
  campaign_asset.field_type,
  campaign.id,
  customer.id
FROM campaign_asset
WHERE campaign_asset.status != 'REMOVED'
""".strip()

def parse_row(row: Any) -> tuple[dict, dict]:
    """Parse a GoogleAdsRow for extensions + extension_daily upsert."""
    asset = getattr(row, "asset", None)
    campaign_asset = getattr(row, "campaign_asset", None)
    campaign = getattr(row, "campaign", None)
    metrics = getattr(row, "metrics", None)
    segments = getattr(row, "segments", None)
    customer = getattr(row, "customer", None)

    asset_id = str(getattr(asset, "id", "") or "")
    campaign_id = str(getattr(campaign, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")

    # campaign_asset → attached to campaign
    attached_entity_type = "CAMPAIGN"
    attached_entity_id = campaign_id

    # Extension type from field_type (SITELINK, CALLOUT, STRUCTURED_SNIPPET, etc.)
    field_type = _enum_name(getattr(campaign_asset, "field_type", None))
    asset_type = _enum_name(getattr(asset, "type", None))
    extension_type = field_type or asset_type

    # Build text_payload from asset name + final_urls
    asset_name = getattr(asset, "name", None) if asset else None
    final_urls_raw = getattr(asset, "final_urls", []) if asset else []
    final_urls = list(final_urls_raw) if final_urls_raw else []
    text_payload = json.dumps({"name": asset_name, "final_urls": final_urls}) if (asset_name or final_urls) else None

    status = _enum_name(getattr(campaign_asset, "status", None))

    now_iso = "1970-01-01T00:00:00Z"

    dim_dict: dict[str, Any] = {
        "feed_item_id": asset_id,  # schema uses feed_item_id; asset_id fills this role
        "customer_id": customer_id,
        "extension_type": extension_type,
        "status": status,
        "approval_status": None,  # not available on campaign_asset
        "text_payload": text_payload,
        "attached_entity_type": attached_entity_type,
        "attached_entity_id": attached_entity_id,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }

    date = getattr(segments, "date", None) if segments else None

    fact_dict: dict[str, Any] = {
        "date": date,
        "feed_item_id": asset_id,
        "attached_entity_id": attached_entity_id,
        "customer_id": customer_id,
        "extension_type": extension_type,
        "impressions": _int_metric(metrics, "impressions"),
        "clicks": _int_metric(metrics, "clicks"),
        "cost_micros": _int_metric(metrics, "cost_micros"),
        "ctr": _float_metric(metrics, "ctr"),
    }

    return dim_dict, fact_dict


def parse_dim_row(row: Any) -> dict:
    """Parse a dim-only (DIM_QUERY) row into an extensions dim dict."""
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
