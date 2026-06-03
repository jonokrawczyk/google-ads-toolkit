"""Configuration loader for google-ads-toolkit.

Loads credentials and runtime settings from `$CLIENT_DIR/.env`, mirroring the
multi-client pattern in packages/audience-uploader/config.py.

CLIENT_DIR is required. We never silently fall back to a default account — that
would be too easy to run against the wrong Google Ads customer.

Required env vars (see CLAUDE.md §1):
    GOOGLE_ADS_DEVELOPER_TOKEN
    GOOGLE_ADS_CLIENT_ID
    GOOGLE_ADS_CLIENT_SECRET
    GOOGLE_ADS_REFRESH_TOKEN
    GOOGLE_ADS_CUSTOMER_ID

Optional:
    GOOGLE_ADS_LOGIN_CUSTOMER_ID    -- MCC login customer id
    GOOGLE_ADS_LINKED_CUSTOMER_ID   -- linked CID for cross-account ops
    GOOGLE_ADS_API_VERSION          -- defaults to v21; must be validated against release notes
    GOOGLE_ADS_DB_PATH              -- override for the SQLite path (absolute or relative-to-CWD)
    GOOGLE_ADS_WAREHOUSE_DIR        -- override for the warehouse directory (absolute or
                                       relative-to-CWD); useful for repos with non-standard
                                       layouts (e.g. a repo that uses data/google-ads/).
                                       When set, db_path defaults to <warehouse_dir>/ads.db
                                       unless GOOGLE_ADS_DB_PATH is also set.
    GOOGLE_ADS_USE_PROTO_PLUS       -- defaults to True

All secrets loaded here must pass through util.secrets.redact() before leaving
the package (logs, stdout, sqlite).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_API_VERSION = "v21"


class ConfigError(RuntimeError):
    """Raised when required configuration is missing."""


@dataclass(frozen=True)
class ToolkitConfig:
    """Runtime configuration for a single client-context invocation."""

    client_dir: Path
    developer_token: str
    client_id: str
    client_secret: str
    refresh_token: str
    customer_id: str
    login_customer_id: str | None
    linked_customer_id: str | None
    api_version: str
    db_path: Path
    use_proto_plus: bool
    warehouse_dir_override: Path | None = None

    @property
    def warehouse_dir(self) -> Path:
        """Directory that holds ads.db, specs/, diagnostics/, readouts/, sources/, logs/.

        Default: {client_dir}/warehouse/google-ads/. Override with
        GOOGLE_ADS_WAREHOUSE_DIR env var (absolute or relative path).
        """
        if self.warehouse_dir_override is not None:
            return self.warehouse_dir_override
        return self.client_dir / "warehouse" / "google-ads"

    @property
    def specs_dir(self) -> Path:
        return self.warehouse_dir / "specs"

    @property
    def diagnostics_dir(self) -> Path:
        return self.warehouse_dir / "diagnostics"

    @property
    def readouts_dir(self) -> Path:
        return self.warehouse_dir / "readouts"

    @property
    def sources_dir(self) -> Path:
        return self.warehouse_dir / "sources"

    @property
    def logs_dir(self) -> Path:
        return self.warehouse_dir / "logs"


def _require(key: str) -> str:
    val = os.getenv(key, "").strip()
    if not val:
        raise ConfigError(
            f"Required env var {key} is not set. "
            f"Check that $CLIENT_DIR/.env contains all GOOGLE_ADS_* keys "
            f"(see packages/google-ads-toolkit/CLAUDE.md §1)."
        )
    return val


def load_config(client_dir: str | None = None) -> ToolkitConfig:
    """Load toolkit config for the active client.

    If `client_dir` is passed explicitly, it wins. Otherwise we read $CLIENT_DIR
    from the environment. We do not accept a silent default — running against
    the wrong account is a bigger risk than forcing the caller to be explicit.
    """
    resolved_dir = client_dir or os.getenv("CLIENT_DIR", "").strip()
    if not resolved_dir:
        raise ConfigError(
            "CLIENT_DIR is not set. Either pass client_dir=... or export "
            "CLIENT_DIR=/path/to/client/ before running gads."
        )

    client_path = Path(resolved_dir).resolve()
    if not client_path.is_dir():
        raise ConfigError(
            f"CLIENT_DIR {client_path} does not exist or is not a directory."
        )

    env_path = client_path / ".env"
    if not env_path.is_file():
        raise ConfigError(
            f"No .env file at {env_path}. Create one from "
            f"./client/.env.example or from templates/.env.example."
        )

    # Load .env additively — we don't clobber real process env
    load_dotenv(env_path, override=False)

    warehouse_override_raw = os.getenv("GOOGLE_ADS_WAREHOUSE_DIR", "").strip()
    warehouse_override = Path(warehouse_override_raw).resolve() if warehouse_override_raw else None

    cfg = ToolkitConfig(
        client_dir=client_path,
        developer_token=_require("GOOGLE_ADS_DEVELOPER_TOKEN"),
        client_id=_require("GOOGLE_ADS_CLIENT_ID"),
        client_secret=_require("GOOGLE_ADS_CLIENT_SECRET"),
        refresh_token=_require("GOOGLE_ADS_REFRESH_TOKEN"),
        customer_id=_normalize_customer_id(_require("GOOGLE_ADS_CUSTOMER_ID")),
        login_customer_id=_optional_customer_id("GOOGLE_ADS_LOGIN_CUSTOMER_ID"),
        linked_customer_id=_optional_customer_id("GOOGLE_ADS_LINKED_CUSTOMER_ID"),
        api_version=os.getenv("GOOGLE_ADS_API_VERSION", DEFAULT_API_VERSION),
        db_path=_resolve_db_path(client_path, warehouse_override),
        use_proto_plus=os.getenv("GOOGLE_ADS_USE_PROTO_PLUS", "true").lower() != "false",
        warehouse_dir_override=warehouse_override,
    )
    return cfg


def _normalize_customer_id(raw: str) -> str:
    """Strip hyphens from Google's 'xxx-xxx-xxxx' format. Returns 10 digits."""
    cleaned = raw.replace("-", "").replace(" ", "")
    if not cleaned.isdigit():
        raise ConfigError(
            f"Customer id {raw!r} is not all digits after stripping hyphens."
        )
    return cleaned


def _optional_customer_id(key: str) -> str | None:
    raw = os.getenv(key, "").strip()
    if not raw:
        return None
    return _normalize_customer_id(raw)


def _resolve_db_path(client_dir: Path, warehouse_override: Path | None = None) -> Path:
    """Allow an override via GOOGLE_ADS_DB_PATH; default to warehouse/google-ads/ads.db.

    If GOOGLE_ADS_DB_PATH is unset but GOOGLE_ADS_WAREHOUSE_DIR is set, the default
    DB path becomes <warehouse_dir>/ads.db. Explicit GOOGLE_ADS_DB_PATH always wins.
    """
    override = os.getenv("GOOGLE_ADS_DB_PATH", "").strip()
    if override:
        return Path(override).resolve()
    if warehouse_override is not None:
        return warehouse_override / "ads.db"
    return client_dir / "warehouse" / "google-ads" / "ads.db"
