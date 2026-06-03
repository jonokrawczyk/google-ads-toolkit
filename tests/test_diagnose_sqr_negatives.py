"""Tests for diagnose.sqr_negatives."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import sqr_negatives
from tests._diagnose_seeds import (
    seed_account,
    seed_ad_group,
    seed_campaign,
    seed_keyword,
    seed_search_term_daily,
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
    seed_ad_group(c, ad_group_id="AG1", campaign_id="C1", customer_id=CID)
    return c


def _date(offset: int) -> str:
    return (date.fromisoformat(AS_OF) + timedelta(days=offset)).isoformat()


def test_high_impression_zero_conv_low_ctr_flagged(conn) -> None:
    """Term with 100 impressions, 0 conversions, 0% CTR should be flagged."""
    for i in range(-13, 0):
        seed_search_term_daily(
            conn, date=_date(i), ad_group_id="AG1", search_term="free unrelated records",
            campaign_id="C1", customer_id=CID,
            impressions=10, clicks=0, cost_micros=0, conversions=0.0, ctr=0.0
        )
    conn.commit()

    findings = sqr_negatives.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "high"
    assert f["entity_id"] == "C1"
    import json
    action = json.loads(f["recommended_action"])
    assert action["action"] == "add_negatives"
    assert "free unrelated records" in action["params"]["terms"]


def test_existing_negative_excluded(conn) -> None:
    """Terms already in keywords as NEGATIVE should not be re-flagged."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K1", campaign_id="C1",
                 customer_id=CID, text="free unrelated records", match_type="NEGATIVE")
    for i in range(-13, 0):
        seed_search_term_daily(
            conn, date=_date(i), ad_group_id="AG1", search_term="free unrelated records",
            campaign_id="C1", customer_id=CID,
            impressions=10, clicks=0, cost_micros=0, conversions=0.0, ctr=0.0
        )
    conn.commit()

    findings = sqr_negatives.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_term_with_conversions_not_flagged(conn) -> None:
    """Term driving conversions should not be flagged as a negative candidate."""
    for i in range(-13, 0):
        seed_search_term_daily(
            conn, date=_date(i), ad_group_id="AG1", search_term="ai widget software",
            campaign_id="C1", customer_id=CID,
            impressions=10, clicks=2, cost_micros=5_000_000, conversions=1.0, ctr=0.20
        )
    conn.commit()

    findings = sqr_negatives.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
