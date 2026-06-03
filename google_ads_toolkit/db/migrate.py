"""SQLite schema migration for google-ads-toolkit.

Applies `schema.sql` idempotently. Running against an existing DB is a no-op
plus any additive migrations that landed since the current `schema_versions`
row.

Usage:
    from google_ads_toolkit.db.migrate import apply_schema, get_connection
    apply_schema("/path/to/ads.db")
    conn = get_connection("/path/to/ads.db")
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_FILE = Path(__file__).parent / "schema.sql"


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection with sane defaults.

    - row_factory = sqlite3.Row so callers can do row["col"]
    - foreign_keys stays OFF per schema convention
    - WAL mode for concurrent read during pull runs
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=OFF")
    return conn


def apply_schema(db_path: str | Path) -> None:
    """Apply schema.sql to the target DB. Idempotent.

    The schema file uses CREATE TABLE IF NOT EXISTS and CREATE INDEX IF NOT EXISTS
    throughout, so running this against an existing DB is safe.
    """
    conn = get_connection(db_path)
    try:
        schema_sql = SCHEMA_FILE.read_text(encoding="utf-8")
        conn.executescript(schema_sql)
        conn.commit()
    finally:
        conn.close()


def current_schema_version(db_path: str | Path) -> int:
    """Return the highest applied schema version, or 0 if schema_versions is empty."""
    conn = get_connection(db_path)
    try:
        try:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM schema_versions"
            ).fetchone()
            return int(row["v"]) if row else 0
        except sqlite3.OperationalError:
            return 0  # table doesn't exist yet
    finally:
        conn.close()
