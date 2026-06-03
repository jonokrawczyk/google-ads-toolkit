"""Report module: negative keyword audit XLSX.

Generates a multi-tab XLSX summarising all negatives, coverage gaps, search-term
gaps, and recommended additions for a Google Ads account.

Reads:
  - customer_negative_criteria
  - shared_sets, shared_criteria, campaign_shared_sets
  - campaign_negative_criteria, ad_group_negative_criteria
  - campaigns, ad_groups, search_term_daily
  - external research JSON (optional)

Public API:
    stats = render(db_path, out_path, search_term_days=60, research_json=None)
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from rich.console import Console

console = Console()

# Highlight colours for coverage gaps
_RED_FILL = PatternFill(fill_type="solid", fgColor="FFC7CE")
_RED_FONT = Font(color="9C0006")


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


def _conn(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def _scalar(conn: sqlite3.Connection, sql: str, params: dict | None = None) -> Any:
    row = conn.execute(sql, params or {}).fetchone()
    return row[0] if row else 0


def _df(conn: sqlite3.Connection, sql: str, params: dict | None = None) -> pd.DataFrame:
    rows = conn.execute(sql, params or {}).fetchall()
    if not rows:
        return pd.DataFrame()
    cols = [d[0] for d in conn.execute(sql, params or {}).description]
    return pd.DataFrame([dict(zip(cols, tuple(r))) for r in rows])


def _df2(conn: sqlite3.Connection, sql: str, params: dict | None = None) -> pd.DataFrame:
    """Fetch using cursor so columns are available even on empty result."""
    cur = conn.execute(sql, params or {})
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    return pd.DataFrame([dict(zip(cols, tuple(r))) for r in rows], columns=cols)


# ---------------------------------------------------------------------------
# Data fetch functions
# ---------------------------------------------------------------------------


def _fetch_account_negatives(conn: sqlite3.Connection) -> pd.DataFrame:
    sql = """
        SELECT
            'account'   AS scope,
            ''          AS list_name,
            text        AS term,
            match_type,
            type,
            first_seen_at,
            last_seen_at
        FROM customer_negative_criteria
        ORDER BY term
    """
    return _df2(conn, sql)


def _fetch_shared_criteria(conn: sqlite3.Connection) -> pd.DataFrame:
    sql = """
        SELECT
            'shared:' || ss.name  AS scope,
            ss.name               AS list_name,
            sc.text               AS term,
            sc.match_type,
            sc.type,
            sc.first_seen_at,
            sc.last_seen_at
        FROM shared_criteria sc
        JOIN shared_sets ss ON ss.shared_set_id = sc.shared_set_id
        ORDER BY scope, list_name, term
    """
    return _df2(conn, sql)


def _fetch_shared_sets_overview(conn: sqlite3.Connection) -> pd.DataFrame:
    sql = """
        SELECT
            ss.shared_set_id,
            ss.name           AS list_name,
            ss.type,
            ss.member_count,
            COUNT(css.campaign_id) AS attached_campaign_count
        FROM shared_sets ss
        LEFT JOIN campaign_shared_sets css ON css.shared_set_id = ss.shared_set_id
        GROUP BY ss.shared_set_id, ss.name, ss.type, ss.member_count
        ORDER BY ss.name
    """
    df = _df2(conn, sql)
    if df.empty:
        df = pd.DataFrame(
            columns=["list_id", "list_name", "type", "member_count",
                     "attached_campaign_count", "attached_campaign_names"]
        )
        return df

    # Build attached_campaign_names
    names_sql = """
        SELECT css.shared_set_id, GROUP_CONCAT(c.name, '; ') AS campaign_names
        FROM campaign_shared_sets css
        JOIN campaigns c ON c.campaign_id = css.campaign_id
        GROUP BY css.shared_set_id
    """
    names_df = _df2(conn, names_sql)
    if not names_df.empty:
        df = df.merge(names_df, on="shared_set_id", how="left")
        df.rename(columns={"campaign_names": "attached_campaign_names"}, inplace=True)
    else:
        df["attached_campaign_names"] = ""
    # Rename shared_set_id -> list_id for display
    df.rename(columns={"shared_set_id": "list_id"}, inplace=True)
    return df


def _fetch_coverage_matrix(
    conn: sqlite3.Connection,
) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Returns (matrix_df, campaign_names, list_names)."""
    # Enabled campaigns
    camps_sql = """
        SELECT campaign_id, name
        FROM campaigns
        WHERE status = 'ENABLED'
        ORDER BY name
    """
    camps_df = _df2(conn, camps_sql)

    # Shared sets
    lists_sql = "SELECT shared_set_id, name FROM shared_sets ORDER BY name"
    lists_df = _df2(conn, lists_sql)

    # Attachments
    attach_sql = "SELECT campaign_id, shared_set_id FROM campaign_shared_sets"
    attach_df = _df2(conn, attach_sql)

    if camps_df.empty or lists_df.empty:
        matrix = pd.DataFrame()
        return matrix, [], []

    camp_names = camps_df["name"].tolist()
    list_names = lists_df["name"].tolist()

    # Build pivot: rows=campaigns, cols=lists, values=attached
    attach_set: set[tuple[str, str]] = set()
    if not attach_df.empty:
        for _, row in attach_df.iterrows():
            attach_set.add((row["campaign_id"], row["shared_set_id"]))

    list_id_to_name = dict(zip(lists_df["shared_set_id"], lists_df["name"]))

    matrix_rows = []
    for _, camp in camps_df.iterrows():
        row_data: dict[str, Any] = {"campaign_name": camp["name"]}
        for _, lst in lists_df.iterrows():
            attached = (camp["campaign_id"], lst["shared_set_id"]) in attach_set
            row_data[list_id_to_name[lst["shared_set_id"]]] = "OK" if attached else "GAP"
        row_data["account_level_applies"] = "OK"
        matrix_rows.append(row_data)

    matrix = pd.DataFrame(matrix_rows)
    return matrix, camp_names, list_names


