"""Tests for diagnose.auction_loss."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import auction_loss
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
    seed_campaign(c, campaign_id="C1", customer_id=CID, name="GOOG | Campaign A")
    return c


def _date(offset: int) -> str:
    return (date.fromisoformat(AS_OF) + timedelta(days=offset)).isoformat()


def test_is_decline_triggers_medium(conn) -> None:
    """IS drop from 0.5 baseline to 0.3 recent (40% decline) should be MEDIUM."""
    # Baseline: days -28 to -8 (21 days), IS = 0.5
    for i in range(-27, -7):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            search_impression_share=0.50
        )
    # Recent: last 7 days, IS = 0.3 (40% drop)
    for i in range(-6, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            search_impression_share=0.30
        )
    conn.commit()

    findings = auction_loss.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"


def test_small_decline_no_finding(conn) -> None:
    """IS drop from 0.5 to 0.46 (8% decline) is below threshold."""
    for i in range(-27, -7):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            search_impression_share=0.50
        )
    for i in range(-6, 1):
        seed_campaign_daily(
            conn, date=_date(i), campaign_id="C1", customer_id=CID,
            search_impression_share=0.46
        )
    conn.commit()

    findings = auction_loss.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
