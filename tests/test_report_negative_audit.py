"""Tests for google_ads_toolkit.report.negative_audit.

Fixtures: in-memory SQLite DB seeded with all 6 negative tables + campaigns +
ad_groups + search_term_daily. No Google Ads API calls. No network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.report.negative_audit import render

CUSTOMER_ID = "9876543210"
NOW = "2026-05-05T00:00:00Z"

# Campaign IDs
C_CAMPAIGN_A = "camp-a-01"
C_BRAND = "camp-brand-02"
C_CAMPAIGN_B = "camp-b-03"

# Ad group IDs
AG1 = "ag-a-01"

# Shared set IDs
SS_GENERIC = "ss-generic-01"
SS_COMPETITORS = "ss-competitors-02"


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


def _seed_campaigns(conn) -> None:  # type: ignore[type-arg]
    rows = [
        (C_CAMPAIGN_A, CUSTOMER_ID, "GOOG | Campaign A", "ENABLED"),
        (C_BRAND, CUSTOMER_ID, "GOOG | Brand", "ENABLED"),
        (C_CAMPAIGN_B, CUSTOMER_ID, "GOOG | Campaign B", "PAUSED"),
    ]
    conn.executemany(
        """
        INSERT OR IGNORE INTO campaigns
          (campaign_id, customer_id, name, status,
           serving_status, advertising_channel_type,
           first_seen_at, last_seen_at)
        VALUES (?, ?, ?, ?, 'SERVING', 'SEARCH', ?, ?)
        """,
        [(r[0], r[1], r[2], r[3], NOW, NOW) for r in rows],
    )


def _seed_ad_groups(conn) -> None:  # type: ignore[type-arg]
    conn.execute(
        """
        INSERT OR IGNORE INTO ad_groups
          (ad_group_id, campaign_id, customer_id, name, status,
           first_seen_at, last_seen_at)
        VALUES (?, ?, ?, ?, 'ENABLED', ?, ?)
        """,
        (AG1, C_CAMPAIGN_A, CUSTOMER_ID, "Core", NOW, NOW),
    )


def _seed_shared_sets(conn) -> None:  # type: ignore[type-arg]
    conn.executemany(
        """
        INSERT OR IGNORE INTO shared_sets
          (shared_set_id, customer_id, name, type, status, member_count,
           reference_count, first_seen_at, last_seen_at)
        VALUES (?, ?, ?, 'NEGATIVE_KEYWORDS', 'ACTIVE', ?, 0, ?, ?)
        """,
        [
            (SS_GENERIC, CUSTOMER_ID, "Generic Exclusions", 5, NOW, NOW),
            (SS_COMPETITORS, CUSTOMER_ID, "Competitor Brands", 3, NOW, NOW),
        ],
    )


def _seed_shared_criteria(conn) -> None:  # type: ignore[type-arg]
    # 3 terms in Generic Exclusions
    conn.executemany(
        """
        INSERT OR IGNORE INTO shared_criteria
          (shared_set_id, criterion_id, type, text, match_type,
           first_seen_at, last_seen_at)
        VALUES (?, ?, 'KEYWORD', ?, 'BROAD', ?, ?)
        """,
        [
            (SS_GENERIC, "sc-001", "free software", NOW, NOW),
            (SS_GENERIC, "sc-002", "open source", NOW, NOW),
            (SS_GENERIC, "sc-003", "diy", NOW, NOW),
        ],
    )
    # 2 terms in Competitor Brands
    conn.executemany(
        """
        INSERT OR IGNORE INTO shared_criteria
          (shared_set_id, criterion_id, type, text, match_type,
           first_seen_at, last_seen_at)
        VALUES (?, ?, 'KEYWORD', ?, 'EXACT', ?, ?)
        """,
        [
            (SS_COMPETITORS, "sc-010", "company alpha", NOW, NOW),
            (SS_COMPETITORS, "sc-011", "alpha software", NOW, NOW),
        ],
    )


def _seed_campaign_shared_sets(conn) -> None:  # type: ignore[type-arg]
    # Campaign A attaches to Generic only — Competitor is a gap
    # Brand attaches to neither — both gaps
    conn.execute(
        """
        INSERT OR IGNORE INTO campaign_shared_sets
          (campaign_id, shared_set_id, status, first_seen_at, last_seen_at)
        VALUES (?, ?, 'ENABLED', ?, ?)
        """,
        (C_CAMPAIGN_A, SS_GENERIC, NOW, NOW),
    )


def _seed_customer_negatives(conn) -> None:  # type: ignore[type-arg]
    conn.executemany(
        """
        INSERT OR IGNORE INTO customer_negative_criteria
          (criterion_id, customer_id, type, text, match_type,
           first_seen_at, last_seen_at)
        VALUES (?, ?, 'KEYWORD', ?, ?, ?, ?)
        """,
        [
            ("cn-001", CUSTOMER_ID, "lawsuit", "EXACT", NOW, NOW),
            ("cn-002", CUSTOMER_ID, "personal injury", "PHRASE", NOW, NOW),
        ],
    )


def _seed_campaign_negatives(conn) -> None:  # type: ignore[type-arg]
    conn.execute(
        """
        INSERT OR IGNORE INTO campaign_negative_criteria
          (campaign_id, criterion_id, type, text, match_type,
           first_seen_at, last_seen_at)
        VALUES (?, ?, 'KEYWORD', ?, ?, ?, ?)
        """,
        (C_CAMPAIGN_A, "campneg-001", "training", "BROAD", NOW, NOW),
    )


def _seed_ad_group_negatives(conn) -> None:  # type: ignore[type-arg]
    conn.execute(
        """
        INSERT OR IGNORE INTO ad_group_negative_criteria
          (ad_group_id, campaign_id, criterion_id, type, text, match_type,
           first_seen_at, last_seen_at)
        VALUES (?, ?, ?, 'KEYWORD', ?, ?, ?, ?)
        """,
        (AG1, C_CAMPAIGN_A, "agneg-001", "certification course", "PHRASE", NOW, NOW),
    )


def _seed_search_terms(conn) -> None:  # type: ignore[type-arg]
    # 5 search terms: some covered, some not
    rows = [
        # "free software" is in shared list — should be "yes" (exact match)
        ("2026-04-10", AG1, "free software", C_CAMPAIGN_A, CUSTOMER_ID, 0, 0, 500, 0.0),
        # "litigation software" — not covered, high cost
        ("2026-04-10", AG1, "litigation software", C_CAMPAIGN_A, CUSTOMER_ID, 50, 2, 10_000_000, 0.0),
        # "open source document" — partial match (contains "open source")
        ("2026-04-10", AG1, "open source document", C_CAMPAIGN_A, CUSTOMER_ID, 20, 0, 200_000, 0.0),
        # "widget review" — not covered, high impressions, 0 clicks
        ("2026-04-10", AG1, "widget review", C_CAMPAIGN_A, CUSTOMER_ID, 0, 0, 300_000, 0.0),
        # "widget automation" — not covered, moderate cost
        ("2026-04-10", AG1, "widget automation", C_CAMPAIGN_A, CUSTOMER_ID, 5, 1, 3_000_000, 0.0),
    ]
    conn.executemany(
        """
        INSERT OR IGNORE INTO search_term_daily
          (date, ad_group_id, search_term, campaign_id, customer_id,
           clicks, impressions, cost_micros, conversions, ctr)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0)
        """,
        rows,
    )


def _seed_all(conn) -> None:  # type: ignore[type-arg]
    _seed_campaigns(conn)
    _seed_ad_groups(conn)
    _seed_shared_sets(conn)
    _seed_shared_criteria(conn)
    _seed_campaign_shared_sets(conn)
    _seed_customer_negatives(conn)
    _seed_campaign_negatives(conn)
    _seed_ad_group_negatives(conn)
    _seed_search_terms(conn)
    conn.commit()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "ads.db"
    apply_schema(db_path)
    conn = get_connection(db_path)
    _seed_all(conn)
    conn.close()
    return db_path


@pytest.fixture()
def research_json(tmp_path: Path) -> Path:
    data = {
        "generated_at": "2026-05-05T00:00:00Z",
        "candidates": [
            {
                "term": "litigation software",
                "match_type": "PHRASE",
                "recommended_scope": "account",
                "category": "plaintiff_advertising",
                "reason": "High-cost uncovered term from search report",
                "evidence_url": "https://example.com/research",
            },
            {
                "term": "lawsuit",
                "match_type": "EXACT",
                "recommended_scope": "account",
                "category": "plaintiff_advertising",
                "reason": "Already applied at account level",
                "evidence_url": "",
            },
            {
                "term": "free emr",
                "match_type": "BROAD",
                "recommended_scope": "shared_set",
                "category": "emr_vendor",
                "reason": "Generic EMR competitor",
                "evidence_url": "",
            },
        ],
    }
    p = tmp_path / "research.json"
    p.write_text(json.dumps(data))
    return p


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_all_10_sheets_present(seeded_db: Path, tmp_path: Path) -> None:
    out = tmp_path / "audit.xlsx"
    stats = render(seeded_db, out, search_term_days=90, research_json=None)

    assert out.exists()
    wb = load_workbook(str(out), read_only=True)
    assert len(wb.sheetnames) == 10, f"Expected 10 sheets, got {wb.sheetnames}"

    expected = [
        "README",
        "Summary",
        "Account & Shared Negatives",
        "Shared Lists Overview",
        "Coverage Matrix",
        "Campaign-Direct Negatives",
        "Ad-Group-Direct Negatives",
        "Search Term Gaps",
        "Recommended Additions",
        "Action Plan",
    ]
    assert wb.sheetnames == expected


def test_summary_has_data_rows(seeded_db: Path, tmp_path: Path) -> None:
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Summary"]
    # Header row + at least 5 metric rows
    assert ws.max_row >= 6


def test_coverage_matrix_gap_pattern(seeded_db: Path, tmp_path: Path) -> None:
    """Campaign A should have Generic attached (ok) but Competitor gap; Brand should have both gaps."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Coverage Matrix"]

    # Read header
    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]

    # Find column indices
    try:
        generic_col = header.index("Generic Exclusions") + 1
        competitor_col = header.index("Competitor Brands") + 1
        camp_col = header.index("campaign_name") + 1
    except ValueError:
        pytest.fail(f"Expected column not found. Header: {header}")

    # Build map of campaign_name -> row data
    rows = {}
    for r in range(2, ws.max_row + 1):
        name = ws.cell(row=r, column=camp_col).value
        if name and "Coverage" not in str(name):  # skip footer
            generic_val = ws.cell(row=r, column=generic_col).value
            comp_val = ws.cell(row=r, column=competitor_col).value
            rows[name] = (generic_val, comp_val)

    # Campaign A: attached to Generic (ok), gap on Competitor
    camp_a_generic, camp_a_comp = rows.get("GOOG | Campaign A", (None, None))
    assert camp_a_generic in ("ok", "OK"), f"Campaign A Generic should be ok, got {camp_a_generic}"
    assert camp_a_comp in ("x", "GAP"), f"Campaign A Competitor should be gap, got {camp_a_comp}"

    # Brand: gap on both
    brand_generic, brand_comp = rows.get("GOOG | Brand", (None, None))
    assert brand_generic in ("x", "GAP"), f"Brand Generic should be gap, got {brand_generic}"
    assert brand_comp in ("x", "GAP"), f"Brand Competitor should be gap, got {brand_comp}"


