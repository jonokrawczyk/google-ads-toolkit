"""Tests for diagnose.quality_score."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import quality_score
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
    seed_campaign(c, campaign_id="C1", customer_id=CID, name="Campaign A")
    seed_ad_group(c, ad_group_id="AG1", campaign_id="C1", customer_id=CID)
    return c


def _date(offset: int) -> str:
    return (date.fromisoformat(AS_OF) + timedelta(days=offset)).isoformat()


def test_low_qs_head_term_is_high(conn) -> None:
    """Head term (>100 impressions) with QS < 5 should be HIGH."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K1", campaign_id="C1",
                 customer_id=CID, text="widget automation software")
    for i in range(-10, 0):
        seed_keyword_daily(conn, date=_date(i), ad_group_id="AG1", criterion_id="K1",
                           campaign_id="C1", customer_id=CID,
                           impressions=20, historical_quality_score=4)
    conn.commit()

    findings = quality_score.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "high"
    assert findings[0]["entity_type"] == "keyword"


def test_low_qs_low_impression_is_medium(conn) -> None:
    """Low-impression keyword with low QS should be MEDIUM."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K2", campaign_id="C1",
                 customer_id=CID, text="niche term")
    for i in range(-5, 0):
        seed_keyword_daily(conn, date=_date(i), ad_group_id="AG1", criterion_id="K2",
                           campaign_id="C1", customer_id=CID,
                           impressions=5, historical_quality_score=3)
    conn.commit()

    findings = quality_score.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"


def test_qs_drop_triggers_finding(conn) -> None:
    """QS drop of 2+ points should trigger a finding."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K3", campaign_id="C1",
                 customer_id=CID, text="widget review")
    # First half at QS 8, second half at QS 5 (drop = 3)
    for i in range(-30, -15):
        seed_keyword_daily(conn, date=_date(i), ad_group_id="AG1", criterion_id="K3",
                           campaign_id="C1", customer_id=CID,
                           impressions=10, historical_quality_score=8)
    for i in range(-15, 0):
        seed_keyword_daily(conn, date=_date(i), ad_group_id="AG1", criterion_id="K3",
                           campaign_id="C1", customer_id=CID,
                           impressions=10, historical_quality_score=5)
    conn.commit()

    findings = quality_score.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) >= 1


def test_good_qs_no_finding(conn) -> None:
    """Stable high QS should produce no findings."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K4", campaign_id="C1",
                 customer_id=CID, text="good keyword")
    for i in range(-10, 0):
        seed_keyword_daily(conn, date=_date(i), ad_group_id="AG1", criterion_id="K4",
                           campaign_id="C1", customer_id=CID,
                           impressions=20, historical_quality_score=8)
    conn.commit()

    findings = quality_score.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
