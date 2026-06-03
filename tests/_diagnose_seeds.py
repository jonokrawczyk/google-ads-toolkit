"""Shared fixture helpers for diagnose detector tests.

Each helper inserts realistic dim + fact rows into an open sqlite3.Connection.
Tests call these from pytest fixtures to avoid copy-pasting INSERT blocks.

All helpers are pure SQL inserts — no snapshot helpers — so tests stay
independent from the snapshot module evolution.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC


def _now() -> str:
    from datetime import datetime

    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def seed_account(conn: sqlite3.Connection, customer_id: str = "1234567890") -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO accounts
            (customer_id, descriptive_name, currency_code, time_zone,
             auto_tagging_enabled, test_account, manager, first_seen_at, last_seen_at)
        VALUES (?, 'Example Account', 'USD', 'America/Toronto', 1, 0, 0, ?, ?)
        """,
        (customer_id, _now(), _now()),
    )


def seed_campaign(
    conn: sqlite3.Connection,
    *,
    campaign_id: str,
    customer_id: str = "1234567890",
    name: str = "Test Campaign",
    status: str = "ENABLED",
    channel: str = "SEARCH",
    budget_id: str | None = None,
    target_cpa_micros: int | None = None,
    bidding_strategy_type: str = "MANUAL_CPC",
    content_network: int = 0,
    partner_search_network: int = 0,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO campaigns (
            campaign_id, customer_id, name, status, serving_status,
            advertising_channel_type, advertising_channel_sub_type,
            bidding_strategy_type, bidding_strategy_id,
            target_cpa_micros, target_roas, maximize_conversions_target_cpa_micros,
            manual_cpc_enhanced, budget_id, start_date, end_date,
            optimization_score,
            network_settings_target_google_search,
            network_settings_target_search_network,
            network_settings_target_content_network,
            network_settings_target_partner_search_network,
            labels, first_seen_at, last_seen_at
        ) VALUES (
            ?, ?, ?, ?, 'SERVING',
            ?, NULL,
            ?, NULL,
            ?, NULL, NULL,
            0, ?, '2026-04-01', NULL,
            0.70,
            1, 1, ?, ?,
            '[]', ?, ?
        )
        """,
        (
            campaign_id, customer_id, name, status,
            channel,
            bidding_strategy_type,
            target_cpa_micros,
            budget_id,
            content_network,
            partner_search_network,
            _now(), _now(),
        ),
    )


def seed_campaign_budget(
    conn: sqlite3.Connection,
    *,
    budget_id: str,
    customer_id: str = "1234567890",
    amount_micros: int = 100_000_000,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO campaign_budgets
            (budget_id, customer_id, name, amount_micros, delivery_method,
             period, explicitly_shared, has_recommended_budget,
             recommended_budget_amount_micros, first_seen_at, last_seen_at)
        VALUES (?, ?, 'Budget', ?, 'STANDARD', 'DAILY', 0, 0, NULL, ?, ?)
        """,
        (budget_id, customer_id, amount_micros, _now(), _now()),
    )


def seed_campaign_daily(
    conn: sqlite3.Connection,
    *,
    date: str,
    campaign_id: str,
    customer_id: str = "1234567890",
    cost_micros: int = 0,
    impressions: int = 0,
    clicks: int = 0,
    conversions: float = 0.0,
    search_budget_lost_impression_share: float | None = None,
    search_impression_share: float | None = None,
    search_rank_lost_impression_share: float | None = None,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO campaign_daily (
            date, campaign_id, customer_id,
            impressions, clicks, cost_micros,
            conversions, conversions_value_micros, all_conversions, view_through_conversions,
            ctr, average_cpc_micros, average_cpm_micros,
            search_impression_share,
            search_budget_lost_impression_share,
            search_rank_lost_impression_share,
            search_top_impression_share,
            search_absolute_top_impression_share,
            interactions, interaction_rate,
            cost_per_conversion_micros
        ) VALUES (
            ?, ?, ?,
            ?, ?, ?,
            ?, 0, ?, 0,
            0, 0, NULL,
            ?, ?, ?,
            NULL, NULL,
            0, 0, NULL
        )
        """,
        (
            date, campaign_id, customer_id,
            impressions, clicks, cost_micros,
            conversions, conversions,
            search_impression_share,
            search_budget_lost_impression_share,
            search_rank_lost_impression_share,
        ),
    )


def seed_ad_group(
    conn: sqlite3.Connection,
    *,
    ad_group_id: str,
    campaign_id: str,
    customer_id: str = "1234567890",
    name: str = "Test Ad Group",
    status: str = "ENABLED",
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO ad_groups (
            ad_group_id, campaign_id, customer_id, name, status,
            type, cpc_bid_micros, target_cpa_micros, target_roas,
            labels, first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, 'SEARCH_STANDARD', NULL, NULL, NULL, '[]', ?, ?)
        """,
        (ad_group_id, campaign_id, customer_id, name, status, _now(), _now()),
    )


