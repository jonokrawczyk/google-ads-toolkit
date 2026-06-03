"""Tests for diagnose.budget_limited."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import budget_limited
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


def test_bof_budget_limited_is_high(conn) -> None:
    """BOF campaign with > 20% budget-lost IS should be HIGH."""
    seed_campaign(conn, campaign_id="BOF1", customer_id=CID, name="GOOG | Campaign A | BOF")
    for i in range(-6, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="BOF1", customer_id=CID,
            search_budget_lost_impression_share=0.35,
        )
    conn.commit()

    findings = budget_limited.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "high"


def test_non_bof_budget_limited_is_medium(conn) -> None:
    """Non-BOF campaign should be MEDIUM."""
    seed_campaign(conn, campaign_id="BR1", customer_id=CID, name="GOOG | Brand | W1")
    for i in range(-6, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="BR1", customer_id=CID,
            search_budget_lost_impression_share=0.30,
        )
    conn.commit()

    findings = budget_limited.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"


def test_below_threshold_no_finding(conn) -> None:
    """Campaign with 10% budget-lost IS should not trigger."""
    seed_campaign(conn, campaign_id="C3", customer_id=CID, name="GOOG | Campaign A")
    for i in range(-6, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C3", customer_id=CID,
            search_budget_lost_impression_share=0.10,
        )
    conn.commit()

    findings = budget_limited.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
