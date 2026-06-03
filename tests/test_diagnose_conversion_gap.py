"""Tests for diagnose.conversion_gap."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import conversion_gap
from tests._diagnose_seeds import (
    seed_account,
    seed_campaign,
    seed_campaign_daily,
    seed_conversion_action,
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


def test_spend_zero_convs_healthy_tracking_is_critical(conn) -> None:
    """Campaign spending $500 in 48h with 0 conversions and healthy tracking."""
    seed_campaign(conn, campaign_id="C1", customer_id=CID, name="GOOG | Campaign A")
    # Seed healthy conversion action with recent last_conversion_date
    seed_conversion_action(
        conn, conversion_action_id="CA1", customer_id=CID,
        status="ENABLED", last_conversion_date=_date(-1)
    )
    # Seed 2 days of spend with zero conversions
    for i in range(-1, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            cost_micros=250_000_000, conversions=0.0
        )
    conn.commit()

    findings = conversion_gap.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "critical"
    assert findings[0]["entity_id"] == "C1"


def test_spend_with_conversions_no_finding(conn) -> None:
    """Campaign with conversions should not trigger."""
    seed_campaign(conn, campaign_id="C2", customer_id=CID, name="Brand")
    seed_conversion_action(
        conn, conversion_action_id="CA2", customer_id=CID,
        status="ENABLED", last_conversion_date=_date(-1)
    )
    for i in range(-1, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C2", customer_id=CID,
            cost_micros=250_000_000, conversions=2.0
        )
    conn.commit()

    findings = conversion_gap.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_stale_tracking_no_finding(conn) -> None:
    """When all conversion actions are stale, no finding is emitted."""
    seed_campaign(conn, campaign_id="C3", customer_id=CID, name="Campaign A")
    seed_conversion_action(
        conn, conversion_action_id="CA3", customer_id=CID,
        status="ENABLED", last_conversion_date="2026-01-01"  # very old
    )
    for i in range(-1, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C3", customer_id=CID,
            cost_micros=250_000_000, conversions=0.0
        )
    conn.commit()

    findings = conversion_gap.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_below_spend_threshold_no_finding(conn) -> None:
    """Campaign spending only $10 should not trigger."""
    seed_campaign(conn, campaign_id="C4", customer_id=CID, name="Low Spend")
    seed_conversion_action(
        conn, conversion_action_id="CA4", customer_id=CID,
        status="ENABLED", last_conversion_date=_date(-1)
    )
    for i in range(-1, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C4", customer_id=CID,
            cost_micros=5_000_000, conversions=0.0
        )
    conn.commit()

    findings = conversion_gap.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
