"""Weekly HTML readout generator.

Audience: marketing and finance stakeholders.
Read every Monday. Quant-first. No AI-speak. No em dashes.

Public API:

    html = generate_weekly_readout(conn, customer_id="1234567890", weeks=2)

The function queries SQLite exclusively — no Google Ads API calls.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

_TEMPLATE_DIR = Path(__file__).parent / "templates"
_TEMPLATE_NAME = "weekly.html.j2"

# Default ramp-gate targets. The ramp gate is an optional feature that checks
# whether a campaign matching a configured name pattern has cleared a CPC ceiling
# and a minimum-conversions floor. It is OFF by default (no pattern configured).
_DEFAULT_RAMP_CPC_TARGET_MICROS = 15_000_000  # $15.00
_DEFAULT_RAMP_CONVERSION_TARGET = 1  # at least 1 conversion

# Severity order for sorting findings
_SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------


def _parse_as_of(as_of: str | None) -> date:
    if as_of is None:
        return datetime.utcnow().date()
    return date.fromisoformat(as_of)


def _week_number(as_of: date) -> int:
    """ISO week number of the reporting date."""
    return as_of.isocalendar()[1]


# ---------------------------------------------------------------------------
# Query helpers (local to report — candidates for db/queries.py later)
# ---------------------------------------------------------------------------


def _campaign_summary(
    conn: sqlite3.Connection,
    customer_id: str,
    start_date: str,
    end_date: str,
    mid_date: str,
) -> list[dict[str, Any]]:
    """Per-campaign totals for the full window plus WoW deltas.

    Columns returned:
        campaign_id, name, status, spend_7d, spend_14d, wow_delta_pct,
        conversions_14d, avg_cpc_micros, search_impression_share,
        search_budget_lost_impression_share
    """
    sql = """
        SELECT
            c.campaign_id,
            c.name,
            c.status,
            COALESCE(SUM(CASE WHEN cd.date > :mid THEN cd.cost_micros ELSE 0 END), 0)
                AS spend_7d_micros,
            COALESCE(SUM(cd.cost_micros), 0) AS spend_14d_micros,
            COALESCE(SUM(CASE WHEN cd.date > :mid THEN cd.conversions ELSE 0 END), 0.0)
                AS conversions_7d,
            COALESCE(SUM(cd.conversions), 0.0) AS conversions_14d,
            COALESCE(AVG(CASE WHEN cd.date > :mid THEN cd.average_cpc_micros END), 0)
                AS avg_cpc_micros,
            COALESCE(AVG(CASE WHEN cd.date > :mid THEN cd.search_impression_share END), 0.0)
                AS search_impression_share,
            COALESCE(AVG(CASE WHEN cd.date > :mid
                THEN cd.search_budget_lost_impression_share END), 0.0)
                AS search_budget_lost_impression_share,
            COALESCE(SUM(CASE WHEN cd.date <= :mid THEN cd.cost_micros ELSE 0 END), 0)
                AS prev_7d_micros
        FROM campaigns c
        LEFT JOIN campaign_daily cd
            ON cd.campaign_id = c.campaign_id
            AND cd.date BETWEEN :start AND :end
        WHERE c.customer_id = :cid
        GROUP BY c.campaign_id, c.name, c.status
        ORDER BY spend_14d_micros DESC
    """
    rows = conn.execute(
        sql,
        {"cid": customer_id, "start": start_date, "end": end_date, "mid": mid_date},
    ).fetchall()

    results = []
    for r in rows:
        prev = r["prev_7d_micros"] or 0
        curr = r["spend_7d_micros"] or 0
        if prev > 0:
            wow_delta = ((curr - prev) / prev) * 100.0
        elif curr > 0:
            wow_delta = 100.0
        else:
            wow_delta = 0.0

        results.append(
            {
                "campaign_id": r["campaign_id"],
                "name": r["name"] or "(unnamed)",
                "status": r["status"] or "UNKNOWN",
                "spend_7d": curr / 1_000_000,
                "spend_14d": r["spend_14d_micros"] / 1_000_000,
                "wow_delta_pct": round(wow_delta, 1),
                "conversions_14d": round(r["conversions_14d"], 1),
                "avg_cpc": (r["avg_cpc_micros"] or 0) / 1_000_000,
                "search_impression_share": round(
                    (r["search_impression_share"] or 0.0) * 100, 1
                ),
                "search_budget_lost_is": round(
                    (r["search_budget_lost_impression_share"] or 0.0) * 100, 1
                ),
            }
        )
    return results


def _open_findings(
    conn: sqlite3.Connection,
    customer_id: str,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Top findings by severity, open status, capped at `limit`."""
    sql = """
        SELECT
            id, detector, severity, scope, entity_type, entity_name,
            summary, recommended_action, detected_at
        FROM findings
        WHERE status IN ('new', 'acknowledged')
          AND severity IN ('critical', 'high')
          AND customer_id = :cid
        ORDER BY
            CASE severity
                WHEN 'critical' THEN 0
                WHEN 'high'     THEN 1
                ELSE 2
            END,
            detected_at DESC
        LIMIT :lim
    """
    rows = conn.execute(sql, {"cid": customer_id, "lim": limit}).fetchall()
    results = []
    for r in rows:
        action_summary = ""
        if r["recommended_action"]:
            try:
                action_data = json.loads(r["recommended_action"])
                action_summary = action_data.get("description", action_data.get("writer", ""))
            except (json.JSONDecodeError, AttributeError):
                action_summary = str(r["recommended_action"])[:120]
        results.append(
            {
                "id": r["id"],
                "detector": r["detector"] or "",
                "severity": r["severity"],
                "scope": r["scope"] or "",
                "entity_type": r["entity_type"] or "",
                "entity_name": r["entity_name"] or "",
                "summary": r["summary"],
                "action_summary": action_summary,
                "detected_at": (r["detected_at"] or "")[:10],
            }
        )
    return results


