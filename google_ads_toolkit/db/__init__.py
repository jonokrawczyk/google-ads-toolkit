"""SQLite data layer.

schema.sql is the single source of truth for table structure. migrate.py applies it idempotently.
snapshot.py has upsert helpers consumed by pull/. queries.py has read helpers consumed by
diagnose/ and report/.
"""

from google_ads_toolkit.db.migrate import apply_schema, get_connection

__all__ = ["apply_schema", "get_connection"]
