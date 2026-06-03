"""GAQL module: change history (audit trail).

Populates:
  - change_events (event table — no separate dimension or fact table)

Uses the `change_status` resource, which is the v21-compatible resource for
tracking account changes. The older `change_event` resource had fields
(`resource_type`, `change_type`, `changed_fields`, `old_resource`,
`new_resource`, `user_email`, `client_type`) that were removed or renamed
in v21 and no longer parse.

`change_status` is lighter: it provides resource_type, resource_status, and
last_change_date_time but not field-level diffs, snapshots, or user email.
Columns that `change_status` cannot populate are returned as None.

Per CLAUDE.md §3 rule 6: change_status queries require BETWEEN on
change_status.last_change_date_time and LIMIT <= 10000.

parse_row returns a single dict shaped for the change_events table.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

RESOURCE = "change_status"
DIMENSION_TABLE: str | None = None
FACT_TABLE: str | None = None

# change_status fields available in v21:
#   change_status.resource_name
#   change_status.resource_type        (enum: CAMPAIGN, AD_GROUP, etc.)
#   change_status.resource_status      (enum: ENABLED, PAUSED, REMOVED)
#   change_status.last_change_date_time
# Plus customer.id for the customer dimension.
QUERY: str = """
SELECT
  change_status.last_change_date_time,
  change_status.resource_type,
  change_status.resource_name,
  change_status.resource_status,
  customer.id
FROM change_status
WHERE change_status.last_change_date_time BETWEEN '{start_datetime}' AND '{end_datetime}'
LIMIT 10000
""".strip()

_MAX_WINDOW_DAYS = 14


def parse_row(row: Any) -> dict[str, Any]:
    """Parse a GoogleAdsRow for change_events insert.

    Maps change_status fields to the change_events table schema.
    Fields not available from change_status are set to None.
    """
    status = getattr(row, "change_status", None)
    customer = getattr(row, "customer", None)

    customer_id = str(getattr(customer, "id", "") or "")
    last_change = getattr(status, "last_change_date_time", None) if status else None

    resource_type = _enum_name(getattr(status, "resource_type", None)) if status else None
    resource_name = getattr(status, "resource_name", None) if status else None
    resource_status = _enum_name(getattr(status, "resource_status", None)) if status else None

    # Map resource_status to the change_type column as a best-effort stand-in.
    # change_status doesn't provide the operation (CREATE/UPDATE/REMOVE) but
    # resource_status (ENABLED/PAUSED/REMOVED) gives a useful signal.
    change_type = resource_status

    return {
        "change_date_time": str(last_change) if last_change else None,
        "customer_id": customer_id,
        "resource_type": resource_type,
        "resource_name": resource_name,
        "change_type": change_type,
        # Fields not available from change_status:
        "changed_fields": None,
        "old_resource_json": None,
        "new_resource_json": None,
        "user_email": None,
        "client_type": None,
    }


def format_query(**kwargs: Any) -> str:
    """Fill QUERY template. Validates that the window is ≤14 days."""
    start_str = kwargs.get("start_datetime", "")
    end_str = kwargs.get("end_datetime", "")
    if start_str and end_str:
        try:
            # Support 'YYYY-MM-DD HH:MM:SS' or 'YYYY-MM-DDTHH:MM:SS' formats
            fmt_options = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]
            start_dt: datetime | None = None
            end_dt: datetime | None = None
            for fmt in fmt_options:
                try:
                    start_dt = datetime.strptime(start_str[:19], fmt[:len(fmt)])
                    end_dt = datetime.strptime(end_str[:19], fmt[:len(fmt)])
                    break
                except ValueError:
                    continue
            if start_dt and end_dt:
                delta_days = (end_dt - start_dt).days
                if delta_days > _MAX_WINDOW_DAYS:
                    raise ValueError(
                        f"change_status window must be ≤{_MAX_WINDOW_DAYS} days; "
                        f"got {delta_days} days ({start_str!r} to {end_str!r}). "
                        "The Google Ads API enforces this limit server-side."
                    )
        except (TypeError, ValueError) as exc:
            if "window" in str(exc):
                raise
            # Date parsing failed — let the API validate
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
