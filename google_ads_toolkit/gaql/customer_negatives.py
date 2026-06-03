"""GAQL module: account-level customer negative criteria.

Populates:
  - customer_negative_criteria (dimension only — no metrics for negatives)

Source resource: customer_negative_criterion
Each row is a negative criterion bound directly to the account (no shared list).

Supported types (confirmed against v21 proto and live API validate):
  PLACEMENT, MOBILE_APP_CATEGORY, MOBILE_APPLICATION,
  YOUTUBE_CHANNEL, YOUTUBE_VIDEO, CONTENT_LABEL, IP_BLOCK,
  NEGATIVE_KEYWORD_LIST, PLACEMENT_LIST.

Note: KEYWORD is NOT a valid sub-field on customer_negative_criterion.
Account-level keyword exclusions use shared Negative Keyword Lists, not this
resource. The schema text/match_type columns remain nullable for extensibility.

parse_row returns a single dict matching the customer_negative_criteria schema.
first_seen_at / last_seen_at are managed by the upsert helper, not returned here.
"""
from __future__ import annotations

from typing import Any

RESOURCE = "customer_negative_criterion"
DIMENSION_TABLE: str | None = "customer_negative_criteria"
FACT_TABLE: str | None = None

QUERY: str = """
SELECT
  customer_negative_criterion.id,
  customer_negative_criterion.type,
  customer_negative_criterion.placement.url,
  customer_negative_criterion.mobile_application.app_id,
  customer_negative_criterion.mobile_app_category.mobile_app_category_constant,
  customer_negative_criterion.youtube_channel.channel_id,
  customer_negative_criterion.youtube_video.video_id,
  customer.id
FROM customer_negative_criterion
""".strip()


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a GoogleAdsRow for customer_negative_criteria upsert."""
    cnc = getattr(row, "customer_negative_criterion", None)
    customer = getattr(row, "customer", None)

    criterion_id = str(getattr(cnc, "id", "") or "") if cnc else ""
    customer_id = str(getattr(customer, "id", "") or "") if customer else ""

    type_val = getattr(cnc, "type", None) if cnc else None
    type_name = _enum_name(type_val)

    text: str | None = None
    match_type: str | None = None  # always None — no keyword sub-field on this resource

    if cnc and type_name:
        if type_name == "PLACEMENT":
            placement = getattr(cnc, "placement", None)
            if placement:
                text = getattr(placement, "url", None)
        elif type_name == "MOBILE_APPLICATION":
            mobile_app = getattr(cnc, "mobile_application", None)
            if mobile_app:
                text = getattr(mobile_app, "app_id", None)
        elif type_name == "MOBILE_APP_CATEGORY":
            mac = getattr(cnc, "mobile_app_category", None)
            if mac:
                text = getattr(mac, "mobile_app_category_constant", None)
        elif type_name == "YOUTUBE_CHANNEL":
            yt_channel = getattr(cnc, "youtube_channel", None)
            if yt_channel:
                text = getattr(yt_channel, "channel_id", None)
        elif type_name == "YOUTUBE_VIDEO":
            yt_video = getattr(cnc, "youtube_video", None)
            if yt_video:
                text = getattr(yt_video, "video_id", None)

    return {
        "criterion_id": criterion_id,
        "customer_id": customer_id,
        "type": type_name,
        "text": text,
        "match_type": match_type,
    }


def format_query(**kwargs: Any) -> str:
    """Pure passthrough — no template params (no date filter)."""
    return QUERY


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _enum_name(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "name"):
        return value.name
    return str(value) if value != 0 else None
