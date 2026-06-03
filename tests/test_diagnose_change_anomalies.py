"""Tests for diagnose.change_anomalies."""

from __future__ import annotations

from pathlib import Path

import pytest

from google_ads_toolkit.db.migrate import apply_schema, get_connection
from google_ads_toolkit.diagnose import change_anomalies
from tests._diagnose_seeds import (
    seed_account,
    seed_change_event,
)

CID = "1234567890"
AS_OF = "2026-04-10"


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "ads.db"
    apply_schema(db)
    c = get_connection(db)
    seed_account(c, CID)
    return c


def test_off_hours_change_is_medium(conn) -> None:
    """Change at 03:00 UTC (before 13:00) should produce MEDIUM finding."""
    seed_change_event(
        conn,
        change_date_time="2026-04-09T03:15:00Z",
        customer_id=CID,
        user_email="editor@example.com"
    )
    conn.commit()

    findings = change_anomalies.run(conn, customer_id=CID, as_of=AS_OF)
    off_hours = [f for f in findings if "outside business hours" in f["summary"]]
    assert len(off_hours) == 1
    assert off_hours[0]["severity"] == "medium"


def test_business_hours_change_no_off_hours_finding(conn) -> None:
    """Change at 15:00 UTC (within 13:00-22:00) should not flag off-hours."""
    seed_change_event(
        conn,
        change_date_time="2026-04-09T15:30:00Z",
        customer_id=CID,
        user_email="editor@example.com"
    )
    conn.commit()

    findings = change_anomalies.run(conn, customer_id=CID, as_of=AS_OF)
    off_hours = [f for f in findings if "outside business hours" in f["summary"]]
    assert off_hours == []


def test_service_account_change_is_medium(conn) -> None:
    """Change from a service account email should produce MEDIUM finding."""
    seed_change_event(
        conn,
        change_date_time="2026-04-09T15:00:00Z",
        customer_id=CID,
        user_email="automation@serviceaccount.gserviceaccount.com"
    )
    conn.commit()

    findings = change_anomalies.run(conn, customer_id=CID, as_of=AS_OF)
    service = [f for f in findings if "service account" in f["summary"]]
    assert len(service) == 1
    assert service[0]["severity"] == "medium"


def test_unknown_user_change_is_medium(conn) -> None:
    """Change with NULL user_email should produce MEDIUM finding."""
    seed_change_event(
        conn,
        change_date_time="2026-04-09T15:00:00Z",
        customer_id=CID,
        user_email=None
    )
    conn.commit()

    findings = change_anomalies.run(conn, customer_id=CID, as_of=AS_OF)
    service = [f for f in findings if "unknown or service account" in f["summary"]]
    assert len(service) == 1


def test_bulk_changes_is_high(conn) -> None:
    """50 changes in one hour should produce HIGH finding."""
    for i in range(50):
        seed_change_event(
            conn,
            change_date_time=f"2026-04-09T15:{i // 60:02d}:{i % 60:02d}Z",
            customer_id=CID,
            resource_name=f"customers/{CID}/campaigns/{i}",
            user_email="bulk@example.com"
        )
    conn.commit()

    findings = change_anomalies.run(conn, customer_id=CID, as_of=AS_OF)
    bulk = [f for f in findings if "bulk" in f["summary"].lower() or "50 changes" in f["summary"]]
    assert len(bulk) >= 1
    assert bulk[0]["severity"] == "high"