def seed_keyword(
    conn: sqlite3.Connection,
    *,
    ad_group_id: str,
    criterion_id: str,
    campaign_id: str,
    customer_id: str = "1234567890",
    text: str = "test keyword",
    match_type: str = "EXACT",
    status: str = "ENABLED",
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO keywords (
            ad_group_id, criterion_id, campaign_id, customer_id,
            text, match_type, status, system_serving_status, approval_status,
            disapproval_reasons, cpc_bid_micros, final_urls,
            first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ELIGIBLE', 'APPROVED', '[]', NULL, NULL, ?, ?)
        """,
        (ad_group_id, criterion_id, campaign_id, customer_id, text, match_type, status, _now(), _now()),
    )


def seed_keyword_daily(
    conn: sqlite3.Connection,
    *,
    date: str,
    ad_group_id: str,
    criterion_id: str,
    campaign_id: str,
    customer_id: str = "1234567890",
    impressions: int = 0,
    clicks: int = 0,
    cost_micros: int = 0,
    conversions: float = 0.0,
    average_cpc_micros: int = 0,
    historical_quality_score: int | None = None,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO keyword_daily (
            date, ad_group_id, criterion_id, campaign_id, customer_id,
            impressions, clicks, cost_micros, conversions, conversions_value_micros,
            ctr, average_cpc_micros,
            historical_quality_score,
            historical_creative_quality_score,
            historical_landing_page_quality_score,
            historical_search_predicted_ctr,
            search_impression_share, search_rank_lost_impression_share
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, NULL, NULL, NULL, NULL, NULL)
        """,
        (
            date, ad_group_id, criterion_id, campaign_id, customer_id,
            impressions, clicks, cost_micros, conversions, average_cpc_micros,
            historical_quality_score,
        ),
    )


def seed_ad(
    conn: sqlite3.Connection,
    *,
    ad_group_id: str,
    ad_id: str,
    campaign_id: str,
    customer_id: str = "1234567890",
    status: str = "ENABLED",
    approval_status: str = "APPROVED",
    ad_strength: str = "EXCELLENT",
    ad_type: str = "RESPONSIVE_SEARCH_AD",
    final_urls: str = '["https://example.com/"]',
    policy_topics: str = "[]",
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO ads (
            ad_group_id, ad_id, campaign_id, customer_id,
            type, status, ad_strength, approval_status,
            review_status, policy_topics, final_urls,
            tracking_url_template, rsa_headlines, rsa_descriptions,
            rsa_path1, rsa_path2, first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'REVIEWED', ?, ?, NULL, '[]', '[]', NULL, NULL, ?, ?)
        """,
        (
            ad_group_id, ad_id, campaign_id, customer_id,
            ad_type, status, ad_strength, approval_status,
            policy_topics, final_urls,
            _now(), _now(),
        ),
    )


def seed_ad_daily(
    conn: sqlite3.Connection,
    *,
    date: str,
    ad_group_id: str,
    ad_id: str,
    campaign_id: str,
    customer_id: str = "1234567890",
    impressions: int = 100,
    clicks: int = 5,
    cost_micros: int = 5_000_000,
    conversions: float = 0.0,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO ad_daily (
            date, ad_group_id, ad_id, campaign_id, customer_id,
            impressions, clicks, cost_micros, conversions, ctr, average_cpc_micros
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0)
        """,
        (date, ad_group_id, ad_id, campaign_id, customer_id, impressions, clicks, cost_micros, conversions),
    )


def seed_search_term_daily(
    conn: sqlite3.Connection,
    *,
    date: str,
    ad_group_id: str,
    search_term: str,
    campaign_id: str,
    customer_id: str = "1234567890",
    impressions: int = 100,
    clicks: int = 1,
    cost_micros: int = 1_000_000,
    conversions: float = 0.0,
    ctr: float = 0.01,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO search_term_daily (
            date, ad_group_id, search_term, campaign_id, customer_id,
            matched_keyword_id, matched_keyword_text, matched_keyword_match_type,
            status, impressions, clicks, cost_micros, conversions, ctr
        ) VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, 'NONE', ?, ?, ?, ?, ?)
        """,
        (date, ad_group_id, search_term, campaign_id, customer_id, impressions, clicks, cost_micros, conversions, ctr),
    )


def seed_conversion_action(
    conn: sqlite3.Connection,
    *,
    conversion_action_id: str,
    customer_id: str = "1234567890",
    status: str = "ENABLED",
    last_conversion_date: str = "2026-04-09",
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO conversion_actions (
            conversion_action_id, customer_id, name, category, status, type,
            origin, primary_for_goal, include_in_conversions_metric,
            counting_type, click_through_lookback_window_days,
            view_through_lookback_window_days, default_value_micros,
            default_currency_code, last_conversion_date, first_seen_at, last_seen_at
        ) VALUES (?, ?, 'Form Submit', 'LEAD', ?, 'WEBPAGE', 'WEBSITE', 1, 1,
                  'ONE_PER_CLICK', 30, 1, 0, 'USD', ?, ?, ?)
        """,
        (conversion_action_id, customer_id, status, last_conversion_date, _now(), _now()),
    )


