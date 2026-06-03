"""Shared test helper: FakeGoogleAdsRow from fixture JSON dicts.

Creates SimpleNamespace objects that mirror proto-plus attribute access
so parse_row functions can call getattr(row.campaign, 'id', None) etc.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any


class _EnumValue:
    """Mimics a proto-plus enum value with a .name attribute."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __str__(self) -> str:
        return self.name

    def __bool__(self) -> bool:
        return True


class _FieldMask:
    """Mimics a FieldMask proto with a .paths attribute."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = paths


def _build_ns(data: Any) -> Any:
    """Recursively convert a dict/list/scalar into SimpleNamespace objects."""
    if data is None:
        return None
    if isinstance(data, dict):
        ns = SimpleNamespace()
        for key, value in data.items():
            # Special case: "type_" key maps to type_ attribute (proto-plus policy entries)
            attr_name = key
            if key == "type_":
                ns.type_ = _maybe_enum(value)
            elif key == "paths":
                # Field mask
                ns.paths = value
            elif key in (
                "status",
                "type",
                "serving_status",
                "advertising_channel_type",
                "advertising_channel_sub_type",
                "bidding_strategy_type",
                "match_type",
                "system_serving_status",
                "approval_status",
                "delivery_method",
                "period",
                "counting_type",
                "membership_status",
                "resource_type",
                "change_type",
                "client_type",
                "category",
                "origin",
                "upload_key_type",
                "data_source_type",
                "closing_reason",
                "ad_strength",
                "review_status",
                "pinned_field",
                "historical_creative_quality_score",
                "historical_landing_page_quality_score",
                "historical_search_predicted_ctr",
            ) and isinstance(value, str):
                setattr(ns, attr_name, _EnumValue(value))
            else:
                setattr(ns, attr_name, _build_ns(value))
        return ns
    if isinstance(data, list):
        return [_build_ns(item) for item in data]
    return data


def _maybe_enum(value: Any) -> Any:
    if isinstance(value, str):
        return _EnumValue(value)
    return value


def make_fake_row(mock_row_dict: dict[str, Any]) -> SimpleNamespace:
    """Build a FakeGoogleAdsRow from a fixture mock_row dict."""
    return _build_ns(mock_row_dict)