def _fetch_campaign_negatives(conn: sqlite3.Connection) -> pd.DataFrame:
    sql = """
        SELECT
            cnc.campaign_id,
            c.name  AS campaign_name,
            cnc.text AS term,
            cnc.match_type,
            cnc.type
        FROM campaign_negative_criteria cnc
        LEFT JOIN campaigns c ON c.campaign_id = cnc.campaign_id
        ORDER BY campaign_name, term
    """
    return _df2(conn, sql)


def _fetch_ad_group_negatives(conn: sqlite3.Connection) -> pd.DataFrame:
    sql = """
        SELECT
            c.name  AS campaign_name,
            ag.name AS ad_group_name,
            agnc.text AS term,
            agnc.match_type,
            agnc.type
        FROM ad_group_negative_criteria agnc
        LEFT JOIN campaigns c ON c.campaign_id = agnc.campaign_id
        LEFT JOIN ad_groups ag ON ag.ad_group_id = agnc.ad_group_id
        ORDER BY campaign_name, ad_group_name, term
    """
    return _df2(conn, sql)


def _fetch_search_term_gaps(
    conn: sqlite3.Connection,
    search_term_days: int,
    all_negative_terms: set[str],
    cutoff_date: str,
) -> pd.DataFrame:
    sql = """
        SELECT
            search_term,
            SUM(cost_micros)   AS total_cost_micros,
            SUM(clicks)        AS total_clicks,
            SUM(impressions)   AS total_impressions,
            SUM(conversions)   AS total_conversions
        FROM search_term_daily
        WHERE date >= :cutoff
          AND (cost_micros > 0 OR clicks > 0)
        GROUP BY search_term
        ORDER BY total_cost_micros DESC
    """
    df = _df2(conn, sql, {"cutoff": cutoff_date})
    if df.empty:
        df = pd.DataFrame(
            columns=[
                "search_term", "total_cost_usd", "total_clicks",
                "total_impressions", "total_conversions",
                "covered_by_negative", "top_campaign",
            ]
        )
        return df

    # coverage classification
    neg_lower = {t.lower() for t in all_negative_terms if t}

    def _coverage(term: str) -> str:
        tl = term.lower()
        if tl in neg_lower:
            return "yes"
        if any(neg in tl for neg in neg_lower):
            return "partial"
        return "no"

    df["covered_by_negative"] = df["search_term"].apply(_coverage)
    df["total_cost_usd"] = (df["total_cost_micros"].fillna(0) / 1e6).round(2)
    df["total_clicks"] = df["total_clicks"].fillna(0).astype(int)
    df["total_impressions"] = df["total_impressions"].fillna(0).astype(int)
    df["total_conversions"] = df["total_conversions"].fillna(0).round(1)

    # top_campaign per search_term
    top_sql = """
        SELECT
            search_term,
            campaign_id
        FROM (
            SELECT
                search_term,
                campaign_id,
                SUM(cost_micros) AS camp_cost
            FROM search_term_daily
            WHERE date >= :cutoff
            GROUP BY search_term, campaign_id
        )
        GROUP BY search_term
        HAVING MAX(camp_cost)
    """
    top_df = _df2(conn, top_sql, {"cutoff": cutoff_date})
    if not top_df.empty:
        camp_names_sql = "SELECT campaign_id, name FROM campaigns"
        cnames = _df2(conn, camp_names_sql)
        if not cnames.empty:
            top_df = top_df.merge(cnames, on="campaign_id", how="left")
            top_df.rename(columns={"name": "top_campaign"}, inplace=True)
            df = df.merge(top_df[["search_term", "top_campaign"]], on="search_term", how="left")
        else:
            df["top_campaign"] = ""
    else:
        df["top_campaign"] = ""

    # Sort: no first, then by cost desc
    coverage_order = {"no": 0, "partial": 1, "yes": 2}
    df["_cov_order"] = df["covered_by_negative"].map(coverage_order)
    df = df.sort_values(["_cov_order", "total_cost_micros"], ascending=[True, False])
    df = df.drop(columns=["_cov_order", "total_cost_micros"])

    final_cols = [
        "search_term", "total_cost_usd", "total_clicks",
        "total_impressions", "total_conversions",
        "covered_by_negative", "top_campaign",
    ]
    return df[final_cols]


