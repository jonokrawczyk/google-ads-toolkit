"""GAQL module: shared negative keyword lists.

Populates:
  - shared_sets          (dim) — via SHARED_SETS_QUERY
  - shared_criteria      (dim) — via SHARED_CRITERIA_QUERY
  - campaign_shared_sets (dim) — via CAMPAIGN_SHARED_SETS_QUERY

Each query has its own parse_row function:
  - parse_shared_set_row
  - parse_shared_criterion_row
  - parse_campaign_shared_set_row

All three tables are dimension-only (no fact/daily tables). The puller
must issue all three queries per pull run.
"""
from __future__ import annotations

import re
from typing import Any

# Module-level identifiers — primary resource for pull-orchestrator compatibility
RESOURCE = "shared_set"
DIMENSION_TABLE: str | None = "shared_sets"
FACT_TABLE: str | None = None

# ---------------------------------------------------------------------------
# Query 1 — shared_set resource → shared_sets table
# ---------------------------------------------------------------------------
SHARED_SETS_RESOURCE = "shared_set"
SHARED_SETS_TABLE = "shared_sets"
SHARED_SETS_QUERY: str = """
SELECT
  shared_set.id,
  shared_set.name,
  shared_set.type,
  shared_set.status,
  shared_set.member_count,
  shared_set.reference_count,
  customer.id
FROM shared_set
WHERE shared_set.status != 'REMOVED'
""".strip()

# ---------------------------------------------------------------------------
# Query 2 — shared_criterion resource → shared_criteria table
# ---------------------------------------------------------------------------
SHARED_CRITERIA_RESOURCE = "shared_criterion"
SHARED_CRITERIA_TABLE = "shared_criteria"
SHARED_CRITERIA_QUERY: str = """
SELECT
  shared_criterion.shared_set,
  shared_criterion.criterion_id,
  shared_criterion.type,
  shared_criterion.keyword.text,
  shared_criterion.keyword.match_type,
  shared_criterion.placement.url
FROM shared_criterion
""".strip()

# ---------------------------------------------------------------------------
# Query 3 — campaign_shared_set resource → campaign_shared_sets table
# ---------------------------------------------------------------------------
CAMPAIGN_SHARED_SETS_RESOURCE = "campaign_shared_set"
CAMPAIGN_SHARED_SETS_TABLE = "campaign_shared_sets"
CAMPAIGN_SHARED_SETS_QUERY: str = """
SELECT
  campaign_shared_set.campaign,
  campaign_shared_set.shared_set,
  campaign_shared_set.status,
  campaign.id,
  shared_set.id,
  customer.id
FROM campaign_shared_set
WHERE campaign_shared_set.status != 'REMOVED'
""".strip()

# Regex to extract shared_set_id from resource names like
# customers/{cid}/sharedSets/{shared_set_id}
_SHARED_SET_ID_PATTERN = re.compile(r"sharedSets/(\d+)", re.IGNORECASE)

_NOW_ISO = "1970-01-01T00:00:00Z"


# ---------------------------------------------------------------------------
# Parse functions
# ---------------------------------------------------------------------------


def parse_shared_set_row(row: Any) -> dict[str, Any]:
    """Parse a shared_set resource row for shared_sets dimension upsert."""
    ss = getattr(row, "shared_set", None)
    customer = getattr(row, "customer", None)

    shared_set_id = str(getattr(ss, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")

    return {
        "shared_set_id": shared_set_id,
        "customer_id": customer_id,
        "name": getattr(ss, "name", None) if ss else None,
        "type": _enum_name(getattr(ss, "type", None)) if ss else None,
        "status": _enum_name(getattr(ss, "status", None)) if ss else None,
        "member_count": _int_val(getattr(ss, "member_count", None)) if ss else None,
        "reference_count": _int_val(getattr(ss, "reference_count", None)) if ss else None,
        "first_seen_at": _NOW_ISO,
        "last_seen_at": _NOW_ISO,
    }


def parse_shared_criterion_row(row: Any) -> dict[str, Any]:
    """Parse a shared_criterion resource row for shared_criteria dimension upsert.

    shared_criterion.shared_set returns a resource name like
    ``customers/{cid}/sharedSets/{shared_set_id}`` — the shared_set_id is
    extracted via regex.
    """
    sc = getattr(row, "shared_criterion", None)

    # Resource name → shared_set_id
    shared_set_resource = getattr(sc, "shared_set", "") or "" if sc else ""
    m = _SHARED_SET_ID_PATTERN.search(str(shared_set_resource))
    shared_set_id = m.group(1) if m else None

    criterion_id = str(getattr(sc, "criterion_id", "") or "") if sc else ""
    criterion_type = _enum_name(getattr(sc, "type", None)) if sc else None

    # Sub-message access depends on criterion type
    keyword = getattr(sc, "keyword", None) if sc else None
    placement = getattr(sc, "placement", None) if sc else None

    if criterion_type == "KEYWORD":
        text = getattr(keyword, "text", None) if keyword else None
        match_type = _enum_name(getattr(keyword, "match_type", None)) if keyword else None
    elif criterion_type == "PLACEMENT":
        text = getattr(placement, "url", None) if placement else None
        match_type = None
    else:
        # Fallback: attempt keyword then placement
        text = (
            (getattr(keyword, "text", None) if keyword else None)
            or (getattr(placement, "url", None) if placement else None)
        )
        match_type = _enum_name(getattr(keyword, "match_type", None)) if keyword else None

    return {
        "shared_set_id": shared_set_id,
        "criterion_id": criterion_id,
        "type": criterion_type,
        "text": text,
        "match_type": match_type,
        "first_seen_at": _NOW_ISO,
        "last_seen_at": _NOW_ISO,
    }


def parse_campaign_shared_set_row(row: Any) -> dict[str, Any]:
    """Parse a campaign_shared_set resource row for campaign_shared_sets upsert."""
    css = getattr(row, "campaign_shared_set", None)
    campaign = getattr(row, "campaign", None)
    shared_set = getattr(row, "shared_set", None)

    campaign_id = str(getattr(campaign, "id", "") or "")
    shared_set_id = str(getattr(shared_set, "id", "") or "")
    status = _enum_name(getattr(css, "status", None)) if css else None

    return {
        "campaign_id": campaign_id,
        "shared_set_id": shared_set_id,
        "status": status,
        "first_seen_at": _NOW_ISO,
        "last_seen_at": _NOW_ISO,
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


def _int_val(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)
