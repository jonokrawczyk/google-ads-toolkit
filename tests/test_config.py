"""Config loader tests.

Tests only the env-loading shim and customer_id normalization. The real
GoogleAdsClient build is exercised by integration tests with a mocked SDK
in Wave 2.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from google_ads_toolkit.config import ConfigError, load_config


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("GOOGLE_ADS_") or key == "CLIENT_DIR":
            monkeypatch.delenv(key, raising=False)


def _write_env(dir_: Path, **kv: str) -> Path:
    env = dir_ / ".env"
    env.write_text("\n".join(f"{k}={v}" for k, v in kv.items()) + "\n")
    return env


def test_load_config_missing_client_dir_raises() -> None:
    with pytest.raises(ConfigError, match="CLIENT_DIR is not set"):
        load_config()


def test_load_config_missing_env_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="No .env file"):
        load_config(str(tmp_path))


def test_load_config_happy_path(tmp_path: Path) -> None:
    _write_env(
        tmp_path,
        GOOGLE_ADS_DEVELOPER_TOKEN="dev-token",
        GOOGLE_ADS_CLIENT_ID="client-id",
        GOOGLE_ADS_CLIENT_SECRET="client-secret",
        GOOGLE_ADS_REFRESH_TOKEN="refresh-token",
        GOOGLE_ADS_CUSTOMER_ID="123-456-7890",
        GOOGLE_ADS_LOGIN_CUSTOMER_ID="9999999999",
    )
    cfg = load_config(str(tmp_path))
    assert cfg.developer_token == "dev-token"
    assert cfg.customer_id == "1234567890"  # hyphens stripped
    assert cfg.login_customer_id == "9999999999"
    assert cfg.api_version == "v21"
    assert cfg.db_path == tmp_path / "warehouse" / "google-ads" / "ads.db"


def test_load_config_missing_required_var(tmp_path: Path) -> None:
    _write_env(
        tmp_path,
        GOOGLE_ADS_DEVELOPER_TOKEN="dev-token",
        GOOGLE_ADS_CLIENT_ID="client-id",
        # missing the rest
    )
    with pytest.raises(ConfigError, match="GOOGLE_ADS_CLIENT_SECRET"):
        load_config(str(tmp_path))


def test_load_config_bad_customer_id(tmp_path: Path) -> None:
    _write_env(
        tmp_path,
        GOOGLE_ADS_DEVELOPER_TOKEN="dev-token",
        GOOGLE_ADS_CLIENT_ID="client-id",
        GOOGLE_ADS_CLIENT_SECRET="client-secret",
        GOOGLE_ADS_REFRESH_TOKEN="refresh-token",
        GOOGLE_ADS_CUSTOMER_ID="not-a-number",
    )
    with pytest.raises(ConfigError, match="not all digits"):
        load_config(str(tmp_path))


def _write_full_env(dir_: Path) -> None:
    _write_env(
        dir_,
        GOOGLE_ADS_DEVELOPER_TOKEN="dev-token",
        GOOGLE_ADS_CLIENT_ID="client-id",
        GOOGLE_ADS_CLIENT_SECRET="client-secret",
        GOOGLE_ADS_REFRESH_TOKEN="refresh-token",
        GOOGLE_ADS_CUSTOMER_ID="123-456-7890",
    )


def test_warehouse_dir_override_via_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_full_env(tmp_path)
    monkeypatch.setenv("GOOGLE_ADS_WAREHOUSE_DIR", "/tmp/foo")
    cfg = load_config(str(tmp_path))
    assert cfg.warehouse_dir == Path("/tmp/foo").resolve()
    assert cfg.specs_dir == Path("/tmp/foo/specs").resolve()
    assert cfg.diagnostics_dir == Path("/tmp/foo/diagnostics").resolve()
    assert cfg.readouts_dir == Path("/tmp/foo/readouts").resolve()
    assert cfg.sources_dir == Path("/tmp/foo/sources").resolve()
    assert cfg.logs_dir == Path("/tmp/foo/logs").resolve()


def test_db_path_with_warehouse_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_full_env(tmp_path)
    monkeypatch.setenv("GOOGLE_ADS_WAREHOUSE_DIR", "/tmp/foo")
    monkeypatch.delenv("GOOGLE_ADS_DB_PATH", raising=False)
    cfg = load_config(str(tmp_path))
    assert cfg.db_path == Path("/tmp/foo/ads.db").resolve()


def test_db_path_explicit_overrides_warehouse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_full_env(tmp_path)
    monkeypatch.setenv("GOOGLE_ADS_WAREHOUSE_DIR", "/tmp/foo")
    monkeypatch.setenv("GOOGLE_ADS_DB_PATH", "/tmp/bar/custom.db")
    cfg = load_config(str(tmp_path))
    assert cfg.db_path == Path("/tmp/bar/custom.db").resolve()
    # warehouse_dir is still the override, not affected by DB_PATH
    assert cfg.warehouse_dir == Path("/tmp/foo").resolve()
