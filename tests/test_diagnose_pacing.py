"""Tests for diagnose.pacing."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import pacing
from tests._diagnose_seeds import (
    seed_account,
    seed_campaign,
    seed_campaign_budget,
    seed_campaign_daily,
)

CID = "1234567890"
# Use day 10 of the month so we have enough days elapsed
AS_OF = "2026-04-10"


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "ads.db"
    apply_schema(db)
    c = get_connection(db)
    seed_account(c, CID)
    seed_campaign_budget(c, budget_id="B1", customer_id=CID, amount_micros=100_000_000)  # $100/day
    seed_campaign(c, campaign_id="C1", customer_id=CID, name="GOOG | Campaign A", budget_id="B1")
    return c


def _date(offset: int) -> str:
    return (date.fromisoformat(AS_OF) + timedelta(days=offset)).isoformat()


def test_overpacing_is_high(conn) -> None:
    """MTD spend 1.5x expected should be HIGH."""
    # Day 10, $100/day budget -> expected = $1,000
    # Seed $1,500 total spend across 10 days
    for i in range(-9, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            cost_micros=150_000_000  # $150/day
        )
    conn.commit()

    findings = pacing.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "high"
    import json
    details = json.loads(f["details"])
    assert details["direction"] == "overpacing"


def test_underpacing_is_medium(conn) -> None:
    """MTD spend 0.5x expected should be MEDIUM."""
    for i in range(-9, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            cost_micros=50_000_000  # $50/day = 50% of $100 expected
        )
    conn.commit()

    findings = pacing.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "medium"
    import json
    details = json.loads(f["details"])
    assert details["direction"] == "underpacing"


def test_on_pace_no_finding(conn) -> None:
    """MTD spend exactly on budget should not trigger."""
    for i in range(-9, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            cost_micros=100_000_000  # exactly $100/day
        )
    conn.commit()

    findings = pacing.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