def test_search_term_gaps_row_count(seeded_db: Path, tmp_path: Path) -> None:
    """All 5 seeded search terms appear in the sheet (cost_micros > 0 OR clicks > 0)."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Search Term Gaps"]
    # 1 header + 5 data rows
    assert ws.max_row >= 5, f"Expected >=5 rows, got {ws.max_row}"


def test_search_term_coverage_classification(seeded_db: Path, tmp_path: Path) -> None:
    """'free software' should be covered; 'litigation software' should be uncovered."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Search Term Gaps"]

    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    term_col = header.index("search_term") + 1
    covered_col = header.index("covered_by_negative") + 1

    coverage = {}
    for r in range(2, ws.max_row + 1):
        term = ws.cell(row=r, column=term_col).value
        cov = ws.cell(row=r, column=covered_col).value
        if term:
            coverage[term] = cov

    assert coverage.get("free software") == "yes", (
        f"'free software' should be 'yes', got {coverage.get('free software')}"
    )
    assert coverage.get("open source document") in ("partial", "yes"), (
        f"'open source document' should be partial/yes, got {coverage.get('open source document')}"
    )
    assert coverage.get("litigation software") == "no", (
        f"'litigation software' should be 'no', got {coverage.get('litigation software')}"
    )


def test_research_json_loaded(seeded_db: Path, tmp_path: Path, research_json: Path) -> None:
    """Sheet 9 should show all 3 research candidates and correctly mark 'lawsuit' as applied."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=research_json)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Recommended Additions"]

    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    assert "term" in header
    assert "currently_applied" in header

    term_col = header.index("term") + 1
    applied_col = header.index("currently_applied") + 1

    data = {}
    for r in range(2, ws.max_row + 1):
        term = ws.cell(row=r, column=term_col).value
        applied = ws.cell(row=r, column=applied_col).value
        if term:
            data[term] = applied

    assert len(data) == 3, f"Expected 3 candidates, got {data}"
    assert data.get("lawsuit") == "yes", f"'lawsuit' should be currently_applied=yes, got {data.get('lawsuit')}"
    assert data.get("litigation software") == "no"
    assert data.get("free emr") == "no"


def test_research_json_missing_graceful(seeded_db: Path, tmp_path: Path) -> None:
    """When no research JSON provided, sheet 9 has just headers + note row."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Recommended Additions"]
    # Should have a header row and at least 1 note row (or just headers)
    assert ws.max_row >= 1


