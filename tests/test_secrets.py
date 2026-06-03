"""Secret redaction tests."""

from __future__ import annotations

import pytest

from google_ads_toolkit.util.secrets import redact, redact_dict


def test_redact_scrubs_known_env_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_ADS_DEVELOPER_TOKEN", "abcdefgh12345678")
    out = redact("the token is abcdefgh12345678 right there")
    assert "abcdefgh12345678" not in out
    assert "[REDACTED]" in out


def test_redact_short_value_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_ADS_DEVELOPER_TOKEN", "tiny")
    out = redact("the token is tiny right there")
    assert "tiny" in out  # too short to aggressively scrub


def test_redact_email_optional() -> None:
    assert redact("email is user@example.com") == "email is user@example.com"
    assert redact("email is user@example.com", scrub_emails=True).count("[REDACTED]") == 1


def test_redact_dict_scrubs_sensitive_fields() -> None:
    payload = {
        "developer_token": "abcdefgh12345678",
        "customer_id": "1234567890",
        "nested": {
            "refresh_token": "should-be-hidden",
            "kept": "visible",
        },
        "hashed_email": "1a2b3c",
    }
    out = redact_dict(payload)
    assert out["developer_token"] == "[REDACTED]"
    assert out["customer_id"] == "1234567890"
    assert out["nested"]["refresh_token"] == "[REDACTED]"
    assert out["nested"]["kept"] == "visible"
    assert out["hashed_email"] == "[REDACTED]"
