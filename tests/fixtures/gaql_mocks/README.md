# GAQL fixture format

Every module under `google_ads_toolkit/gaql/` ships with a fixture file in
this directory, named `<module>.json`. For example, `gaql/campaigns.py` has
`tests/fixtures/gaql_mocks/campaigns.json`.

The fixture represents the canned API response a GAQL query would return.
Tests feed it into the module's `parse_row` function and assert the output
row dict matches the schema for the target SQLite table.

## File shape

```json
{
  "module": "campaigns",
  "description": "campaign structure + daily perf + impression share",
  "query_template_args": {
    "customer_id": "1234567890",
    "date_range": "LAST_7_DAYS"
  },
  "mock_rows": [
    {
      "campaign": {
        "id": "123456789",
        "resource_name": "customers/1234567890/campaigns/123456789",
        "name": "GOOG | Campaign A | W2",
        "status": "ENABLED",
        "advertising_channel_type": "SEARCH",
        "bidding_strategy_type": "MANUAL_CPC",
        "campaign_budget": "customers/1234567890/campaignBudgets/987654321"
      },
      "metrics": {
        "impressions": "1500",
        "clicks": "75",
        "cost_micros": "45000000",
        "conversions": 3.0,
        "ctr": 0.05,
        "average_cpc": 600000
      },
      "segments": {
        "date": "2026-04-14"
      }
    }
  ],
  "expected_dim_rows": [
    {
      "table": "campaigns",
      "row": {
        "campaign_id": "123456789",
        "customer_id": "1234567890",
        "name": "GOOG | Campaign A | W2",
        "status": "ENABLED",
        "advertising_channel_type": "SEARCH",
        "bidding_strategy_type": "MANUAL_CPC",
        "budget_id": "987654321"
      }
    }
  ],
  "expected_fact_rows": [
    {
      "table": "campaign_daily",
      "row": {
        "date": "2026-04-14",
        "campaign_id": "123456789",
        "customer_id": "1234567890",
        "impressions": 1500,
        "clicks": 75,
        "cost_micros": 45000000,
        "conversions": 3.0,
        "ctr": 0.05,
        "average_cpc_micros": 600000
      }
    }
  ]
}
```

## Rules for Wave 1 GA-1 agent

1. Every GAQL query module has exactly one fixture file.
2. `mock_rows` simulates what the `GoogleAdsService.search_stream` iterator
   yields (proto-plus messages serialized to dict). Field names must match
   the real API shape so tests are meaningful.
3. `expected_dim_rows` and `expected_fact_rows` encode the table rows the
   module's `parse_row` should produce when fed `mock_rows`. They key into
   `db/schema.sql` column names exactly.
4. Mock values should exercise edge cases: null impression share (withheld),
   missing optional fields, zero metrics, non-ASCII campaign names.
5. Keep each fixture small — 2-5 rows is enough. Tests should be fast.

## Rules for Wave 3+ diagnose/report agents

`diagnose/*.py` and `report/*.py` tests use different fixtures: they seed an
in-memory SQLite DB with rows (not GAQL responses). Those fixtures live
alongside the test files as `.sql` or `.json` seeds. Don't put them in
this directory.
