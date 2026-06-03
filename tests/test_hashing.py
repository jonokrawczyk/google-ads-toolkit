"""Hashing tests — Customer Match email/phone/name normalization rules."""

from __future__ import annotations

import hashlib

from google_ads_toolkit.util.hashing import (
    hash_email,
    hash_name,
    hash_phone,
    normalize_email,
    normalize_phone,
)


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def test_normalize_email_lowercase_and_strip() -> None:
    assert normalize_email("  User@Example.Com  ") == "user@example.com"


def test_normalize_email_gmail_dots_removed() -> None:
    assert normalize_email("j.oh.n.doe@gmail.com") == "johndoe@gmail.com"
    assert normalize_email("j.ane.doe@googlemail.com") == "janedoe@googlemail.com"


def test_normalize_email_other_domain_keeps_dots() -> None:
    assert normalize_email("first.last@example.com") == "first.last@example.com"


def test_hash_email_matches_sha256_of_normalized() -> None:
    assert hash_email("User@Example.Com") == _sha256("user@example.com")


def test_normalize_phone_strips_non_digits_and_adds_country() -> None:
    assert normalize_phone("(415) 555-0100") == "14155550100"
    assert normalize_phone("+1 415 555 0100") == "14155550100"
    assert normalize_phone("14155550100") == "14155550100"


def test_hash_name_lowercase() -> None:
    assert hash_name("  User ") == _sha256("user")


def test_hash_phone_round_trip() -> None:
    assert hash_phone("415-555-0100") == _sha256("14155550100")
