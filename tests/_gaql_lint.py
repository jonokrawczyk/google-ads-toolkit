"""Lightweight GAQL syntax smoke-checker for tests.

Not a full validator — the real validator calls the API with validate_only=True.
This checks structural rules that can be verified without a network call:

1. Query contains SELECT, FROM (unless it's a stub/empty query).
2. Every field in the WHERE clause appears in the SELECT clause.
   Exception: `segments.date` is a core date segment and may appear in WHERE
   without being in SELECT.
3. Query does not contain OR (use IN instead).
4. No ORDER BY fields that aren't also in SELECT.

Usage in tests::

    from tests._gaql_lint import assert_gaql_valid
    assert_gaql_valid(QUERY)
"""
from __future__ import annotations

import re

_DATE_EXEMPT_FIELDS = frozenset(
    {
        "segments.date",
        "change_event.change_date_time",
        "change_status.last_change_date_time",
    }
)

# Fields that may appear in WHERE without needing to be in SELECT
# because they are implicit filters / structural constraints only
_WHERE_IMPLICIT_OK = frozenset(
    {
        "ad_group_criterion.type",
        "conversion_action.status",
        "campaign_budget.status",
    }
)


def _extract_clause(query: str, keyword: str) -> str:
    """Return the text of a SQL clause (SELECT/WHERE/ORDER BY) as a flat string."""
    # Normalize whitespace
    q = " ".join(query.split())
    pattern = rf"\b{keyword}\b(.*?)(?:\b(?:FROM|WHERE|ORDER BY|GROUP BY|LIMIT|HAVING)\b|$)"
    m = re.search(pattern, q, re.IGNORECASE | re.DOTALL)
    if m:
        return m.group(1).strip()
    return ""


def _extract_select_fields(query: str) -> set[str]:
    """Return the set of dotted field names in the SELECT clause."""
    select_text = _extract_clause(query, "SELECT")
    # Split on commas, strip whitespace
    fields = set()
    for raw in select_text.split(","):
        field = raw.strip().split()[0] if raw.strip() else ""
        if field:
            fields.add(field.lower())
    return fields


def _extract_where_fields(query: str) -> set[str]:
    """Return the set of dotted field names referenced in the WHERE clause."""
    where_text = _extract_clause(query, "WHERE")
    if not where_text:
        return set()
    # Match dotted field names like campaign.id, segments.date
    fields = set()
    for match in re.finditer(r"\b([a-z_]+(?:\.[a-z_]+)+)\b", where_text, re.IGNORECASE):
        candidate = match.group(1).lower()
        # Skip SQL keywords and string literals
        if candidate not in {"between", "and", "or", "not", "in", "is", "null", "like"}:
            fields.add(candidate)
    return fields


def _extract_order_by_fields(query: str) -> set[str]:
    """Return the set of fields referenced in ORDER BY."""
    q = " ".join(query.split())
    m = re.search(r"\bORDER BY\b(.*?)(?:\bLIMIT\b|$)", q, re.IGNORECASE)
    if not m:
        return set()
    fields = set()
    for raw in m.group(1).split(","):
        parts = raw.strip().split()
        if parts:
            field = parts[0].lower()
            if "." in field:
                fields.add(field)
    return fields


def assert_gaql_valid(query: str) -> None:
    """Assert a GAQL query passes the smoke checks. Raises AssertionError on failure."""
    # Skip stub queries
    if not query or query.startswith("--"):
        return

    q_upper = query.upper()

    # Rule 1: must have SELECT and FROM
    assert "SELECT" in q_upper, "GAQL query missing SELECT clause"
    assert "FROM" in q_upper, "GAQL query missing FROM clause"

    # Rule 2: no OR keyword
    # Use word-boundary regex to avoid matching "ORDER"
    assert not re.search(r"\bOR\b", query, re.IGNORECASE), (
        "GAQL query contains OR — use IN() instead"
    )

    select_fields = _extract_select_fields(query)
    where_fields = _extract_where_fields(query)
    order_by_fields = _extract_order_by_fields(query)

    # Rule 3: every WHERE field must be in SELECT (with exemptions)
    for field in where_fields:
        if field in _DATE_EXEMPT_FIELDS:
            continue
        if field in _WHERE_IMPLICIT_OK:
            continue
        assert field in select_fields, (
            f"WHERE field '{field}' is not in the SELECT clause. "
            "GAQL requires WHERE fields to be selected (except segments.date)."
        )

    # Rule 4: every ORDER BY field must be in SELECT
    for field in order_by_fields:
        assert field in select_fields, (
            f"ORDER BY field '{field}' is not in the SELECT clause."
        )