# ---------------------------------------------------------------------------
# Summary counts
# ---------------------------------------------------------------------------


def _build_summary(
    conn: sqlite3.Connection,
    search_term_df: pd.DataFrame,
    research_candidates: list[dict],
    list_names: list[str],
    matrix: pd.DataFrame,
) -> pd.DataFrame:
    acct_count = _scalar(conn, "SELECT COUNT(*) FROM customer_negative_criteria")
    shared_sets_count = _scalar(conn, "SELECT COUNT(*) FROM shared_sets")
    shared_criteria_count = _scalar(conn, "SELECT COUNT(*) FROM shared_criteria")
    campaign_neg_count = _scalar(conn, "SELECT COUNT(*) FROM campaign_negative_criteria")
    ad_group_neg_count = _scalar(conn, "SELECT COUNT(*) FROM ad_group_negative_criteria")
    active_campaigns = _scalar(
        conn, "SELECT COUNT(*) FROM campaigns WHERE status = 'ENABLED'"
    )

    # Campaigns missing any shared list
    if not matrix.empty and list_names:
        gap_mask = matrix[list_names].apply(
            lambda row: (row == "GAP").any(), axis=1
        )
        missing_count = int(gap_mask.sum())
        missing_pct = (
            f"{missing_count / len(matrix) * 100:.1f}%" if len(matrix) > 0 else "0%"
        )
    else:
        missing_count = 0
        missing_pct = "0%"

    # Uncovered search terms
    uncovered_count = (
        int((search_term_df["covered_by_negative"] == "no").sum())
        if not search_term_df.empty and "covered_by_negative" in search_term_df.columns
        else 0
    )

    rec_count = len(research_candidates)

    rows = [
        ("Account-level negatives", acct_count),
        ("Shared lists", shared_sets_count),
        ("Criteria across shared lists", shared_criteria_count),
        ("Campaign-direct negatives", campaign_neg_count),
        ("Ad-group-direct negatives", ad_group_neg_count),
        ("Active campaigns", active_campaigns),
        (
            "Campaigns missing shared list attachment",
            f"{missing_count} ({missing_pct})",
        ),
        ("Search terms with cost/clicks NOT covered by any negative", uncovered_count),
        ("Recommended new negatives (research)", rec_count),
    ]
    return pd.DataFrame(rows, columns=["metric", "value"])


# ---------------------------------------------------------------------------
# Action plan builder
# ---------------------------------------------------------------------------


