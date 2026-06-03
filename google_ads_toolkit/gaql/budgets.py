"""GAQL module: campaign budget snapshot (dimension only).

Populates:
  - campaign_budgets (dimension)

No fact table. Budget delivery facts (budget_lost_is, etc.) flow through
campaign_daily via the campaigns.py module.

parse_row returns a single dim dict.
"""
from __future__ import annotations

from typing import Any

RESOURCE = "campaign_budget"
DIMENSION_TABLE: str | None = "campaign_budgets"
FACT_TABLE: str | None = None

QUERY: str = """
SELECT
  campaign_budget.id,
  campaign_budget.name,
  campaign_budget.amount_micros,
  campaign_budget.delivery_method,
  campaign_budget.period,
  campaign_budget.explicitly_shared,
  campaign_budget.has_recommended_budget,
  campaign_budget.recommended_budget_amount_micros,
  campaign_budget.status,
  customer.id
FROM campaign_budget
WHERE campaign_budget.status != 'REMOVED'
""".strip()


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a GoogleAdsRow for campaign_budgets upsert."""
    budget = getattr(row, "campaign_budget", None)
    customer = getattr(row, "customer", None)

    budget_id = str(getattr(budget, "id", "") or "")
    customer_id = str(getattr(customer, "id", "") or "")

    now_iso = "1970-01-01T00:00:00Z"

    return {
        "budget_id": budget_id,
        "customer_id": customer_id,
        "name": getattr(budget, "name", None) if budget else None,
        "amount_micros": _int_val(
            getattr(budget, "amount_micros", None)
        ) if budget else None,
        "delivery_method": _enum_name(
            getattr(budget, "delivery_method", None)
        ) if budget else None,
        "period": _enum_name(getattr(budget, "period", None)) if budget else None,
        "explicitly_shared": _bool_to_int(
            getattr(budget, "explicitly_shared", None)
        ) if budget else None,
        "has_recommended_budget": _bool_to_int(
            getattr(budget, "has_recommended_budget", None)
        ) if budget else None,
        "recommended_budget_amount_micros": _int_val(
            getattr(budget, "recommended_budget_amount_micros", None)
        ) if budget else None,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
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


def _bool_to_int(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if value else 0


def _int_val(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)
