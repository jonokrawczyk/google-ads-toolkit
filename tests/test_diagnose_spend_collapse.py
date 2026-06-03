"""Tests for diagnose.spend_collapse."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import spend_collapse
from tests._diagnose_seeds import (
    seed_account,
    seed_campaign,
    seed_campaign_daily,
)

CID = "1234567890"
AS_OF = "2026-04-10"


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "ads.db"
    apply_schema(db)
    c = get_connection(db)
    seed_account(c, CID)
    return c


def _date(offset: int) -> str:
    return (date.fromisoformat(AS_OF) + timedelta(days=offset)).isoformat()


def seed_week(conn, campaign_id: str, prior_daily: int, cur_daily: int) -> None:
    """Seed 14 days of spend: 7 prior + 7 current."""
    for i in range(-13, -6):
        seed_campaign_daily(conn, date=_date(i), campaign_id=campaign_id, customer_id=CID, cost_micros=prior_daily)
    for i in range(-6, 1):
        seed_campaign_daily(conn, date=_date(i), campaign_id=campaign_id, customer_id=CID, cost_micros=cur_daily)


def test_spend_collapse_100pct_is_critical(conn) -> None:
    """Example campaign: $500 prior week -> $0 this week = CRITICAL."""
    seed_campaign(conn, campaign_id="MED1", customer_id=CID, name="GOOG | Campaign B")
    seed_week(conn, "MED1", prior_daily=71_428_571, cur_daily=0)
    conn.commit()

    findings = spend_collapse.run(conn, customer_id=CID, as_of=AS_OF)

    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "critical"
    assert f["entity_id"] == "MED1"
    assert "GOOG | Campaign B" in f["summary"]
    assert f["detector"] == "spend_collapse"
    assert f["status"] == "new"


def test_spend_collapse_80pct_is_high(conn) -> None:
    """80% drop should emit HIGH (not CRITICAL)."""
    seed_campaign(conn, campaign_id="C2", customer_id=CID, name="GOOG | Campaign A")
    # prior: $500/day x 7, cur: $100/day x 7 -> 80% drop
    seed_week(conn, "C2", prior_daily=71_428_571, cur_daily=14_285_714)
    conn.commit()

    findings = spend_collapse.run(conn, customer_id=CID, as_of=AS_OF)

    assert len(findings) == 1
    assert findings[0]["severity"] == "high"


def test_spend_collapse_below_threshold_no_finding(conn) -> None:
    """50% drop is below threshold — no finding."""
    seed_campaign(conn, campaign_id="C3", customer_id=CID, name="Brand")
    seed_week(conn, "C3", prior_daily=50_000_000, cur_daily=25_000_000)
    conn.commit()

    findings = spend_collapse.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_spend_collapse_paused_campaign_not_flagged(conn) -> None:
    """PAUSED campaigns are excluded (only ENABLED campaigns trigger the detector)."""
    seed_campaign(conn, campaign_id="P1", customer_id=CID, name="Paused", status="PAUSED")
    seed_week(conn, "P1", prior_daily=71_428_571, cur_daily=0)
    conn.commit()

    findings = spend_collapse.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_spend_collapse_no_prior_spend_no_finding(conn) -> None:
    """Campaign with no prior spend (new campaign) should not trigger."""
    seed_campaign(conn, campaign_id="NEW1", customer_id=CID, name="New Campaign")
    seed_week(conn, "NEW1", prior_daily=0, cur_daily=10_000_000)
    conn.commit()

    findings = spend_collapse.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_spend_collapse_finding_written_to_db(conn) -> None:
    """Finding should be persisted in the findings table."""
    seed_campaign(conn, campaign_id="MED2", customer_id=CID, name="Campaign C")
    seed_week(conn, "MED2", prior_daily=71_428_571, cur_daily=0)
    conn.commit()

    spend_collapse.run(conn, customer_id=CID, as_of=AS_OF)

    row = conn.execute(
        "SELECT * FROM findings WHERE detector = 'spend_collapse' LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row["severity"] == "critical"
    assert row["entity_id"] == "MED2"
