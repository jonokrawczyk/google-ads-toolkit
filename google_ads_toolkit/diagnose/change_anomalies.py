"""change_anomalies — change event anomaly detector.

Three sub-checks from change_events:
  (a) Changes outside business hours (UTC 00:00-13:00 or 22:00-24:00)
  (b) Unknown or service account users (user_email is NULL or contains 'serviceaccount')
  (c) Bulk changes: >= 50 changes in a single hour by the same user

(a) and (b) get MEDIUM severity. (c) gets HIGH.

DETECTOR: change_anomalies
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from google_ads_toolkit.diagnose.base import HIGH, MEDIUM, Finding, write_finding

DETECTOR = "change_anomalies"

DEFAULT_THRESHOLDS: dict = {
    # Off-hours UTC ranges: before 13:00 or from 22:00 onward
    "off_hours_start_utc": 0,
    "off_hours_end_morning_utc": 13,
    "off_hours_start_evening_utc": 22,
    # Bulk change threshold: >= this many changes in a single hour
    "bulk_change_threshold": 50,
    # Look-back window in days
    "window_days": 7,
}


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Detect anomalous patterns in change_events.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_start = (anchor - timedelta(days=t["window_days"] - 1)).isoformat()
    window_end = (anchor + timedelta(days=1)).isoformat()

    all_events = conn.execute(
        """
        SELECT
            change_date_time,
            resource_type,
            resource_name,
            change_type,
            user_email,
            client_type
        FROM change_events
        WHERE customer_id = :customer_id
          AND change_date_time >= :window_start
          AND change_date_time < :window_end
        ORDER BY change_date_time
        """,
        {
            "customer_id": customer_id,
            "window_start": window_start,
            "window_end": window_end,
        },
    ).fetchall()

    findings: list[dict] = []

    # (a) Off-hours changes
    off_hours: list[dict] = []
    for ev in all_events:
        ts = ev["change_date_time"]
        try:
            hour = int(ts[11:13])
        except (IndexError, ValueError):
            continue
        is_morning = hour < t["off_hours_end_morning_utc"]
        is_evening = hour >= t["off_hours_start_evening_utc"]
        if is_morning or is_evening:
            off_hours.append(
                {
                    "change_date_time": ts,
                    "resource_type": ev["resource_type"],
                    "resource_name": ev["resource_name"],
                    "change_type": ev["change_type"],
                    "user_email": ev["user_email"],
                    "hour_utc": hour,
                }
            )

    if off_hours:
        summary = (
            f"{len(off_hours)} change event(s) outside business hours "
            f"(UTC 13:00-22:00) in the past {t['window_days']} days"
        )
        finding = Finding(
            detector=DETECTOR,
            severity=MEDIUM,
            scope=None,
            entity_type="account",
            entity_id=customer_id,
            entity_name=None,
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {anchor.isoformat()}",
                "off_hours_utc": f"before {t['off_hours_end_morning_utc']}:00 or after {t['off_hours_start_evening_utc']}:00",
                "count": len(off_hours),
                "events": off_hours[:20],
            },
            recommended_action={
                "action": "investigate",
                "target": {"customer_id": customer_id},
                "params": {"note": "Verify off-hours changes were intentional"},
            },
        )
        findings.append(write_finding(conn, finding))

    # (b) Unknown or service account users
    service_events: list[dict] = []
    for ev in all_events:
        email = ev["user_email"] or ""
        is_unknown = not email
        is_service = "serviceaccount" in email.lower() or "service-account" in email.lower()
        if is_unknown or is_service:
            service_events.append(
                {
                    "change_date_time": ev["change_date_time"],
                    "resource_type": ev["resource_type"],
                    "user_email": ev["user_email"],
                    "client_type": ev["client_type"],
                }
            )

    if service_events:
        summary = (
            f"{len(service_events)} change event(s) from unknown or service account users "
            f"in the past {t['window_days']} days"
        )
        finding = Finding(
            detector=DETECTOR,
            severity=MEDIUM,
            scope=None,
            entity_type="account",
            entity_id=customer_id,
            entity_name=None,
            customer_id=customer_id,
            summary=summary,
            details={
                "window": f"{window_start} to {anchor.isoformat()}",
                "count": len(service_events),
                "events": service_events[:20],
            },
            recommended_action={
                "action": "investigate",
                "target": {"customer_id": customer_id},
                "params": {"note": "Confirm automated changes are expected and scoped correctly"},
            },
        )
        findings.append(write_finding(conn, finding))

    # (c) Bulk changes: >= threshold in a single hour by same user
    hour_buckets: dict[tuple[str, str], list[dict]] = {}
    for ev in all_events:
        ts = ev["change_date_time"]
        hour_key = ts[:13]  # 'YYYY-MM-DDTHH'
        user = ev["user_email"] or "unknown"
        key = (hour_key, user)
        hour_buckets.setdefault(key, []).append(ev)

    for (hour_key, user), evs in hour_buckets.items():
        if len(evs) < t["bulk_change_threshold"]:
            continue
        summary = (
            f"{len(evs)} changes by {user} in the hour starting {hour_key}:00 UTC "
            f"(threshold {t['bulk_change_threshold']})"
        )
        finding = Finding(
            detector=DETECTOR,
            severity=HIGH,
            scope=None,
            entity_type="account",
            entity_id=customer_id,
            entity_name=None,
            customer_id=customer_id,
            summary=summary,
            details={
                "hour": hour_key,
                "user_email": user,
                "change_count": len(evs),
                "threshold": t["bulk_change_threshold"],
                "sample_events": [e["resource_name"] for e in evs[:10]],
            },
            recommended_action={
                "action": "investigate",
                "target": {"customer_id": customer_id},
                "params": {
                    "user_email": user,
                    "hour": hour_key,
                    "note": "Bulk changes may indicate a script error or unauthorized access",
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
