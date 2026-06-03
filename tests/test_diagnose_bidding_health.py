"""Tests for diagnose.bidding_health."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import bidding_health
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


def test_cpa_overshoot_is_high(conn) -> None:
    """Actual CPA 2x target should produce HIGH finding."""
    seed_campaign(
        conn, campaign_id="C1", customer_id=CID,
        name="Campaign A tCPA", bidding_strategy_type="TARGET_CPA",
        target_cpa_micros=50_000_000  # $50 target
    )
    # Seed 7 days: $200/day, 2 conversions/day -> actual CPA $100 (2x target)
    for i in range(-6, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            cost_micros=200_000_000, conversions=2.0
        )
    conn.commit()

    findings = bidding_health.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "high"


def test_within_threshold_no_finding(conn) -> None:
    """Actual CPA 10% above target is within 50% tolerance."""
    seed_campaign(
        conn, campaign_id="C2", customer_id=CID,
        name="Campaign A tCPA OK", bidding_strategy_type="TARGET_CPA",
        target_cpa_micros=50_000_000  # $50 target
    )
    for i in range(-6, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C2", customer_id=CID,
            cost_micros=110_000_000, conversions=2.0  # $55 CPA, 10% above
        )
    conn.commit()

    findings = bidding_health.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_missing_target_cpa_emits_info(conn) -> None:
    """tCPA campaign with no target_cpa_micros should emit INFO schema gap."""
    seed_campaign(
        conn, campaign_id="C3", customer_id=CID,
        name="Campaign A tCPA no target", bidding_strategy_type="TARGET_CPA",
        target_cpa_micros=None
    )
    conn.commit()

    findings = bidding_health.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "info"
    assert "target_cpa_micros" in findings[0]["summary"].lower() or "target" in findings[0]["summary"].lower()
