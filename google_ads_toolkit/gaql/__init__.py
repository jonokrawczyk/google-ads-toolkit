"""GAQL queries and row parsers.

Each module exports:
- QUERY: str — the GAQL query string (parametrized with {placeholders})
- build_query(**kwargs) -> str — fills in placeholders after validation
- parse_row(row: GoogleAdsRow) -> dict — converts a proto row to a dict ready for sqlite upsert

No module in this package calls the API directly. Pullers in google_ads_toolkit/pull/ do that.

Every module has a pytest fixture at tests/fixtures/gaql_mocks/<module>.json defining the expected
parsed-row shape for a canned API response.
"""
