"""Tests for diagnose.display_network_leak."""

from __future__ import annotations

from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import display_network_leak
from tests._diagnose_seeds import (
    seed_account,
    seed_campaign,
)

CID = "1234567890"


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "ads.db"
    apply_schema(db)
    c = get_connection(db)
    seed_account(c, CID)
    return c


def test_search_campaign_with_content_network_flagged(conn) -> None:
    """SEARCH campaign with content_network=1 should produce HIGH finding."""
    seed_campaign(
        conn, campaign_id="C1", customer_id=CID,
        name="GOOG | Campaign A", channel="SEARCH",
        content_network=1
    )
    conn.commit()

    findings = display_network_leak.run(conn, customer_id=CID)
    assert len(findings) == 1
    assert findings[0]["severity"] == "high"
    assert findings[0]["entity_id"] == "C1"


def test_search_campaign_without_content_network_no_finding(conn) -> None:
    """SEARCH campaign with content_network=0 should not be flagged."""
    seed_campaign(
        conn, campaign_id="C2", customer_id=CID,
        name="GOOG | Brand | W1", channel="SEARCH",
        content_network=0
    )
    conn.commit()

    findings = display_network_leak.run(conn, customer_id=CID)
    assert findings == []


def test_display_campaign_not_flagged(conn) -> None:
    """A DISPLAY campaign is expected to use the content network — don't flag."""
    seed_campaign(
        conn, campaign_id="C3", customer_id=CID,
        name="GDN Campaign", channel="DISPLAY",
        content_network=1
    )
    conn.commit()

    findings = display_network_leak.run(conn, customer_id=CID)
    assert findings == []
