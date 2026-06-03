"""Tests for diagnose.ad_strength."""

from __future__ import annotations

from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import ad_strength
from tests._diagnose_seeds import (
    seed_account,
    seed_ad,
    seed_ad_group,
    seed_campaign,
)

CID = "1234567890"


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "ads.db"
    apply_schema(db)
    c = get_connection(db)
    seed_account(c, CID)
    seed_campaign(c, campaign_id="C1", customer_id=CID, name="Campaign A")
    seed_ad_group(c, ad_group_id="AG1", campaign_id="C1", customer_id=CID, status="ENABLED")
    return c


def test_poor_rsa_is_medium(conn) -> None:
    seed_ad(conn, ad_group_id="AG1", ad_id="AD1", campaign_id="C1",
            customer_id=CID, ad_strength="POOR", status="ENABLED")
    conn.commit()

    findings = ad_strength.run(conn, customer_id=CID)
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"
    assert findings[0]["entity_type"] == "ad"


def test_average_rsa_is_medium(conn) -> None:
    seed_ad(conn, ad_group_id="AG1", ad_id="AD2", campaign_id="C1",
            customer_id=CID, ad_strength="AVERAGE", status="ENABLED")
    conn.commit()

    findings = ad_strength.run(conn, customer_id=CID)
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"


def test_excellent_rsa_no_finding(conn) -> None:
    seed_ad(conn, ad_group_id="AG1", ad_id="AD3", campaign_id="C1",
            customer_id=CID, ad_strength="EXCELLENT", status="ENABLED")
    conn.commit()

    findings = ad_strength.run(conn, customer_id=CID)
    assert findings == []


def test_paused_ad_not_flagged(conn) -> None:
    seed_ad(conn, ad_group_id="AG1", ad_id="AD4", campaign_id="C1",
            customer_id=CID, ad_strength="POOR", status="PAUSED")
    conn.commit()

    findings = ad_strength.run(conn, customer_id=CID)
    assert findings == []
