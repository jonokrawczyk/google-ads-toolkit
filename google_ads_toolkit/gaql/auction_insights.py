"""GAQL module: auction insights (STUB).

STATUS: STUBBED — raises NotImplementedError.

REASON: The Google Ads API does not expose auction insights data via a
standard GAQL resource. The Auction Insights report is only accessible
through the Google Ads UI or via the AuctionInsightService (not a GAQL
resource). The `domain_category` resource surfaces category-level
metadata but does NOT contain impression share, overlap rate, position
above rate, top-of-page rate, or absolute top-of-page rate that make
up the Auction Insights report.

Verified via the reference scripts and GAQL field documentation:
- `auction_insight` is NOT a valid GAQL FROM resource.
- The `domain_category` resource has no competitive metrics.
- Competitive metrics (search_impression_share etc.) on `campaign` are
  own-account only — they do not surface competitor domains.

RESOLUTION PATH FOR WAVE 6:
- Verify whether any GAQL resource exposes per-domain auction data.
- If not, consider using the Google Ads API v19+ AuctionInsights report
  via a dedicated non-GAQL endpoint, and write a separate pull module.
- Alternatively, scrape via the Ads UI export (CSV) and ingest into
  a new `auction_insights` table (schema change required).

SCHEMA NOTE: No auction_insights table exists in schema.sql. If this
module is implemented in Wave 6, add the table before shipping the puller.
"""
from __future__ import annotations

from typing import Any

RESOURCE = "domain_category"  # placeholder — see stub note above
DIMENSION_TABLE: str | None = None
FACT_TABLE: str | None = None

QUERY: str = (
    "-- STUB: auction insights not available via standard GAQL. "
    "See module docstring for resolution path."
)


def parse_row(row: Any) -> dict[str, Any]:
    """Not implemented — auction insights require a non-GAQL endpoint."""
    raise NotImplementedError(
        "auction_insights.parse_row is not implemented. "
        "The Google Ads API does not expose competitor auction insight data "
        "via a GAQL resource. See the module docstring for the resolution path."
    )


def format_query(**kwargs: Any) -> str:
    """Not implemented."""
    raise NotImplementedError(
        "auction_insights.format_query is not implemented. "
        "See the module docstring for the resolution path."
    )