def _user_list_health(
    conn: sqlite3.Connection, customer_id: str
) -> list[dict[str, Any]]:
    """Customer Match + user list health rows."""
    sql = """
        SELECT
            user_list_id, name, type, membership_status,
            size_for_search, match_rate_percentage
        FROM user_lists
        WHERE customer_id = :cid
        ORDER BY name
    """
    rows = conn.execute(sql, {"cid": customer_id}).fetchall()
    results = []
    for r in rows:
        match_rate = r["match_rate_percentage"]
        results.append(
            {
                "name": r["name"] or "(unnamed)",
                "type": r["type"] or "",
                "status": r["membership_status"] or "",
                "size_for_search": r["size_for_search"],
                "match_rate": match_rate,
                "match_rate_display": (
                    f"{match_rate:.0f}%" if match_rate is not None else "N/A"
                ),
                "match_bar_segments": _bar_segments(
                    match_rate / 100.0 if match_rate is not None else None
                ),
            }
        )
    return results


def _conversion_health(
    conn: sqlite3.Connection, customer_id: str, as_of: date
) -> list[dict[str, Any]]:
    """Conversion action health rows."""
    sql = """
        SELECT
            conversion_action_id, name, category, status, type,
            last_conversion_date
        FROM conversion_actions
        WHERE customer_id = :cid
          AND status != 'REMOVED'
        ORDER BY primary_for_goal DESC, name
    """
    rows = conn.execute(sql, {"cid": customer_id}).fetchall()
    results = []
    for r in rows:
        lcd = r["last_conversion_date"]
        badge = _conversion_badge(lcd, as_of)
        results.append(
            {
                "name": r["name"] or "(unnamed)",
                "category": r["category"] or "",
                "status": r["status"] or "",
                "type": r["type"] or "",
                "last_conversion_date": lcd or "never",
                "badge": badge,
            }
        )
    return results


def _top_search_terms(
    conn: sqlite3.Connection, customer_id: str, start_date: str, end_date: str
) -> list[dict[str, Any]]:
    """Top 10 converting search terms in the window."""
    sql = """
        SELECT
            search_term,
            SUM(conversions) AS total_conversions,
            SUM(clicks) AS total_clicks,
            SUM(cost_micros) AS total_cost_micros
        FROM search_term_daily
        WHERE customer_id = :cid
          AND date BETWEEN :start AND :end
        GROUP BY search_term
        ORDER BY total_conversions DESC, total_clicks DESC
        LIMIT 10
    """
    rows = conn.execute(
        sql, {"cid": customer_id, "start": start_date, "end": end_date}
    ).fetchall()
    return [
        {
            "search_term": r["search_term"],
            "conversions": round(r["total_conversions"], 1),
            "clicks": r["total_clicks"],
            "cost": (r["total_cost_micros"] or 0) / 1_000_000,
        }
        for r in rows
    ]


