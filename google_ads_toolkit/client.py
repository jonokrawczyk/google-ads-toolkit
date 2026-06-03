"""Google Ads API client factory.

Builds a GoogleAdsClient from ToolkitConfig (which loads env vars from
$CLIENT_DIR/.env). Never reads ~/google-ads.yaml, never calls
`load_from_storage()`, never uses a global keyring.

See CLAUDE.md §1 "Authentication" for the non-negotiables.
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, Any

from google_ads_toolkit.config import ToolkitConfig, load_config

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient


def build_client(cfg: ToolkitConfig | None = None) -> GoogleAdsClient:
    """Build a GoogleAdsClient from the given ToolkitConfig (or from env).

    Importing `google.ads.googleads` is lazy so the package loads even when the
    SDK isn't installed yet (helps tests that stub the client entirely).
    """
    from google.ads.googleads.client import GoogleAdsClient  # type: ignore

    if cfg is None:
        cfg = load_config()

    credentials: dict[str, Any] = {
        "developer_token": cfg.developer_token,
        "client_id": cfg.client_id,
        "client_secret": cfg.client_secret,
        "refresh_token": cfg.refresh_token,
        "use_proto_plus": cfg.use_proto_plus,
    }
    if cfg.login_customer_id:
        credentials["login_customer_id"] = cfg.login_customer_id
    if cfg.linked_customer_id:
        credentials["linked_customer_id"] = cfg.linked_customer_id

    return GoogleAdsClient.load_from_dict(credentials, version=cfg.api_version)


@lru_cache(maxsize=1)
def _cached_client_for_env() -> GoogleAdsClient:
    """Lazy singleton for CLI invocations that don't pass an explicit config."""
    return build_client(None)


def get_client(cfg: ToolkitConfig | None = None) -> GoogleAdsClient:
    """Return a GoogleAdsClient.

    When cfg is None, returns a per-process singleton tied to the current
    environment. When cfg is explicit, always builds a fresh client so tests
    and multi-account workflows stay isolated.
    """
    if cfg is None:
        return _cached_client_for_env()
    return build_client(cfg)


def reset_cached_client() -> None:
    """For tests: clear the singleton so a fresh environment is picked up."""
    _cached_client_for_env.cache_clear()
