"""lp_health — landing page URL health checker.

For each distinct final URL in ad_daily (trailing 14 days), issues an HTTP
HEAD request and flags non-200 responses as HIGH severity findings.

This is the only detector that leaves SQLite. Tests must mock requests.head.

DETECTOR: lp_health
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import requests

from google_ads_toolkit.diagnose.base import HIGH, Finding, write_finding

DETECTOR = "lp_health"

DEFAULT_THRESHOLDS: dict = {
    # Look-back window to collect distinct URLs from ad_daily
    "window_days": 14,
    # HTTP request timeout in seconds
    "timeout_seconds": 5,
    # Status codes we consider healthy
    "healthy_status_codes": [200],
}


def _fetch_url_status(url: str, timeout: int) -> tuple[int | None, str | None]:
    """Return (final_status_code, error_message) for the URL."""
    try:
        resp = requests.head(url, timeout=timeout, allow_redirects=True)
        return resp.status_code, None
    except requests.exceptions.RequestException as exc:
        return None, str(exc)


def run(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    as_of: str | None = None,
    thresholds: dict | None = None,
) -> list[dict]:
    """Check final URLs from recent ad impressions for HTTP errors.

    Returns a list of finding dicts (also written to the findings table).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    anchor = date.fromisoformat(as_of) if as_of else date.today()
    window_start = (anchor - timedelta(days=t["window_days"] - 1)).isoformat()
    window_end = anchor.isoformat()

    # Collect distinct final URLs from ads active in the window
    url_rows = conn.execute(
        """
        SELECT DISTINCT a.final_urls, a.campaign_id, c.name AS campaign_name
        FROM ad_daily ad
        JOIN ads a
          ON a.ad_group_id = ad.ad_group_id
         AND a.ad_id       = ad.ad_id
        JOIN campaigns c
          ON c.campaign_id = a.campaign_id
        WHERE ad.customer_id = :customer_id
          AND ad.date BETWEEN :window_start AND :window_end
          AND a.final_urls IS NOT NULL
        """,
        {
            "customer_id": customer_id,
            "window_start": window_start,
            "window_end": window_end,
        },
    ).fetchall()

    import json

    # Map url -> set of (campaign_id, campaign_name)
    url_campaigns: dict[str, set[tuple[str, str]]] = {}
    for row in url_rows:
        try:
            urls = json.loads(row["final_urls"]) if row["final_urls"] else []
        except (json.JSONDecodeError, TypeError):
            urls = [row["final_urls"]] if row["final_urls"] else []
        for url in urls:
            if url:
                url_campaigns.setdefault(url, set()).add(
                    (row["campaign_id"], row["campaign_name"])
                )

    findings: list[dict] = []
    for url, campaigns in url_campaigns.items():
        status_code, error = _fetch_url_status(url, t["timeout_seconds"])
        is_healthy = (
            status_code is not None and status_code in t["healthy_status_codes"]
        )
        if is_healthy:
            continue

        campaign_list = sorted(campaigns)
        cnames = [c[1] for c in campaign_list]
        cids = [c[0] for c in campaign_list]

        if error:
            issue = f"request failed: {error}"
        else:
            issue = f"HTTP {status_code}"

        summary = (
            f"Landing page {url}: {issue} "
            f"(used by {len(campaign_list)} campaign(s): {', '.join(cnames[:3])})"
        )

        finding = Finding(
            detector=DETECTOR,
            severity=HIGH,
            scope=None,
            entity_type="campaign",
            entity_id=cids[0] if cids else None,
            entity_name=cnames[0] if cnames else None,
            customer_id=customer_id,
            summary=summary,
            details={
                "url": url,
                "status_code": status_code,
                "error": error,
                "window": f"{window_start} to {window_end}",
                "affected_campaigns": [
                    {"campaign_id": c[0], "campaign_name": c[1]} for c in campaign_list
                ],
            },
            recommended_action={
                "action": "investigate",
                "target": {"url": url},
                "params": {
                    "status_code": status_code,
                    "affected_campaign_ids": cids,
                },
            },
        )
        findings.append(write_finding(conn, finding))

    return findings