def _build_action_plan(
    matrix: pd.DataFrame,
    list_names: list[str],
    search_term_df: pd.DataFrame,
    research_candidates: list[dict],
    existing_neg_lower: set[str],
) -> pd.DataFrame:
    actions: list[dict] = []

    # Priority-1a: Coverage gaps — attach shared list X to campaign Y
    if not matrix.empty and list_names:
        for _, row in matrix.iterrows():
            camp = row["campaign_name"]
            for lst in list_names:
                if row.get(lst) == "GAP":
                    actions.append(
                        {
                            "priority": 1,
                            "action_type": "coverage_gap",
                            "target": lst,
                            "term_or_action": "Attach shared list to campaign",
                            "match_type": "",
                            "rationale": f"Campaign '{camp}' has no attachment to '{lst}'",
                        }
                    )

    # Priority-1b: Research-confirmed off-ICP terms not yet applied (top 50)
    # Category priority order (most clearly off-ICP first)
    _OFF_ICP_CATEGORY_ORDER = [
        "emr_vendor",
        "plaintiff_advertising",
        "plaintiff_software",
        "generic_llm",
        "telehealth",
        "patient_portal",
        "consumer_records",
        "consumer_settlement",
        "consumer_provider_search",
        "consumer_rx",
        "symptom_search",
        "free_intent",
    ]
    _off_icp_rank = {cat: i for i, cat in enumerate(_OFF_ICP_CATEGORY_ORDER)}
    off_icp_set = set(_OFF_ICP_CATEGORY_ORDER)

    off_icp_unapplied = [
        c for c in research_candidates
        if not c.get("currently_applied", False)
        and c.get("term", "").lower() not in existing_neg_lower
        and c.get("category", "") in off_icp_set
    ]
    # Sort by category priority order, then alphabetically within category
    off_icp_unapplied.sort(
        key=lambda c: (_off_icp_rank.get(c.get("category", ""), 99), c.get("term", ""))
    )
    for cand in off_icp_unapplied[:50]:
        reason = cand.get("reason", "")
        reason_first = reason.split(".")[0].rstrip() if reason else reason
        actions.append(
            {
                "priority": 1,
                "action_type": "apply_research_negative",
                "target": cand.get("recommended_scope", "shared_set"),
                "term_or_action": cand.get("term", ""),
                "match_type": cand.get("match_type", ""),
                "rationale": (
                    f"Research-confirmed off-ICP. {cand.get('category', '')}. "
                    f"{reason_first}."
                ),
            }
        )

    # Build a lookup: research term -> candidate (for cross-referencing uncovered search terms)
    research_term_lookup: dict[str, dict] = {}
    for cand in research_candidates:
        t = cand.get("term", "").lower()
        if t:
            research_term_lookup[t] = cand

    def _match_research(search_term: str) -> dict | None:
        """Return first research candidate that matches (exact or multi-word substring) the search term.

        Rules:
        - Exact match (any length): always matches.
        - Substring match: only if the research term is multi-word (contains a space) AND >= 8 chars,
          to avoid false positives from short or single-word research terms like 'review', 'free', 'ai'.
        """
        tl = search_term.lower()
        # Exact match first (any length)
        if tl in research_term_lookup:
            return research_term_lookup[tl]
        # Substring: require multi-word research terms of 8+ characters
        for rt, cand in research_term_lookup.items():
            if len(rt) < 8 or " " not in rt:
                continue
            if rt in tl or tl in rt:
                return cand
        return None

    # Priority-2/4: Uncovered search terms — triage, not automatic negatives
    if not search_term_df.empty and "covered_by_negative" in search_term_df.columns:
        uncovered = search_term_df[search_term_df["covered_by_negative"] == "no"].copy()

        if "total_cost_usd" in uncovered.columns:
            high_cost = uncovered[uncovered["total_cost_usd"] > 5.0]
            for _, row in high_cost.iterrows():
                term = row["search_term"]
                research_match = _match_research(term)
                if research_match:
                    reason = research_match.get("reason", "")
                    reason_first = reason.split(".")[0].rstrip() if reason else reason
                    rationale = (
                        f"Uncovered search term — ${row['total_cost_usd']:.2f} spend. "
                        f"Research flagged as off-ICP ({research_match.get('category', '')}): "
                        f"{reason_first}. "
                        f"Recommend adding as {research_match.get('match_type', 'PHRASE')} negative "
                        f"to {research_match.get('recommended_scope', 'shared_set')}."
                    )
                    priority = 2
                else:
                    rationale = (
                        f"Uncovered search term — ${row['total_cost_usd']:.2f} spend. "
                        "Triage: if off-ICP, add as negative; "
                        "if in-market, add as positive keyword or new ad group."
                    )
                    priority = 4
                actions.append(
                    {
                        "priority": priority,
                        "action_type": "triage_search_term",
                        "target": "shared_set",
                        "term_or_action": term,
                        "match_type": "PHRASE",
                        "rationale": rationale,
                    }
                )

        # Impression-only / no-click uncovered terms (impressions > 100, clicks = 0)
        if "total_impressions" in uncovered.columns and "total_clicks" in uncovered.columns:
            waste = uncovered[
                (uncovered["total_impressions"] > 100) & (uncovered["total_clicks"] == 0)
            ]
            # Exclude terms already captured in high_cost block
            high_cost_terms: set[str] = set()
            if "total_cost_usd" in uncovered.columns:
                high_cost_terms = set(uncovered[uncovered["total_cost_usd"] > 5.0]["search_term"])
            for _, row in waste.iterrows():
                term = row["search_term"]
                if term in high_cost_terms:
                    continue
                research_match = _match_research(term)
                if research_match:
                    reason = research_match.get("reason", "")
                    reason_first = reason.split(".")[0].rstrip() if reason else reason
                    rationale = (
                        f"Uncovered search term — {int(row['total_impressions'])} impressions, "
                        f"0 clicks. Research flagged as off-ICP "
                        f"({research_match.get('category', '')}): {reason_first}. "
                        f"Recommend adding as {research_match.get('match_type', 'BROAD')} negative "
                        f"to {research_match.get('recommended_scope', 'shared_set')}."
                    )
                    priority = 2
                else:
                    rationale = (
                        f"Uncovered search term — {int(row['total_impressions'])} impressions, "
                        "0 clicks. Low engagement signal but verify ICP fit before adding as negative."
                    )
                    priority = 4
                actions.append(
                    {
                        "priority": priority,
                        "action_type": "triage_search_term",
                        "target": "shared_set",
                        "term_or_action": term,
                        "match_type": "BROAD",
                        "rationale": rationale,
                    }
                )

    if not actions:
        return pd.DataFrame(
            columns=[
                "priority", "action_type", "target",
                "term_or_action", "match_type", "rationale",
            ]
        )

    df = pd.DataFrame(actions)
    return df.sort_values(["priority", "target"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# XLSX helpers
# ---------------------------------------------------------------------------


def _auto_width(ws) -> None:  # type: ignore[type-arg]
    """Set reasonable column widths based on max content length."""
    for col in ws.columns:
        max_len = 0
        col_letter = col[0].column_letter
        for cell in col:
            try:
                if cell.value is not None:
                    max_len = max(max_len, len(str(cell.value)))
            except Exception:
                pass
        ws.column_dimensions[col_letter].width = min(max(max_len + 2, 10), 60)


def _write_df(writer: pd.ExcelWriter, df: pd.DataFrame, sheet_name: str) -> None:
    """Write a DataFrame to a sheet, then auto-size columns."""
    df.to_excel(writer, sheet_name=sheet_name, index=False)


# ---------------------------------------------------------------------------
# Sheet builders
# ---------------------------------------------------------------------------


def _build_readme(
    customer_id: str,
    refresh_date: str,
    research_path: str,
) -> list[tuple[str, str]]:
    lines = [
        ("Title", "Google Ads Negative Keyword Audit"),
        ("Refresh date", refresh_date),
        ("Customer ID", customer_id),
        ("", ""),
        ("HOW TO USE THIS AUDIT — order of operations", ""),
        (
            "1. Coverage Matrix (sheet 5)",
            "If any x shows up, attach the missing shared list to that campaign first.",
        ),
        (
            "2. Action Plan (sheet 10) priority 1 — apply_research_negative rows",
            "Research-confirmed off-ICP terms. Apply these as negatives. High confidence, clear ICP mismatch.",
        ),
        (
            "3. Search Term Gaps (sheet 8) — TRIAGE each uncovered term",
            "Do NOT blindly add as negatives. For each: if off-ICP add as negative; "
            "if in-market (an in-ICP product term) add as POSITIVE keyword or new ad group; "
            "if ambiguous, leave and monitor next pull.",
        ),
        (
            "4. Recommended Additions (sheet 9)",
            "Full research candidate list (494 entries). Review at your pace — all categories, not just off-ICP.",
        ),
        (
            "WARNING",
            "DO NOT blindly add Action Plan rows as negatives. Sheet 8 surfaces gaps for triage, "
            "not all of which are negative candidates. Your actual product category terms "
            "overlap with some uncovered terms — "
            "those need positive keywords, not exclusions.",
        ),
        ("", ""),
        ("GLOSSARY", ""),
        ("Account-level negative", "Applies to every campaign in the account via customer_negative_criterion."),
        ("Shared list", "A named negative keyword list attached to one or more campaigns (shared_set)."),
        ("Campaign-direct negative", "A negative keyword set directly on one campaign, not via a shared list."),
        ("Ad-group-direct negative", "A negative keyword set directly on one ad group."),
        ("", ""),
        ("HOW TO READ EACH TAB", ""),
        ("Summary", "Key counts at a glance — use as the entry point."),
        ("Account & Shared Negatives", "Every non-campaign-scope negative: account-level and shared list members."),
        ("Shared Lists Overview", "One row per shared list with member count and attached campaigns."),
        ("Coverage Matrix", "Pivot of campaigns x shared lists. Red rows = campaign missing a list."),
        ("Campaign-Direct Negatives", "Negatives set directly on campaigns (candidates to promote to account level)."),
        ("Ad-Group-Direct Negatives", "Negatives set directly on ad groups."),
        ("Search Term Gaps", "Recent search terms with spend/clicks, classified by negative coverage."),
        ("Recommended Additions", "Research-sourced candidates not yet applied."),
        ("Action Plan", "Prioritised actions derived from the above sheets."),
        ("", ""),
        ("ACTION PRIORITY ORDER", ""),
        ("1 — coverage_gap", "Campaigns missing shared list attachments. Fix first."),
        ("1 — apply_research_negative", "Research-confirmed off-ICP terms. Safe to apply as negatives (top 50)."),
        ("2 — triage_search_term (research-matched)", "Uncovered search terms that match a research off-ICP finding. Strong negative candidates — verify before applying."),
        ("4 — triage_search_term (unmatched)", "Uncovered search terms with no research signal. TRIAGE: check ICP fit before deciding. May be positive keyword opportunities."),
        ("", ""),
        ("Research JSON path used", research_path),
    ]
    return lines


def _apply_coverage_highlights(out_path: Path, sheet_name: str, list_names: list[str]) -> None:
    """Post-process coverage matrix: highlight gap rows red, add footer."""
    wb = load_workbook(str(out_path))
    if sheet_name not in wb.sheetnames:
        wb.save(str(out_path))
        return

    ws = wb[sheet_name]
    max_row = ws.max_row
    max_col = ws.max_column

    # Find column indices for list columns (1-indexed)
    header_row = [ws.cell(row=1, column=c).value for c in range(1, max_col + 1)]
    list_col_indices = [
        i + 1 for i, h in enumerate(header_row) if h in list_names
    ]

    gap_rows: list[int] = []
    for r in range(2, max_row + 1):
        has_gap = False
        for c in list_col_indices:
            val = ws.cell(row=r, column=c).value
            if val == "GAP":
                has_gap = True
                # Replace "GAP" with red-filled "x"
                cell = ws.cell(row=r, column=c)
                cell.value = "x"
                cell.fill = _RED_FILL
                cell.font = _RED_FONT
            elif val == "OK":
                ws.cell(row=r, column=c).value = "ok"
        if has_gap:
            gap_rows.append(r)

    # Also highlight entire row red for rows with gaps
    for r in gap_rows:
        for c in range(1, max_col + 1):
            ws.cell(row=r, column=c).fill = _RED_FILL

    # Footer: per-list coverage rate
    footer_row = max_row + 2
    ws.cell(row=footer_row, column=1).value = "Coverage rate"
    ws.cell(row=footer_row, column=1).font = Font(bold=True)
    data_rows = max_row - 1  # exclude header
    for c in list_col_indices:
        ok_count = sum(
            1 for r in range(2, max_row + 1)
            if ws.cell(row=r, column=c).value in ("ok", "OK")
        )
        rate = f"{ok_count / data_rows * 100:.0f}%" if data_rows > 0 else "N/A"
        ws.cell(row=footer_row, column=c).value = rate
        ws.cell(row=footer_row, column=c).font = Font(bold=True)

    # Auto-width after post-processing
    for col in ws.columns:
        max_len = 0
        col_letter = col[0].column_letter
        for cell in col:
            try:
                if cell.value is not None:
                    max_len = max(max_len, len(str(cell.value)))
            except Exception:
                pass
        ws.column_dimensions[col_letter].width = min(max(max_len + 2, 10), 60)

    wb.save(str(out_path))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def render(
    db_path: Path,
    out_path: Path,
    *,
    search_term_days: int = 60,
    research_json: Path | None = None,
) -> dict:
    """Render the negative audit XLSX. Returns dict with summary stats.

    Args:
        db_path: Path to the SQLite ads.db.
        out_path: Destination .xlsx path.
        search_term_days: How many trailing days of search_term_daily to analyse.
        research_json: Optional path to the research candidates JSON file.

    Returns:
        dict with keys: sheets_written, uncovered_search_terms, coverage_gap_campaigns,
        research_candidates, out_path.
    """
    console.print(f"[bold cyan]negative-audit:[/bold cyan] reading {db_path}")
    conn = _conn(db_path)

    # Refresh date — latest pull_run
    refresh_row = conn.execute(
        "SELECT ended_at FROM pull_runs WHERE status='success' ORDER BY ended_at DESC LIMIT 1"
    ).fetchone()
    refresh_date = (refresh_row[0] or datetime.utcnow().isoformat())[:10] if refresh_row else date.today().isoformat()

    customer_id_row = conn.execute("SELECT customer_id FROM accounts LIMIT 1").fetchone()
    customer_id = customer_id_row[0] if customer_id_row else "unknown"

    # ---- Fetch all data ----
    console.print("[dim]  fetching negatives...[/dim]")
    acct_neg_df = _fetch_account_negatives(conn)
    shared_crit_df = _fetch_shared_criteria(conn)
    shared_sets_df = _fetch_shared_sets_overview(conn)
    matrix, camp_names, list_names = _fetch_coverage_matrix(conn)
    camp_neg_df = _fetch_campaign_negatives(conn)
    ag_neg_df = _fetch_ad_group_negatives(conn)

    # Build all-negatives set for coverage classification
    all_neg_terms: set[str] = set()
    for df in [acct_neg_df, shared_crit_df, camp_neg_df, ag_neg_df]:
        if not df.empty and "term" in df.columns:
            all_neg_terms.update(df["term"].dropna().tolist())

    cutoff_date = (date.today() - timedelta(days=search_term_days)).isoformat()
    console.print(f"[dim]  fetching search terms since {cutoff_date}...[/dim]")
    search_term_df = _fetch_search_term_gaps(conn, search_term_days, all_neg_terms, cutoff_date)

    # ---- Research JSON ----
    research_candidates: list[dict] = []
    research_path_str = str(research_json) if research_json else "(none provided)"
    if research_json and research_json.exists() and str(research_json) != "/dev/null":
        try:
            data = json.loads(research_json.read_text())
            research_candidates = data.get("candidates", [])
            console.print(
                f"[dim]  loaded {len(research_candidates)} research candidates from {research_json}[/dim]"
            )
        except Exception as exc:
            console.print(f"[yellow]  research JSON parse error: {exc}[/yellow]")

    # Existing neg set (lower) for research "currently_applied" check
    existing_neg_lower = {t.lower() for t in all_neg_terms if t}

    # ---- Build summary ----
    summary_df = _build_summary(
        conn, search_term_df, research_candidates, list_names, matrix
    )

    # ---- Build action plan ----
    action_df = _build_action_plan(
        matrix, list_names, search_term_df, research_candidates, existing_neg_lower
    )

    conn.close()

    # ---- Write XLSX ----
    out_path.parent.mkdir(parents=True, exist_ok=True)
    console.print(f"[dim]  writing {out_path}...[/dim]")

    with pd.ExcelWriter(str(out_path), engine="openpyxl") as writer:
        # Sheet 1: README (plain text)
        readme_lines = _build_readme(customer_id, refresh_date, research_path_str)
        readme_df = pd.DataFrame(readme_lines, columns=["key", "value"])
        _write_df(writer, readme_df, "README")

        # Sheet 2: Summary
        _write_df(writer, summary_df, "Summary")

        # Sheet 3: Account & Shared Negatives
        combined_neg = pd.concat(
            [acct_neg_df, shared_crit_df], ignore_index=True
        ).sort_values(["scope", "list_name", "term"] if "list_name" in acct_neg_df.columns else ["scope"])
        _write_df(writer, combined_neg, "Account & Shared Negatives")

        # Sheet 4: Shared Lists Overview
        # Drop shared_set_id column if it got merged in
        overview_cols = ["list_id", "list_name", "type", "member_count",
                         "attached_campaign_count", "attached_campaign_names"]
        if not shared_sets_df.empty:
            present = [c for c in overview_cols if c in shared_sets_df.columns]
            _write_df(writer, shared_sets_df[present], "Shared Lists Overview")
        else:
            _write_df(
                writer,
                pd.DataFrame(columns=overview_cols),
                "Shared Lists Overview",
            )

        # Sheet 5: Coverage Matrix
        if not matrix.empty:
            display_matrix = matrix.copy()
            _write_df(writer, display_matrix, "Coverage Matrix")
        else:
            _write_df(
                writer,
                pd.DataFrame(columns=["campaign_name"] + list_names + ["account_level_applies"]),
                "Coverage Matrix",
            )

        # Sheet 6: Campaign-Direct Negatives
        _write_df(writer, camp_neg_df, "Campaign-Direct Negatives")

        # Sheet 7: Ad-Group-Direct Negatives
        _write_df(writer, ag_neg_df, "Ad-Group-Direct Negatives")

        # Sheet 8: Search Term Gaps
        _write_df(writer, search_term_df, "Search Term Gaps")

        # Sheet 9: Recommended Additions
        if research_candidates:
            rec_rows = []
            for c in research_candidates:
                term_lower = c.get("term", "").lower()
                currently_applied = "yes" if term_lower in existing_neg_lower else "no"
                rec_rows.append(
                    {
                        "term": c.get("term", ""),
                        "match_type": c.get("match_type", ""),
                        "recommended_scope": c.get("recommended_scope", ""),
                        "category": c.get("category", ""),
                        "reason": c.get("reason", ""),
                        "evidence_url": c.get("evidence_url", ""),
                        "currently_applied": currently_applied,
                    }
                )
            rec_df = pd.DataFrame(rec_rows)
            rec_df = rec_df.sort_values(
                ["currently_applied", "recommended_scope", "category", "term"]
            )
        else:
            rec_df = pd.DataFrame(
                columns=[
                    "term", "match_type", "recommended_scope", "category",
                    "reason", "evidence_url", "currently_applied",
                ]
            )
            # Add note row
            note_row = pd.DataFrame(
                [{"term": f"No research file found at {research_path_str}"}]
            )
            rec_df = pd.concat([note_row, rec_df], ignore_index=True)
        _write_df(writer, rec_df, "Recommended Additions")

        # Sheet 10: Action Plan
        _write_df(writer, action_df, "Action Plan")

    # Post-process: apply coverage matrix highlights
    if not matrix.empty and list_names:
        _apply_coverage_highlights(out_path, "Coverage Matrix", list_names)

    # Auto-width all other sheets
    wb = load_workbook(str(out_path))
    for sheet_name in wb.sheetnames:
        if sheet_name != "Coverage Matrix":
            _auto_width(wb[sheet_name])
    wb.save(str(out_path))

    file_size_kb = out_path.stat().st_size // 1024
    console.print(
        f"[green]negative-audit:[/green] wrote {out_path} "
        f"({len(wb.sheetnames)} sheets, {file_size_kb} KB)"
    )

    # Build return stats
    uncovered_count = (
        int((search_term_df["covered_by_negative"] == "no").sum())
        if not search_term_df.empty and "covered_by_negative" in search_term_df.columns
        else 0
    )
    gap_campaign_count = 0
    if not matrix.empty and list_names:
        gap_mask = matrix[list_names].apply(lambda row: (row == "GAP").any(), axis=1)
        gap_campaign_count = int(gap_mask.sum())

    return {
        "sheets_written": len(wb.sheetnames),
        "uncovered_search_terms": uncovered_count,
        "coverage_gap_campaigns": gap_campaign_count,
        "research_candidates": len(research_candidates),
        "out_path": str(out_path),
    }
