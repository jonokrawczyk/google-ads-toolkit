"""Read helpers for diagnose/ and report/ consumers.

These are deliberate, named helpers — not a generic query runner — so every
read path is grep-able and the SQL lives in one place per concern.

Wave 1 agents (diagnose, report) extend this file with the specific queries
they need. Keep them here, not scattered in detector modules.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable


def campaigns_by_name_like(
    conn: sqlite3.Connection, pattern: str
) -> list[sqlite3.Row]:
    """Fetch campaigns whose name matches a SQL LIKE pattern (case-insensitive).

    Used by scope filters (e.g., scope='Brand' → pattern='%Brand%').
    """
    sql = "SELECT * FROM campaigns WHERE name LIKE :pattern COLLATE NOCASE"
    return list(conn.execute(sql, {"pattern": pattern}))


def campaign_daily_window(
    conn: sqlite3.Connection,
    *,
    campaign_ids: Iterable[str] | None = None,
    start_date: str,
    end_date: str,
) -> list[sqlite3.Row]:
    """Fetch campaign_daily rows in an inclusive date window.

    When `campaign_ids` is None, returns all campaigns.
    """
    if campaign_ids is None:
        sql = """
            SELECT * FROM campaign_daily
            WHERE date BETWEEN :start_date AND :end_date
            ORDER BY date, campaign_id
        """
        return list(
            conn.execute(sql, {"start_date": start_date, "end_date": end_date})
        )
    ids = list(campaign_ids)
    placeholders = ",".join("?" * len(ids))
    sql = f"""
        SELECT * FROM campaign_daily
        WHERE date BETWEEN ? AND ?
          AND campaign_id IN ({placeholders})
        ORDER BY date, campaign_id
    """
    return list(conn.execute(sql, [start_date, end_date, *ids]))


def latest_pull_run(conn: sqlite3.Connection, puller: str) -> sqlite3.Row | None:
    sql = """
        SELECT * FROM pull_runs
        WHERE puller = :puller
        ORDER BY started_at DESC
        LIMIT 1
    """
    return conn.execute(sql, {"puller": puller}).fetchone()


def open_findings(
    conn: sqlite3.Connection,
    *,
    severity: str | None = None,
    scope: str | None = None,
) -> list[sqlite3.Row]:
    """Return findings with status='new' or 'acknowledged', optionally filtered."""
    where = ["status IN ('new', 'acknowledged')"]
    params: dict[str, str] = {}
    if severity is not None:
        where.append("severity = :severity")
        params["severity"] = severity
    if scope is not None:
        where.append("scope = :scope")
        params["scope"] = scope
    sql = (
        "SELECT * FROM findings WHERE "
        + " AND ".join(where)
        + " ORDER BY detected_at DESC"
    )
    return list(conn.execute(sql, params))
