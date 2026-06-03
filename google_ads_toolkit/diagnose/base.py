"""Base types and helpers for detector modules.

All detector modules import from here. This keeps the finding shape
consistent and decouples detectors from the snapshot helper directly.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from google_ads_toolkit.db.snapshot import insert_finding

# ---------------------------------------------------------------------------
# Severity constants
# ---------------------------------------------------------------------------

CRITICAL = "critical"
HIGH = "high"
MEDIUM = "medium"
LOW = "low"
INFO = "info"


# ---------------------------------------------------------------------------
# Finding dataclass (intermediate composition only — not persisted directly)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """Intermediate representation of a finding before it is written to DB.

    Detectors build Finding objects for clarity, then call write_finding()
    to persist them and get back a row dict for the caller.
    """

    detector: str
    severity: str
    scope: str | None
    entity_type: str | None
    entity_id: str | None
    entity_name: str | None
    customer_id: str | None
    summary: str
    details: Any  # will be json-serialised in write_finding
    recommended_action: Any  # will be json-serialised in write_finding


# ---------------------------------------------------------------------------
# Write helper
# ---------------------------------------------------------------------------


def write_finding(conn: sqlite3.Connection, finding: Finding) -> dict:
    """Persist a Finding to the findings table and return a plain dict.

    The returned dict mirrors the finding fields plus the DB-assigned id.
    Callers (detector run() functions) return this dict in their list.
    """
    import json

    details_str = (
        json.dumps(finding.details, default=str) if finding.details is not None else None
    )
    action_str = (
        json.dumps(finding.recommended_action, default=str)
        if finding.recommended_action is not None
        else None
    )

    row_id = insert_finding(
        conn,
        detector=finding.detector,
        severity=finding.severity,
        scope=finding.scope,
        entity_type=finding.entity_type,
        entity_id=finding.entity_id,
        entity_name=finding.entity_name,
        customer_id=finding.customer_id,
        summary=finding.summary,
        details=details_str,
        recommended_action=action_str,
    )

    return {
        "id": row_id,
        "detector": finding.detector,
        "severity": finding.severity,
        "scope": finding.scope,
        "entity_type": finding.entity_type,
        "entity_id": finding.entity_id,
        "entity_name": finding.entity_name,
        "customer_id": finding.customer_id,
        "summary": finding.summary,
        "details": details_str,
        "recommended_action": action_str,
        "status": "new",
    }
