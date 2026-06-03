"""Tests for diagnose.sqr_winners."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import sqr_winners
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


def test_converting_term_not_in_keywords_flagged(conn) -> None:
    """Converting search term not in keyword list should produce a finding."""
    for i in range(-13, 0):
        seed_search_term_daily(
            conn, date=_date(i), ad_group_id="AG1", search_term="ai widget automation software",
            campaign_id="C1", customer_id=CID,
            impressions=20, clicks=3, cost_micros=10_000_000, conversions=1.0, ctr=0.15
        )
    conn.commit()

    findings = sqr_winners.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    f = findings[0]
    assert f["entity_id"] == "C1"
    import json
    action = json.loads(f["recommended_action"])
    assert action["action"] == "add_keywords"
    assert "ai widget automation software" in action["params"]["terms"]
    assert action["params"]["match_type"] == "PHRASE"


def test_term_already_a_keyword_not_flagged(conn) -> None:
    """A search term that is already a keyword should not be flagged."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K1", campaign_id="C1",
                 customer_id=CID, text="ai widget automation software", match_type="PHRASE")
    for i in range(-13, 0):
        seed_search_term_daily(
            conn, date=_date(i), ad_group_id="AG1", search_term="ai widget automation software",
            campaign_id="C1", customer_id=CID,
            impressions=20, clicks=3, cost_micros=10_000_000, conversions=1.0, ctr=0.15
        )
    conn.commit()

    findings = sqr_winners.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_zero_conversion_term_not_flagged(conn) -> None:
    """Term with no conversions is not a winner."""
    for i in range(-13, 0):
        seed_search_term_daily(
            conn, date=_date(i), ad_group_id="AG1", search_term="cheap unrelated software",
            campaign_id="C1", customer_id=CID,
            impressions=50, clicks=2, cost_micros=2_000_000, conversions=0.0, ctr=0.04
        )
    conn.commit()

    findings = sqr_winners.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []
