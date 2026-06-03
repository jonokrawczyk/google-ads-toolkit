"""GAQL validate_only preflight.

Wraps `reference/api_examples/gaql_validator.py` from the upstream Google
plugin. Every new GAQL query (in google_ads_toolkit/gaql/*.py) should pass
through `validate(query, customer_id, client)` before being committed.

This is a runtime dry-run, not a static check. It calls the real
GoogleAdsService with validate_only=True so the server catches GAQL bugs
the upstream linter can't.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient


def validate(query: str, *, customer_id: str, client: GoogleAdsClient) -> list[str]:
    """Run a GAQL query with validate_only=True.

    Returns an empty list on success, or a list of error message strings on
    failure. The caller decides whether to raise.
    """
    try:
        ga_service = client.get_service("GoogleAdsService")
        request = client.get_type("SearchGoogleAdsRequest")
        request.customer_id = customer_id
        request.query = query
        request.validate_only = True
        ga_service.search(request=request)
        return []
    except Exception as exc:  # pragma: no cover - exercised in integration tests
        return [str(exc)]
