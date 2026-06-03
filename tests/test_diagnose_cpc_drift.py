"""Tests for diagnose.cpc_drift."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import cpc_drift
from tests._diagnose_seeds import (
    seed_account,
    seed_ad_group,
    seed_campaign,
    seed_keyword,
    seed_keyword_daily,
)

CID = "1234567890"
AS_OF = "2026-04-10"


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "ads.db"
    apply_schema(db)
    c = get_connection(db)
    seed_account(c, CID)
    seed_campaign(c, campaign_id="C1", customer_id=CID, name="GOOG | Campaign A | BOF")
    seed_ad_group(c, ad_group_id="AG1", campaign_id="C1", customer_id=CID)
    seed_keyword(conn=c, ad_group_id="AG1", criterion_id="K1", campaign_id="C1",
                 customer_id=CID, text="widget automation software")
    return c


def _date(offset: int) -> str:
    return (date.fromisoformat(AS_OF) + timedelta(days=offset)).isoformat()


def test_cpc_above_ceiling_is_high(conn) -> None:
    """$18 avg CPC exceeds $15 ceiling — should be HIGH."""
    for i in range(-6, 1):
        seed_keyword_daily(
            conn, date=_date(i), ad_group_id="AG1", criterion_id="K1",
            campaign_id="C1", customer_id=CID,
            clicks=5, cost_micros=90_000_000  # $18 avg
        )
    conn.commit()

    findings = cpc_drift.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "high"


def test_cpc_below_ceiling_no_finding(conn) -> None:
    """$10 avg CPC is under $15 ceiling — no finding."""
    for i in range(-6, 1):
        seed_keyword_daily(
            conn, date=_date(i), ad_group_id="AG1", criterion_id="K1",
            campaign_id="C1", customer_id=CID,
            clicks=5, cost_micros=50_000_000  # $10 avg
        )
    conn.commit()

    findings = cpc_drift.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_below_min_clicks_no_finding(conn) -> None:
    """Only 1 click — below min_clicks threshold — no finding."""
    seed_keyword_daily(
        conn, date=_date(0), ad_group_id="AG1", criterion_id="K1",
        campaign_id="C1", customer_id=CID,
        clicks=1, cost_micros=20_000_000
    )
    conn.commit()

    findings = cpc_drift.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