def _ramp_gates(
    conn: sqlite3.Connection,
    customer_id: str,
    start_date: str,
    end_date: str,
    mid_date: str,
    ramp_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Optional campaign ramp-gate data.

    The ramp gate checks whether a single campaign matching a configured
    name pattern has cleared two thresholds over the trailing 7-day window:

        1. Average 7-day CPC <= the configured CPC target
        2. Conversions in the last 7 days >= the configured conversion target

    The feature is OFF by default. Pass `ramp_config` with a non-empty
    `name_pattern` (a SQL LIKE pattern, e.g. '%BOF%') to enable it. When no
    pattern is configured the gate no-ops and returns ``found: False``.
    """
    cfg = ramp_config or {}
    name_pattern = cfg.get("name_pattern")
    cpc_target_micros = cfg.get("cpc_target_micros", _DEFAULT_RAMP_CPC_TARGET_MICROS)
    conversion_target = cfg.get("conversion_target", _DEFAULT_RAMP_CONVERSION_TARGET)

    not_found = {
        "found": False,
        "campaign_name": None,
        "avg_cpc": None,
        "avg_cpc_display": "N/A",
        "cpc_gate_pass": None,
        "pov_count": None,
        "pov_gate_pass": None,
        "ramp_ready": None,
    }

    if not name_pattern:
        return not_found

    sql = """
        SELECT
            c.campaign_id,
            c.name,
            COALESCE(AVG(CASE WHEN cd.date > :mid THEN cd.average_cpc_micros END), 0)
                AS avg_cpc_micros_7d,
            COALESCE(SUM(CASE WHEN cd.date > :mid THEN cd.conversions ELSE 0 END), 0.0)
                AS conversions_7d
        FROM campaigns c
        LEFT JOIN campaign_daily cd
            ON cd.campaign_id = c.campaign_id
            AND cd.date BETWEEN :start AND :end
        WHERE c.customer_id = :cid
          AND c.name LIKE :pattern COLLATE NOCASE
        GROUP BY c.campaign_id, c.name
        ORDER BY conversions_7d DESC
        LIMIT 1
    """
    row = conn.execute(
        sql,
        {
            "cid": customer_id,
            "start": start_date,
            "end": end_date,
            "mid": mid_date,
            "pattern": name_pattern,
        },
    ).fetchone()

    if row is None:
        return not_found

    avg_cpc_micros = row["avg_cpc_micros_7d"] or 0
    avg_cpc = avg_cpc_micros / 1_000_000
    conversion_count = row["conversions_7d"] or 0.0
    cpc_gate = avg_cpc <= (cpc_target_micros / 1_000_000) if avg_cpc > 0 else False
    conversion_gate = conversion_count >= conversion_target

    return {
        "found": True,
        "campaign_name": row["name"],
        "avg_cpc": avg_cpc,
        "avg_cpc_display": f"${avg_cpc:.2f}",
        "cpc_target_display": f"${cpc_target_micros / 1_000_000:.0f}",
        "cpc_gate_pass": cpc_gate,
        "pov_count": round(conversion_count, 0),
        "pov_target": conversion_target,
        "pov_gate_pass": conversion_gate,
        "ramp_ready": cpc_gate and conversion_gate,
    }


# ---------------------------------------------------------------------------
# Scoreboard totals
# ---------------------------------------------------------------------------


def _scoreboard(
    campaigns: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> dict[str, Any]:
    total_spend = sum(c["spend_14d"] for c in campaigns)
    total_conversions = sum(c["conversions_14d"] for c in campaigns)
    cpa = (total_spend / total_conversions) if total_conversions > 0 else None
    critical_count = sum(1 for f in findings if f["severity"] == "critical")
    return {
        "total_spend": f"${total_spend:,.2f}",
        "total_conversions": f"{total_conversions:.0f}",
        "cpa": f"${cpa:,.2f}" if cpa is not None else "N/A",
        "critical_findings": critical_count,
        "active_campaigns": len([c for c in campaigns if c["status"] == "ENABLED"]),
    }


# ---------------------------------------------------------------------------
# Executive summary bullets
# ---------------------------------------------------------------------------


def _exec_summary_bullets(
    scoreboard: dict[str, Any],
    ramp: dict[str, Any],
    findings: list[dict[str, Any]],
    campaigns: list[dict[str, Any]],
) -> list[str]:
    bullets = []

    # Spend bullet
    bullets.append(
        f"Total spend for the period: {scoreboard['total_spend']} across "
        f"{scoreboard['active_campaigns']} active campaigns."
    )

    # Ramp gate (optional; only emitted when configured and a campaign matches)
    if ramp.get("found"):
        name = ramp.get("campaign_name") or "ramp campaign"
        if ramp.get("ramp_ready"):
            bullets.append(
                f"Ramp gate ({name}): green. CPC at {ramp['avg_cpc_display']} "
                f"(target {ramp['cpc_target_display']}), "
                f"{int(ramp['pov_count'])} conversion(s) in the last 7 days."
            )
        else:
            fails = []
            if not ramp.get("cpc_gate_pass"):
                fails.append(
                    f"CPC at {ramp['avg_cpc_display']} vs. "
                    f"{ramp['cpc_target_display']} target"
                )
            if not ramp.get("pov_gate_pass"):
                fails.append(
                    f"{int(ramp['pov_count'])} conversion(s) vs. "
                    f"{ramp['pov_target']} required"
                )
            bullets.append(
                f"Ramp gate ({name}): not yet. " + "; ".join(fails) + "."
            )

    # Critical findings
    if scoreboard["critical_findings"] > 0:
        bullets.append(
            f"{scoreboard['critical_findings']} critical finding(s) need attention. "
            "Details in the findings section."
        )

    # Top spend drop
    drops = [c for c in campaigns if c["wow_delta_pct"] < -25 and c["spend_7d"] > 0]
    if drops:
        d = drops[0]
        bullets.append(
            f"Spend on {d['name']} dropped {abs(d['wow_delta_pct']):.0f}% "
            "week-over-week. Investigate pacing or budget."
        )

    return bullets


# ---------------------------------------------------------------------------
# Bar segments helper
# ---------------------------------------------------------------------------


def _bar_segments(ratio: float | None, segments: int = 10) -> list[bool]:
    """Return a list of booleans for a segmented bar (10 blocks)."""
    if ratio is None:
        return [False] * segments
    ratio = max(0.0, min(1.0, ratio))
    lit = round(ratio * segments)
    return [i < lit for i in range(segments)]


# ---------------------------------------------------------------------------
# Conversion badge
# ---------------------------------------------------------------------------


def _conversion_badge(last_date: str | None, as_of: date) -> str:
    if not last_date:
        return "broken"
    try:
        ld = date.fromisoformat(last_date)
    except ValueError:
        return "broken"
    delta = (as_of - ld).days
    if delta <= 7:
        return "healthy"
    if delta <= 30:
        return "stale"
    return "broken"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def generate_weekly_readout(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    weeks: int = 2,
    as_of: str | None = None,
    ramp_config: dict[str, Any] | None = None,
) -> str:
    """Query the SQLite warehouse, build the report context, render and return HTML.

    Does NOT write to disk. The CLI caller handles --out.

    Args:
        conn: Open sqlite3.Connection with row_factory = sqlite3.Row.
        customer_id: Google Ads customer ID (10 digits, no hyphens).
        weeks: Number of trailing weeks in the reporting window.
        as_of: ISO date string (YYYY-MM-DD). Defaults to today UTC.
        ramp_config: Optional ramp-gate config. Pass a dict with a non-empty
            `name_pattern` (SQL LIKE, e.g. '%BOF%') plus optional
            `cpc_target_micros` and `conversion_target` to enable the gate.
            Off by default.

    Returns:
        HTML string.
    """
    as_of_date = _parse_as_of(as_of)
    end_date = as_of_date.isoformat()
    start_date = (as_of_date - timedelta(days=weeks * 7)).isoformat()
    # Mid-point divides window into two equal halves for WoW delta
    mid_date = (as_of_date - timedelta(days=7)).isoformat()
    week_number = _week_number(as_of_date)

    campaigns = _campaign_summary(conn, customer_id, start_date, end_date, mid_date)
    findings = _open_findings(conn, customer_id)
    user_lists = _user_list_health(conn, customer_id)
    conversions = _conversion_health(conn, customer_id, as_of_date)
    search_terms = _top_search_terms(conn, customer_id, start_date, end_date)
    ramp = _ramp_gates(conn, customer_id, start_date, end_date, mid_date, ramp_config)
    scoreboard = _scoreboard(campaigns, findings)
    exec_bullets = _exec_summary_bullets(scoreboard, ramp, findings, campaigns)

    context: dict[str, Any] = {
        "customer_id": customer_id,
        "as_of": end_date,
        "start_date": start_date,
        "week_number": week_number,
        "weeks": weeks,
        "campaigns": campaigns,
        "findings": findings,
        "user_lists": user_lists,
        "conversions": conversions,
        "search_terms": search_terms,
        "ramp": ramp,
        "scoreboard": scoreboard,
        "exec_bullets": exec_bullets,
    }

    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "j2"]),
    )
    template = env.get_template(_TEMPLATE_NAME)
    return template.render(**context)
