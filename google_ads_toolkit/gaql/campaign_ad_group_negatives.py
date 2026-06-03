"""GAQL module: direct campaign-level and ad-group-level negative criteria.

Populates:
  - campaign_negative_criteria (dim) — via CAMPAIGN_NEGATIVES_QUERY
  - ad_group_negative_criteria (dim) — via AD_GROUP_NEGATIVES_QUERY

These cover direct negatives attached to a campaign or ad group.  They do NOT
cover shared negative keyword lists (shared_sets / shared_criteria /
campaign_shared_sets) or account-level customer negatives
(customer_negative_criterion — see customer_negatives.py).
"""
from __future__ import annotations

from typing import Any

# Primary identifiers (multi-resource module — pull orchestrator handles both)
RESOURCE = "campaign_criterion"
DIMENSION_TABLE: str | None = "campaign_negative_criteria"
FACT_TABLE: str | None = None

CAMPAIGN_NEGATIVES_RESOURCE = "campaign_criterion"
CAMPAIGN_NEGATIVES_TABLE = "campaign_negative_criteria"
CAMPAIGN_NEGATIVES_QUERY: str = """
SELECT
  campaign_criterion.criterion_id,
  campaign_criterion.type,
  campaign_criterion.negative,
  campaign_criterion.status,
  campaign_criterion.keyword.text,
  campaign_criterion.keyword.match_type,
  campaign_criterion.placement.url,
  campaign.id
FROM campaign_criterion
WHERE campaign_criterion.negative = TRUE
  AND campaign_criterion.status != 'REMOVED'
""".strip()

AD_GROUP_NEGATIVES_RESOURCE = "ad_group_criterion"
AD_GROUP_NEGATIVES_TABLE = "ad_group_negative_criteria"
AD_GROUP_NEGATIVES_QUERY: str = """
SELECT
  ad_group_criterion.criterion_id,
  ad_group_criterion.type,
  ad_group_criterion.negative,
  ad_group_criterion.status,
  ad_group_criterion.keyword.text,
  ad_group_criterion.keyword.match_type,
  ad_group.id,
  campaign.id
FROM ad_group_criterion
WHERE ad_group_criterion.negative = TRUE
  AND ad_group_criterion.type = 'KEYWORD'
  AND ad_group_criterion.status != 'REMOVED'
""".strip()


def parse_campaign_negative_row(row: Any) -> dict:
    """Parse a campaign_criterion negative row into a campaign_negative_criteria dict.

    Handles all negative types (KEYWORD, PLACEMENT, MOBILE_APP, etc.).
    For KEYWORD rows, text = keyword.text and match_type = keyword.match_type.
    For PLACEMENT rows, text = placement.url and match_type = None.
    For other types, both text and match_type are None.
    """
    criterion = getattr(row, "campaign_criterion", None)
    campaign = getattr(row, "campaign", None)

    criterion_id = str(getattr(criterion, "criterion_id", "") or "")
    campaign_id = str(getattr(campaign, "id", "") or "")
    criterion_type = _enum_name(getattr(criterion, "type", None))

    keyword = getattr(criterion, "keyword", None)
    placement = getattr(criterion, "placement", None)

    if criterion_type == "KEYWORD" and keyword is not None:
        text = getattr(keyword, "text", None)
        match_type = _enum_name(getattr(keyword, "match_type", None))
    elif criterion_type == "PLACEMENT" and placement is not None:
        text = getattr(placement, "url", None)
        match_type = None
    else:
        text = None
        match_type = None

    return {
        "campaign_id": campaign_id,
        "criterion_id": criterion_id,
        "type": criterion_type,
        "text": text,
        "match_type": match_type,
    }


def parse_ad_group_negative_row(row: Any) -> dict:
    """Parse an ad_group_criterion negative row into an ad_group_negative_criteria dict.

    Only KEYWORD type is returned by the query filter.
    """
    criterion = getattr(row, "ad_group_criterion", None)
    ad_group = getattr(row, "ad_group", None)
    campaign = getattr(row, "campaign", None)

    criterion_id = str(getattr(criterion, "criterion_id", "") or "")
    ad_group_id = str(getattr(ad_group, "id", "") or "")
    campaign_id = str(getattr(campaign, "id", "") or "")
    criterion_type = _enum_name(getattr(criterion, "type", None))

    keyword = getattr(criterion, "keyword", None)
    text = getattr(keyword, "text", None) if keyword is not None else None
    match_type = _enum_name(getattr(keyword, "match_type", None)) if keyword is not None else None

    return {
        "ad_group_id": ad_group_id,
        "campaign_id": campaign_id,
        "criterion_id": criterion_id,
        "type": criterion_type,
        "text": text,
        "match_type": match_type,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _enum_name(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "name"):
        return value.name
    return str(value) if value != 0 else None
