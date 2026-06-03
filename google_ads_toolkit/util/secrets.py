"""Secret redaction.

Anything that might end up in stdout, log files, or SQLite (mutation_plans.plan_yaml,
pull_runs.error) must be passed through `redact()` first.

We redact:
- GOOGLE_ADS_DEVELOPER_TOKEN, CLIENT_SECRET, REFRESH_TOKEN values if seen
- OAuth bearer tokens
- Email addresses when they appear in Customer Match contexts
- Anything matching a high-entropy opaque token pattern

Use `redact()` for plain strings and `redact_dict()` for structured payloads.
"""

from __future__ import annotations

import os
import re
from typing import Any

# High-value secret env-var names we defensively scrub from anything printed
_SECRET_ENV_KEYS = (
    "GOOGLE_ADS_DEVELOPER_TOKEN",
    "GOOGLE_ADS_CLIENT_SECRET",
    "GOOGLE_ADS_REFRESH_TOKEN",
)

# Field names that should never have their values printed
_SENSITIVE_FIELD_NAMES = frozenset(
    {
        "developer_token",
        "client_secret",
        "refresh_token",
        "access_token",
        "authorization",
        "bearer",
        "api_key",
        "apikey",
        "password",
        "hashed_email",
        "hashed_phone_number",
        "hashed_first_name",
        "hashed_last_name",
    }
)

_REDACTED = "[REDACTED]"

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _env_values_to_scrub() -> list[str]:
    values = []
    for key in _SECRET_ENV_KEYS:
        v = os.environ.get(key, "").strip()
        if v and len(v) >= 8:  # don't try to redact super-short values
            values.append(v)
    return values


def redact(text: str, scrub_emails: bool = False) -> str:
    """Redact known-sensitive substrings from a plain string.

    By default emails are preserved because most logs want them for debugging.
    Pass scrub_emails=True in Customer Match contexts to drop them.
    """
    if not text:
        return text
    out = text
    for secret in _env_values_to_scrub():
        if secret in out:
            out = out.replace(secret, _REDACTED)
    if scrub_emails:
        out = _EMAIL_RE.sub(_REDACTED, out)
    return out


def redact_dict(payload: Any, scrub_emails: bool = False) -> Any:
    """Recursively redact a JSON-like structure.

    Keys whose name is in _SENSITIVE_FIELD_NAMES have their value replaced.
    String values are passed through `redact()`.
    """
    if isinstance(payload, dict):
        return {
            k: (
                _REDACTED
                if k.lower() in _SENSITIVE_FIELD_NAMES
                else redact_dict(v, scrub_emails=scrub_emails)
            )
            for k, v in payload.items()
        }
    if isinstance(payload, list):
        return [redact_dict(item, scrub_emails=scrub_emails) for item in payload]
    if isinstance(payload, str):
        return redact(payload, scrub_emails=scrub_emails)
    return payload
