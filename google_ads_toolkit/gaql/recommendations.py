"""GAQL module: Google Ads recommendations → findings table.

This module is a findings producer, not a fact/dim puller. It writes
directly to the `findings` table (not campaign_daily or a dimension table)
via the diagnoser interface.

DESIGN: parse_row returns a dict shaped for the `findings` table insert
helper (db.upsert.insert_finding or equivalent). The puller that calls this
module must handle the findings insert rather than the standard dim/fact upsert.

RECOMMENDATION TYPES COVERED (B2B SaaS relevant):
  - KEYWORD (add/remove keywords)
  - BID (target CPA, target ROAS, maximize conversions)
  - AD (add responsive search ad, upgrade ad)
  - SITELINK (add sitelink)
  - CALL (add call)
  - CALLOUT (add callout)
  - KEYWORD_MATCH_TYPE (broaden/restrict match type)

parse_row returns a single dict shaped for `findings` insert.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

RESOURCE = "recommendation"
DIMENSION_TABLE: str | None = None
FACT_TABLE: str | None = None

# v21-compatible fields only. Sub-fields of recommendation-type-specific
# messages (keyword_recommendation.keyword.text, impact.base_metrics.*,
# target_cpa_opt_in_recommendation.*, etc.) were restructured in v21 and
# are no longer valid GAQL select fields. We fetch the core fields and
# extract what we can from the response objects in parse_row.
QUERY: str = """
SELECT
  recommendation.type,
  recommendation.resource_name,
  recommendation.campaign,
  recommendation.ad_group,
  customer.id
FROM recommendation
""".strip()

_SEVERITY_MAP: dict[str, str] = {
    "KEYWORD": "medium",
    "BID": "high",
    "TARGET_CPA_OPT_IN": "high",
    "TARGET_ROAS_OPT_IN": "high",
    "MAXIMIZE_CONVERSIONS_OPT_IN": "high",
    "AD": "medium",
    "RESPONSIVE_SEARCH_AD": "medium",
    "SITELINK_EXTENSION": "low",
    "CALL_EXTENSION": "low",
    "CALLOUT_EXTENSION": "low",
    "KEYWORD_MATCH_TYPE": "medium",
    "MOVE_UNUSED_BUDGET": "medium",
    "RAISE_TARGET_CPA_BID_TOO_LOW": "high",
    "LOWER_TARGET_ROAS": "medium",
}


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a GoogleAdsRow for findings insert.

    In v21, recommendation sub-fields (impact.*, keyword_recommendation.*,
    target_cpa_opt_in_recommendation.*, etc.) cannot be selected in GAQL.
    The protobuf response *may* still populate them, so we attempt to read
    them via getattr but default to None when they are absent.
    """
    rec = getattr(row, "recommendation", None)
    customer = getattr(row, "customer", None)

    customer_id = str(getattr(customer, "id", "") or "")
    rec_type = _enum_name(getattr(rec, "type", None)) if rec else None
    resource_name = getattr(rec, "resource_name", None) if rec else None

    # Campaign / ad group IDs from resource names
    campaign_resource = getattr(rec, "campaign", "") or ""
    ad_group_resource = getattr(rec, "ad_group", "") or ""
    campaign_id = _extract_last_id(campaign_resource)
    ad_group_id = _extract_last_id(ad_group_resource)

    # Impact summary — may not be populated in v21 responses
    impact = getattr(rec, "impact", None) if rec else None
    base_impressions = _getattr_nested_val(impact, "base_metrics", "impressions")
    potential_impressions = _getattr_nested_val(impact, "potential_metrics", "impressions")

    # Build details dict with recommendation-specific fields
    details: dict[str, Any] = {
        "recommendation_type": rec_type,
        "resource_name": resource_name,
        "base_impressions": base_impressions,
        "potential_impressions": potential_impressions,
    }

    # Keyword recommendation — best-effort extraction from protobuf
    kw_rec = getattr(rec, "keyword_recommendation", None) if rec else None
    if kw_rec:
        kw = getattr(kw_rec, "keyword", None)
        if kw:
            details["keyword_text"] = getattr(kw, "text", None)
            details["keyword_match_type"] = _enum_name(getattr(kw, "match_type", None))

    # Target CPA recommendation — best-effort
    tcpa_rec = getattr(rec, "target_cpa_opt_in_recommendation", None) if rec else None
    if tcpa_rec:
        details["target_cpa_micros"] = _int_val(
            getattr(tcpa_rec, "target_cpa_micros", None)
        )

    # Target ROAS recommendation — best-effort
    troas_rec = getattr(rec, "target_roas_opt_in_recommendation", None) if rec else None
    if troas_rec:
        details["target_roas"] = _float_val(getattr(troas_rec, "target_roas", None))

    # Summary text
    entity_type = "ad_group" if ad_group_id else ("campaign" if campaign_id else "account")
    entity_id = ad_group_id or campaign_id or customer_id
    summary = _build_summary(rec_type, details)

    severity = _SEVERITY_MAP.get(rec_type or "", "info")
    detected_at = datetime.now(UTC).isoformat()

    # recommended_action: instruct the writer system on what to do
    recommended_action: dict[str, Any] | None = None
    if rec_type in ("KEYWORD", "KEYWORD_MATCH_TYPE"):
        recommended_action = {
            "writer": "keywords",
            "args": {
                "keyword_text": details.get("keyword_text"),
                "match_type": details.get("keyword_match_type"),
            },
        }
    elif rec_type in ("TARGET_CPA_OPT_IN",):
        recommended_action = {
            "writer": "bid_strategy",
            "args": {"target_cpa_micros": details.get("target_cpa_micros")},
        }

    return {
        "detected_at": detected_at,
        "detector": "recommendations",
        "severity": severity,
        "scope": None,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "entity_name": None,
        "customer_id": customer_id,
        "summary": summary,
        "details": json.dumps(details),
        "recommended_action": json.dumps(recommended_action) if recommended_action else None,
        "status": "new",
        "acknowledged_at": None,
        "applied_mutation_plan_id": None,
        "dismissed_reason": None,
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


def _extract_last_id(resource_name: str) -> str | None:
    """Extract trailing numeric ID from a resource name."""
    if not resource_name:
        return None
    parts = resource_name.rstrip("/").split("/")
    last = parts[-1] if parts else ""
    return last if last.isdigit() else None


def _getattr_nested_val(obj: Any, attr1: str, attr2: str) -> Any:
    inner = getattr(obj, attr1, None)
    if inner is None:
        return None
    return getattr(inner, attr2, None)


def _int_val(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def _float_val(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _build_summary(rec_type: str | None, details: dict[str, Any]) -> str:
    if not rec_type:
        return "Google Ads recommendation (unknown type)"
    label = rec_type.replace("_", " ").title()
    kw = details.get("keyword_text")
    if kw:
        return f"{label}: {kw}"
    tcpa = details.get("target_cpa_micros")
    if tcpa is not None:
        return f"{label}: target CPA = ${tcpa / 1_000_000:.2f}"
    troas = details.get("target_roas")
    if troas is not None:
        return f"{label}: target ROAS = {troas:.2f}"
    return f"{label}"
