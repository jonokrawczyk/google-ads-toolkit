"""SHA-256 hashing for Customer Match PII.

Google Ads Customer Match requires emails, phone numbers, and names to be
normalized then SHA-256 hashed before upload. We never persist or print raw
values — hashing happens here, then the hashed value is handed to the writer.

Normalization rules (Google docs):
- Email: strip leading/trailing whitespace, lowercase the whole address, and
  for gmail.com / googlemail.com, remove dots before the @.
- Phone: strip all non-digit chars, prepend the country code if missing.
  The result should match E.164 without the leading '+'.
- First / last name: strip whitespace, lowercase.
"""

from __future__ import annotations

import hashlib
import re

_GMAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})
_NON_DIGIT = re.compile(r"\D")


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_email(raw: str) -> str:
    cleaned = raw.strip().lower()
    if "@" not in cleaned:
        return cleaned
    local, _, domain = cleaned.partition("@")
    if domain in _GMAIL_DOMAINS:
        local = local.replace(".", "")
    return f"{local}@{domain}"


def hash_email(raw: str) -> str:
    """Normalize + SHA-256 hash an email for Customer Match upload."""
    return sha256_hex(normalize_email(raw))


def normalize_phone(raw: str, *, default_country_code: str = "1") -> str:
    digits = _NON_DIGIT.sub("", raw)
    if not digits:
        return ""
    # If missing country code, prepend the default (US = 1)
    if len(digits) <= 10:
        digits = default_country_code + digits
    return digits


def hash_phone(raw: str, *, default_country_code: str = "1") -> str:
    return sha256_hex(normalize_phone(raw, default_country_code=default_country_code))


def normalize_name(raw: str) -> str:
    return raw.strip().lower()


def hash_name(raw: str) -> str:
    return sha256_hex(normalize_name(raw))