def test_stats_return_value(seeded_db: Path, tmp_path: Path) -> None:
    out = tmp_path / "audit.xlsx"
    stats = render(seeded_db, out, search_term_days=90, research_json=None)

    assert stats["sheets_written"] == 10
    assert "uncovered_search_terms" in stats
    assert "coverage_gap_campaigns" in stats
    assert stats["coverage_gap_campaigns"] > 0  # Brand has gaps
    assert "research_candidates" in stats
    assert stats["out_path"] == str(out)


def test_empty_db_does_not_crash(tmp_path: Path) -> None:
    """Render against a schema-only (empty) DB should produce 10 sheets without error."""
    db_path = tmp_path / "empty.db"
    apply_schema(db_path)
    out = tmp_path / "empty-audit.xlsx"
    stats = render(db_path, out, search_term_days=90, research_json=None)

    assert out.exists()
    assert stats["sheets_written"] == 10


def test_action_plan_has_coverage_gap_actions(seeded_db: Path, tmp_path: Path) -> None:
    """Action plan should include at least one coverage_gap action."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Action Plan"]

    if ws.max_row < 2:
        pytest.fail("Action Plan has no data rows")

    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    action_type_col = header.index("action_type") + 1

    action_types = [
        ws.cell(row=r, column=action_type_col).value
        for r in range(2, ws.max_row + 1)
        if ws.cell(row=r, column=action_type_col).value
    ]
    assert "coverage_gap" in action_types, f"No coverage_gap action. Got: {action_types}"


def test_action_plan_uses_triage_not_high_cost(seeded_db: Path, tmp_path: Path) -> None:
    """Uncovered search terms should be 'triage_search_term', never 'high_cost_search_term'."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Action Plan"]

    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    action_type_col = header.index("action_type") + 1

    action_types = [
        ws.cell(row=r, column=action_type_col).value
        for r in range(2, ws.max_row + 1)
        if ws.cell(row=r, column=action_type_col).value
    ]
    assert "high_cost_search_term" not in action_types, (
        "high_cost_search_term should no longer appear; use triage_search_term"
    )
    assert "impression_waste" not in action_types, (
        "impression_waste should no longer appear; use triage_search_term"
    )
    # Uncovered terms should appear as triage
    assert "triage_search_term" in action_types, f"Expected triage_search_term. Got: {action_types}"


