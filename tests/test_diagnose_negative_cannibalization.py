"""Tests for diagnose.negative_cannibalization."""

from __future__ import annotations

from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import negative_cannibalization
from tests._diagnose_seeds import (
    seed_account,
    seed_ad_group,
    seed_campaign,
    seed_campaign_shared_set,
    seed_keyword,
    seed_shared_criterion,
    seed_shared_set,
)

CID = "1234567890"


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "ads.db"
    apply_schema(db)
    c = get_connection(db)
    seed_account(c, CID)
    seed_campaign(c, campaign_id="C1", customer_id=CID, name="GOOG | Campaign A")
    seed_ad_group(c, ad_group_id="AG1", campaign_id="C1", customer_id=CID)
    return c


def test_keyword_in_shared_negative_is_high(conn) -> None:
    """Keyword that also appears in a shared negative list should be HIGH."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K1", campaign_id="C1",
                 customer_id=CID, text="widget review", match_type="PHRASE")
    seed_shared_set(conn, shared_set_id="SS1", customer_id=CID, name="Global Negatives")
    seed_shared_criterion(conn, shared_set_id="SS1", criterion_id="SC1",
                          text="widget review", match_type="EXACT")
    seed_campaign_shared_set(conn, campaign_id="C1", shared_set_id="SS1")
    conn.commit()

    findings = negative_cannibalization.run(conn, customer_id=CID)
    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "high"
    assert f["entity_type"] == "keyword"
    assert "widget review" in f["summary"]


def test_keyword_not_in_negative_no_finding(conn) -> None:
    """Keyword not in any shared negative should produce no finding."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K2", campaign_id="C1",
                 customer_id=CID, text="widget automation", match_type="EXACT")
    seed_shared_set(conn, shared_set_id="SS2", customer_id=CID, name="Global Negatives")
    seed_shared_criterion(conn, shared_set_id="SS2", criterion_id="SC2",
                          text="free software", match_type="EXACT")
    seed_campaign_shared_set(conn, campaign_id="C1", shared_set_id="SS2")
    conn.commit()

    findings = negative_cannibalization.run(conn, customer_id=CID)
    assert findings == []


def test_no_shared_set_attached_no_finding(conn) -> None:
    """Campaign with no shared set attached should produce no finding."""
    seed_keyword(conn, ad_group_id="AG1", criterion_id="K3", campaign_id="C1",
                 customer_id=CID, text="widget software", match_type="EXACT")
    conn.commit()

    findings = negative_cannibalization.run(conn, customer_id=CID)
    assert findings == []
