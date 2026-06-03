"""GAQL module: customer (account) snapshot.

Populates:
  - accounts (dimension only — no fact table)

parse_row returns a single dim dict.
"""
from __future__ import annotations

from typing import Any

RESOURCE = "customer"
DIMENSION_TABLE: str | None = "accounts"
FACT_TABLE: str | None = None

QUERY: str = """
SELECT
  customer.id,
  customer.descriptive_name,
  customer.currency_code,
  customer.time_zone,
  customer.auto_tagging_enabled,
  customer.test_account,
  customer.manager
FROM customer
""".strip()


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a GoogleAdsRow for accounts upsert."""
    customer = getattr(row, "customer", None)

    customer_id = str(getattr(customer, "id", "") or "")

    now_iso = "1970-01-01T00:00:00Z"

    return {
        "customer_id": customer_id,
        "descriptive_name": getattr(customer, "descriptive_name", None) if customer else None,
        "currency_code": getattr(customer, "currency_code", None) if customer else None,
        "time_zone": getattr(customer, "time_zone", None) if customer else None,
        "auto_tagging_enabled": _bool_to_int(
            getattr(customer, "auto_tagging_enabled", None)
        ) if customer else None,
        "test_account": _bool_to_int(
            getattr(customer, "test_account", None)
        ) if customer else None,
        "manager": _bool_to_int(
            getattr(customer, "manager", None)
        ) if customer else None,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }


def format_query(**kwargs: Any) -> str:
    """Fill QUERY template with provided parameters (no placeholders needed)."""
    return QUERY


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bool_to_int(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if value else 0