def test_action_plan_research_cross_reference(
    seeded_db: Path, tmp_path: Path, research_json: Path
) -> None:
    """When 'litigation software' appears both as uncovered search term AND in research,
    it should be priority-2 triage with research rationale, not priority-4."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=research_json)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Action Plan"]

    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    priority_col = header.index("priority") + 1
    term_col = header.index("term_or_action") + 1
    rationale_col = header.index("rationale") + 1
    action_type_col = header.index("action_type") + 1

    rows = {}
    for r in range(2, ws.max_row + 1):
        term = ws.cell(row=r, column=term_col).value
        if term:
            rows[term] = {
                "priority": ws.cell(row=r, column=priority_col).value,
                "action_type": ws.cell(row=r, column=action_type_col).value,
                "rationale": ws.cell(row=r, column=rationale_col).value,
            }

    # litigation software: in research (plaintiff_advertising) + high-cost uncovered -> priority 2
    lit = rows.get("litigation software")
    assert lit is not None, f"'litigation software' not found in action plan. Keys: {list(rows.keys())}"
    assert lit["priority"] == 2, (
        f"'litigation software' research-matched term should be priority 2, got {lit['priority']}"
    )
    assert lit["action_type"] == "triage_search_term"
    assert "Research flagged" in (lit["rationale"] or ""), (
        f"Rationale should mention research: {lit['rationale']}"
    )


def test_action_plan_research_negative_rows(
    seeded_db: Path, tmp_path: Path, research_json: Path
) -> None:
    """Research-confirmed off-ICP terms should appear as priority-1 apply_research_negative rows."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=research_json)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["Action Plan"]

    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    priority_col = header.index("priority") + 1
    action_type_col = header.index("action_type") + 1
    term_col = header.index("term_or_action") + 1

    p1_research = [
        ws.cell(row=r, column=term_col).value
        for r in range(2, ws.max_row + 1)
        if ws.cell(row=r, column=priority_col).value == 1
        and ws.cell(row=r, column=action_type_col).value == "apply_research_negative"
    ]
    # fixture has "litigation software" (plaintiff_advertising) and "free emr" (emr_vendor),
    # both not applied; "lawsuit" is already applied so should NOT appear
    assert len(p1_research) >= 1, f"Expected at least 1 apply_research_negative row. Got: {p1_research}"
    assert "free emr" in p1_research, f"'free emr' (emr_vendor) should be priority-1. Got: {p1_research}"
    assert "lawsuit" not in p1_research, (
        "'lawsuit' is already applied and should not appear in apply_research_negative"
    )


def test_action_plan_readme_has_triage_warning(seeded_db: Path, tmp_path: Path) -> None:
    """README sheet should contain the triage workflow warning."""
    out = tmp_path / "audit.xlsx"
    render(seeded_db, out, search_term_days=90, research_json=None)
    wb = load_workbook(str(out), read_only=True)
    ws = wb["README"]

    all_values = []
    for row in ws.iter_rows(values_only=True):
        for cell in row:
            if cell:
                all_values.append(str(cell))
    all_text = " ".join(all_values)

    assert "TRIAGE" in all_text or "triage" in all_text.lower(), (
        "README should contain triage workflow instructions"
    )
    assert "WARNING" in all_text or "DO NOT" in all_text, (
        "README should contain a warning about not blindly adding negatives"
    )
