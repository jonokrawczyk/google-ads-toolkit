"""Tests for diagnose.disapprovals."""

from __future__ import annotations

from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import disapprovals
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
    seed_campaign(c, campaign_id="C1", customer_id=CID, name="GOOG | Campaign A")
    seed_ad_group(c, ad_group_id="AG1", campaign_id="C1", customer_id=CID, status="ENABLED")
    return c


def test_disapproved_ad_in_enabled_campaign_is_critical(conn) -> None:
    seed_ad(conn, ad_group_id="AG1", ad_id="AD1", campaign_id="C1",
            customer_id=CID, approval_status="DISAPPROVED",
            policy_topics='[{"topic": "SEXUAL_CONTENT"}]')
    conn.commit()

    findings = disapprovals.run(conn, customer_id=CID)
    assert len(findings) == 1
    assert findings[0]["severity"] == "critical"
    assert findings[0]["entity_type"] == "ad"


def test_approved_limited_in_enabled_campaign_is_critical(conn) -> None:
    seed_ad(conn, ad_group_id="AG1", ad_id="AD2", campaign_id="C1",
            customer_id=CID, approval_status="APPROVED_LIMITED")
    conn.commit()

    findings = disapprovals.run(conn, customer_id=CID)
    assert len(findings) == 1
    assert findings[0]["severity"] == "critical"


def test_disapproved_in_paused_adgroup_is_medium(conn) -> None:
    seed_ad_group(conn, ad_group_id="AG2", campaign_id="C1", customer_id=CID, status="PAUSED")
    seed_ad(conn, ad_group_id="AG2", ad_id="AD3", campaign_id="C1",
            customer_id=CID, approval_status="DISAPPROVED")
    conn.commit()

    findings = disapprovals.run(conn, customer_id=CID)
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"


def test_approved_ad_no_finding(conn) -> None:
    seed_ad(conn, ad_group_id="AG1", ad_id="AD4", campaign_id="C1",
            customer_id=CID, approval_status="APPROVED")
    conn.commit()

    findings = disapprovals.run(conn, customer_id=CID)
    assert findings == []