def seed_shared_set(
    conn: sqlite3.Connection,
    *,
    shared_set_id: str,
    customer_id: str = "1234567890",
    name: str = "Shared Negatives",
    set_type: str = "NEGATIVE_KEYWORDS",
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO shared_sets (
            shared_set_id, customer_id, name, type, status,
            member_count, reference_count, first_seen_at, last_seen_at
        ) VALUES (?, ?, ?, ?, 'ENABLED', 0, 1, ?, ?)
        """,
        (shared_set_id, customer_id, name, set_type, _now(), _now()),
    )


def seed_shared_criterion(
    conn: sqlite3.Connection,
    *,
    shared_set_id: str,
    criterion_id: str,
    text: str,
    match_type: str = "EXACT",
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO shared_criteria (
            shared_set_id, criterion_id, type, text, match_type,
            first_seen_at, last_seen_at
        ) VALUES (?, ?, 'KEYWORD', ?, ?, ?, ?)
        """,
        (shared_set_id, criterion_id, text, match_type, _now(), _now()),
    )


def seed_campaign_shared_set(
    conn: sqlite3.Connection,
    *,
    campaign_id: str,
    shared_set_id: str,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO campaign_shared_sets (
            campaign_id, shared_set_id, status, first_seen_at, last_seen_at
        ) VALUES (?, ?, 'ENABLED', ?, ?)
        """,
        (campaign_id, shared_set_id, _now(), _now()),
    )


def seed_change_event(
    conn: sqlite3.Connection,
    *,
    change_date_time: str,
    customer_id: str = "1234567890",
    resource_type: str = "CAMPAIGN",
    resource_name: str = "customers/1234567890/campaigns/111",
    change_type: str = "UPDATE",
    user_email: str | None = "user@example.com",
    client_type: str | None = "GOOGLE_ADS_WEB_CLIENT",
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO change_events (
            change_date_time, customer_id, resource_type, resource_name,
            change_type, changed_fields, old_resource_json, new_resource_json,
            user_email, client_type
        ) VALUES (?, ?, ?, ?, ?, '[]', NULL, NULL, ?, ?)
        """,
        (
            change_date_time, customer_id, resource_type, resource_name,
            change_type, user_email, client_type,
        ),
    )
