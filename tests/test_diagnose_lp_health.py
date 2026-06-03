"""Tests for diagnose.lp_health.

Network calls are mocked via pytest-mock so no real HTTP requests are made.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import lp_health
from tests._diagnose_seeds import (
    seed_account,
    seed_ad,
    seed_ad_daily,
    seed_ad_group,
    seed_campaign,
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


def test_non_200_url_flagged(conn, mocker) -> None:
    """A URL returning 404 should produce a HIGH finding."""
    seed_ad(
        conn, ad_group_id="AG1", ad_id="AD1", campaign_id="C1", customer_id=CID,
        final_urls='["https://example.com/widgets"]'
    )
    seed_ad_daily(
        conn, date=_date(-1), ad_group_id="AG1", ad_id="AD1",
        campaign_id="C1", customer_id=CID
    )
    conn.commit()

    mock_resp = MagicMock()
    mock_resp.status_code = 404
    mocker.patch("google_ads_toolkit.diagnose.lp_health.requests.head", return_value=mock_resp)

    findings = lp_health.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "high"
    assert "404" in f["summary"]


def test_200_url_no_finding(conn, mocker) -> None:
    """A URL returning 200 should produce no finding."""
    seed_ad(
        conn, ad_group_id="AG1", ad_id="AD2", campaign_id="C1", customer_id=CID,
        final_urls='["https://example.com/"]'
    )
    seed_ad_daily(
        conn, date=_date(-1), ad_group_id="AG1", ad_id="AD2",
        campaign_id="C1", customer_id=CID
    )
    conn.commit()

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mocker.patch("google_ads_toolkit.diagnose.lp_health.requests.head", return_value=mock_resp)

    findings = lp_health.run(conn, customer_id=CID, as_of=AS_OF)
    assert findings == []


def test_request_exception_flagged(conn, mocker) -> None:
    """A connection error should produce a finding."""
    import requests as req

    seed_ad(
        conn, ad_group_id="AG1", ad_id="AD3", campaign_id="C1", customer_id=CID,
        final_urls='["https://broken.example.com/"]'
    )
    seed_ad_daily(
        conn, date=_date(-1), ad_group_id="AG1", ad_id="AD3",
        campaign_id="C1", customer_id=CID
    )
    conn.commit()

    mocker.patch(
        "google_ads_toolkit.diagnose.lp_health.requests.head",
        side_effect=req.exceptions.ConnectionError("refused")
    )

    findings = lp_health.run(conn, customer_id=CID, as_of=AS_OF)
    assert len(findings) == 1
    f = findings[0]
    assert f["severity"] == "high"
