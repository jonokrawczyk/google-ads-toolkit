"""Pull orchestrators.

Each module here calls the Google Ads API via google_ads_toolkit.client, runs one or more GAQL
queries from google_ads_toolkit.gaql, and upserts rows into SQLite via google_ads_toolkit.db.

Every pull run logs a row to the pull_runs provenance table (started_at, ended_at, puller,
customer_id, rows_written, status, error). No exceptions.
"""
