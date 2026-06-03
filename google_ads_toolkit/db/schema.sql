-- google-ads-toolkit SQLite schema
-- This file is the contract. Every puller writes against it. Every diagnoser
-- and reporter reads against it. To add a column or table: edit this file,
-- update the migration note at the bottom, and update every caller that
-- touches the affected shape in the same change.
--
-- Conventions:
--   - Dates: TEXT, 'YYYY-MM-DD'
--   - Datetimes: TEXT, ISO 8601 ('YYYY-MM-DDTHH:MM:SSZ')
--   - Money: INTEGER micros (1 USD = 1_000_000 micros)
--   - Percentages: REAL, 0.0-1.0 unless column says _percentage (then 0-100)
--   - Booleans: INTEGER (0/1)
--   - JSON blobs: TEXT
--   - Primary keys: always declared; composite PKs use (date, entity_id) on fact tables
--   - Upsert: use INSERT ... ON CONFLICT(pk) DO UPDATE SET ...
--
-- No foreign keys are declared (SQLite enforcement is opt-in and we don't
-- need referential integrity for analytics). The logical parent of every
-- row is documented in the comment above the table.

PRAGMA foreign_keys = OFF;
PRAGMA journal_mode = WAL;

-- ============================================================
-- DIMENSION TABLES (account structure)
-- ============================================================

-- One row per Google Ads account we pull
CREATE TABLE IF NOT EXISTS accounts (
  customer_id         TEXT PRIMARY KEY,
  descriptive_name    TEXT,
  currency_code       TEXT,
  time_zone           TEXT,
  auto_tagging_enabled INTEGER,
  test_account        INTEGER,
  manager             INTEGER,
  first_seen_at       TEXT NOT NULL,
  last_seen_at        TEXT NOT NULL
);

-- One row per campaign (structure only; metrics live in campaign_daily)
-- Parent: accounts.customer_id
CREATE TABLE IF NOT EXISTS campaigns (
  campaign_id                   TEXT PRIMARY KEY,
  customer_id                   TEXT NOT NULL,
  name                          TEXT,
  status                        TEXT,      -- ENABLED, PAUSED, REMOVED
  serving_status                TEXT,
  advertising_channel_type      TEXT,      -- SEARCH, DISPLAY, VIDEO, etc.
  advertising_channel_sub_type  TEXT,
  bidding_strategy_type         TEXT,
  bidding_strategy_id           TEXT,
  target_cpa_micros             INTEGER,
  target_roas                   REAL,
  maximize_conversions_target_cpa_micros INTEGER,
  manual_cpc_enhanced           INTEGER,
  budget_id                     TEXT,
  start_date                    TEXT,
  end_date                      TEXT,
  optimization_score            REAL,
  network_settings_target_google_search     INTEGER,
  network_settings_target_search_network    INTEGER,
  network_settings_target_content_network   INTEGER,
  network_settings_target_partner_search_network INTEGER,
  labels                        TEXT,      -- JSON array
  first_seen_at                 TEXT NOT NULL,
  last_seen_at                  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_campaigns_customer ON campaigns(customer_id);
CREATE INDEX IF NOT EXISTS idx_campaigns_status ON campaigns(status);

-- One row per campaign budget
-- Parent: accounts.customer_id
CREATE TABLE IF NOT EXISTS campaign_budgets (
  budget_id           TEXT PRIMARY KEY,
  customer_id         TEXT NOT NULL,
  name                TEXT,
  amount_micros       INTEGER,
  delivery_method     TEXT,  -- STANDARD, ACCELERATED
  period              TEXT,  -- DAILY, CUSTOM
  explicitly_shared   INTEGER,
  has_recommended_budget INTEGER,
  recommended_budget_amount_micros INTEGER,
  first_seen_at       TEXT NOT NULL,
  last_seen_at        TEXT NOT NULL
);

-- One row per ad group
-- Parent: campaigns.campaign_id
CREATE TABLE IF NOT EXISTS ad_groups (
  ad_group_id         TEXT PRIMARY KEY,
  campaign_id         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  name                TEXT,
  status              TEXT,
  type                TEXT,
  cpc_bid_micros      INTEGER,
  target_cpa_micros   INTEGER,
  target_roas         REAL,
  labels              TEXT,  -- JSON array
  first_seen_at       TEXT NOT NULL,
  last_seen_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ad_groups_campaign ON ad_groups(campaign_id);

-- One row per keyword criterion
-- Composite PK because criterion_id is only unique within ad_group
-- Parent: ad_groups.ad_group_id
CREATE TABLE IF NOT EXISTS keywords (
  ad_group_id       TEXT NOT NULL,
  criterion_id      TEXT NOT NULL,
  campaign_id       TEXT NOT NULL,
  customer_id       TEXT NOT NULL,
  text              TEXT,
  match_type        TEXT,  -- EXACT, PHRASE, BROAD
  status            TEXT,
  system_serving_status TEXT,
  approval_status   TEXT,
  disapproval_reasons TEXT,  -- JSON array
  cpc_bid_micros    INTEGER,
  final_urls        TEXT,  -- JSON array
  first_seen_at     TEXT NOT NULL,
  last_seen_at      TEXT NOT NULL,
  PRIMARY KEY (ad_group_id, criterion_id)
);

CREATE INDEX IF NOT EXISTS idx_keywords_campaign ON keywords(campaign_id);
CREATE INDEX IF NOT EXISTS idx_keywords_status ON keywords(status);
CREATE INDEX IF NOT EXISTS idx_keywords_text ON keywords(text);

-- One row per ad (RSA is the B2B SaaS workhorse; other types stored as JSON)
-- Parent: ad_groups.ad_group_id
CREATE TABLE IF NOT EXISTS ads (
  ad_group_id       TEXT NOT NULL,
  ad_id             TEXT NOT NULL,
  campaign_id       TEXT NOT NULL,
  customer_id       TEXT NOT NULL,
  type              TEXT,      -- RESPONSIVE_SEARCH_AD, EXPANDED_TEXT_AD, etc.
  status            TEXT,
  ad_strength       TEXT,      -- PENDING, NO_ADS, POOR, AVERAGE, GOOD, EXCELLENT
  approval_status   TEXT,      -- APPROVED, APPROVED_LIMITED, DISAPPROVED, etc.
  review_status     TEXT,
  policy_topics     TEXT,      -- JSON array of policy_topic objects
  final_urls        TEXT,      -- JSON array
  tracking_url_template TEXT,
  -- RSA-specific fields (null for other ad types)
  rsa_headlines     TEXT,      -- JSON array of {text, pinned_field, asset_id}
  rsa_descriptions  TEXT,      -- JSON array of {text, pinned_field, asset_id}
  rsa_path1         TEXT,
  rsa_path2         TEXT,
  first_seen_at     TEXT NOT NULL,
  last_seen_at      TEXT NOT NULL,
  PRIMARY KEY (ad_group_id, ad_id)
);

CREATE INDEX IF NOT EXISTS idx_ads_campaign ON ads(campaign_id);
CREATE INDEX IF NOT EXISTS idx_ads_approval ON ads(approval_status);

-- Ad extensions / assets (sitelinks, callouts, structured snippets, prices)
-- Parent: accounts.customer_id
CREATE TABLE IF NOT EXISTS extensions (
  feed_item_id      TEXT NOT NULL,   -- or asset_id in the asset-based system
  customer_id       TEXT NOT NULL,
  extension_type    TEXT,     -- SITELINK, CALLOUT, STRUCTURED_SNIPPET, PRICE, etc.
  status            TEXT,
  approval_status   TEXT,
  text_payload      TEXT,     -- JSON: the asset fields relevant to the extension type
  attached_entity_type TEXT,  -- CUSTOMER, CAMPAIGN, AD_GROUP
  attached_entity_id TEXT,
  first_seen_at     TEXT NOT NULL,
  last_seen_at      TEXT NOT NULL,
  PRIMARY KEY (feed_item_id, attached_entity_id)
);

CREATE INDEX IF NOT EXISTS idx_extensions_type ON extensions(extension_type);
CREATE INDEX IF NOT EXISTS idx_extensions_entity ON extensions(attached_entity_type, attached_entity_id);

-- Conversion actions
-- Parent: accounts.customer_id
CREATE TABLE IF NOT EXISTS conversion_actions (
  conversion_action_id  TEXT PRIMARY KEY,
  customer_id           TEXT NOT NULL,
  name                  TEXT,
  category              TEXT,       -- DEFAULT, PAGE_VIEW, PURCHASE, SIGNUP, LEAD, DOWNLOAD, etc.
  status                TEXT,       -- ENABLED, REMOVED, HIDDEN
  type                  TEXT,       -- AD_CALL, CLICK_TO_CALL, WEBPAGE, UPLOAD_CLICKS, etc.
  origin                TEXT,
  primary_for_goal      INTEGER,
  include_in_conversions_metric INTEGER,
  counting_type         TEXT,       -- ONE_PER_CLICK, MANY_PER_CLICK
  click_through_lookback_window_days INTEGER,
  view_through_lookback_window_days INTEGER,
  default_value_micros  INTEGER,
  default_currency_code TEXT,
  last_conversion_date  TEXT,
  first_seen_at         TEXT NOT NULL,
  last_seen_at          TEXT NOT NULL
);

-- Customer Match + other user lists
-- Parent: accounts.customer_id
CREATE TABLE IF NOT EXISTS user_lists (
  user_list_id          TEXT PRIMARY KEY,
  customer_id           TEXT NOT NULL,
  name                  TEXT,
  description           TEXT,
  type                  TEXT,       -- CRM_BASED, REMARKETING, LOGICAL, etc.
  membership_status     TEXT,       -- OPEN, CLOSED
  membership_life_span_days INTEGER,
  size_for_search       INTEGER,
  size_for_display      INTEGER,
  match_rate_percentage REAL,       -- 0-100 from eligible_for_search_match_rate
  upload_key_type       TEXT,       -- CONTACT_INFO, CRM_ID, MOBILE_ADVERTISING_ID
  data_source_type      TEXT,
  closing_reason        TEXT,
  first_seen_at         TEXT NOT NULL,
  last_seen_at          TEXT NOT NULL
);

-- Shared sets (negative keyword lists, placement exclusion lists)
-- Parent: accounts.customer_id
CREATE TABLE IF NOT EXISTS shared_sets (
  shared_set_id   TEXT PRIMARY KEY,
  customer_id     TEXT NOT NULL,
  name            TEXT,
  type            TEXT,     -- NEGATIVE_KEYWORDS, NEGATIVE_PLACEMENTS
  status          TEXT,
  member_count    INTEGER,
  reference_count INTEGER,
  first_seen_at   TEXT NOT NULL,
  last_seen_at    TEXT NOT NULL
);

-- Shared criterion members (negative keywords inside a shared set)
-- Parent: shared_sets.shared_set_id
CREATE TABLE IF NOT EXISTS shared_criteria (
  shared_set_id   TEXT NOT NULL,
  criterion_id    TEXT NOT NULL,
  type            TEXT,   -- KEYWORD, PLACEMENT
  text            TEXT,
  match_type      TEXT,
  first_seen_at   TEXT NOT NULL,
  last_seen_at    TEXT NOT NULL,
  PRIMARY KEY (shared_set_id, criterion_id)
);

-- Campaign → shared_set attachments
-- Parent: campaigns.campaign_id
CREATE TABLE IF NOT EXISTS campaign_shared_sets (
  campaign_id     TEXT NOT NULL,
  shared_set_id   TEXT NOT NULL,
  status          TEXT,
  first_seen_at   TEXT NOT NULL,
  last_seen_at    TEXT NOT NULL,
  PRIMARY KEY (campaign_id, shared_set_id)
);

-- ============================================================
-- NEGATIVE CRITERIA (account, campaign, ad group)
-- ============================================================
-- shared_sets / shared_criteria / campaign_shared_sets already exist above.
-- These 3 tables capture the OTHER three negative scopes that are NOT shared lists.

-- Account-level negatives (apply to every campaign in the account, no shared list).
-- Source: customer_negative_criterion GAQL resource.
CREATE TABLE IF NOT EXISTS customer_negative_criteria (
  criterion_id  TEXT PRIMARY KEY,
  customer_id   TEXT NOT NULL,
  type          TEXT,        -- KEYWORD, PLACEMENT, MOBILE_APP_CATEGORY, MOBILE_APPLICATION, YOUTUBE_CHANNEL, YOUTUBE_VIDEO
  text          TEXT,        -- keyword text, placement url, app id, channel id, video id (whichever applies)
  match_type    TEXT,        -- EXACT, PHRASE, BROAD (only for KEYWORD type; NULL otherwise)
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL
);

-- Campaign-level direct negatives (campaign_criterion with negative=TRUE).
-- Source: campaign_criterion GAQL resource where negative=TRUE.
-- Parent: campaigns.campaign_id
CREATE TABLE IF NOT EXISTS campaign_negative_criteria (
  campaign_id   TEXT NOT NULL,
  criterion_id  TEXT NOT NULL,
  type          TEXT,        -- KEYWORD, PLACEMENT, etc.
  text          TEXT,
  match_type    TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,
  PRIMARY KEY (campaign_id, criterion_id)
);

-- Ad-group-level direct negatives (ad_group_criterion with negative=TRUE).
-- Source: ad_group_criterion GAQL resource where negative=TRUE.
-- Parent: ad_groups.ad_group_id
CREATE TABLE IF NOT EXISTS ad_group_negative_criteria (
  ad_group_id   TEXT NOT NULL,
  campaign_id   TEXT NOT NULL,
  criterion_id  TEXT NOT NULL,
  type          TEXT,
  text          TEXT,
  match_type    TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,
  PRIMARY KEY (ad_group_id, criterion_id)
);

-- ============================================================
-- DAILY FACT TABLES (metrics)
-- ============================================================
-- Composite PK of (date, entity_id) — upsert idempotent on backfill.
-- All metrics from GAQL `metrics.*`. Cost is micros. Conversions REAL.

CREATE TABLE IF NOT EXISTS campaign_daily (
  date                              TEXT NOT NULL,
  campaign_id                       TEXT NOT NULL,
  customer_id                       TEXT NOT NULL,
  impressions                       INTEGER,
  clicks                            INTEGER,
  cost_micros                       INTEGER,
  conversions                       REAL,
  conversions_value_micros          INTEGER,
  all_conversions                   REAL,
  view_through_conversions          REAL,
  ctr                               REAL,      -- 0-1
  average_cpc_micros                INTEGER,
  average_cpm_micros                INTEGER,
  search_impression_share           REAL,      -- 0-1, NULL if withheld
  search_budget_lost_impression_share REAL,
  search_rank_lost_impression_share REAL,
  search_top_impression_share       REAL,
  search_absolute_top_impression_share REAL,
  interactions                      INTEGER,
  interaction_rate                  REAL,
  cost_per_conversion_micros        INTEGER,
  PRIMARY KEY (date, campaign_id)
);

CREATE INDEX IF NOT EXISTS idx_campaign_daily_date ON campaign_daily(date);
CREATE INDEX IF NOT EXISTS idx_campaign_daily_campaign ON campaign_daily(campaign_id);

CREATE TABLE IF NOT EXISTS ad_group_daily (
  date                TEXT NOT NULL,
  ad_group_id         TEXT NOT NULL,
  campaign_id         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  impressions         INTEGER,
  clicks              INTEGER,
  cost_micros         INTEGER,
  conversions         REAL,
  conversions_value_micros INTEGER,
  ctr                 REAL,
  average_cpc_micros  INTEGER,
  PRIMARY KEY (date, ad_group_id)
);

CREATE INDEX IF NOT EXISTS idx_ad_group_daily_date ON ad_group_daily(date);
CREATE INDEX IF NOT EXISTS idx_ad_group_daily_campaign ON ad_group_daily(campaign_id);

CREATE TABLE IF NOT EXISTS keyword_daily (
  date                      TEXT NOT NULL,
  ad_group_id               TEXT NOT NULL,
  criterion_id              TEXT NOT NULL,
  campaign_id               TEXT NOT NULL,
  customer_id               TEXT NOT NULL,
  impressions               INTEGER,
  clicks                    INTEGER,
  cost_micros               INTEGER,
  conversions               REAL,
  conversions_value_micros  INTEGER,
  ctr                       REAL,
  average_cpc_micros        INTEGER,
  historical_quality_score  INTEGER,
  historical_creative_quality_score      INTEGER,
  historical_landing_page_quality_score  INTEGER,
  historical_search_predicted_ctr        INTEGER,
  search_impression_share   REAL,
  search_rank_lost_impression_share REAL,
  PRIMARY KEY (date, ad_group_id, criterion_id)
);

CREATE INDEX IF NOT EXISTS idx_keyword_daily_date ON keyword_daily(date);
CREATE INDEX IF NOT EXISTS idx_keyword_daily_campaign ON keyword_daily(campaign_id);
CREATE INDEX IF NOT EXISTS idx_keyword_daily_qs ON keyword_daily(historical_quality_score);

CREATE TABLE IF NOT EXISTS ad_daily (
  date                TEXT NOT NULL,
  ad_group_id         TEXT NOT NULL,
  ad_id               TEXT NOT NULL,
  campaign_id         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  impressions         INTEGER,
  clicks              INTEGER,
  cost_micros         INTEGER,
  conversions         REAL,
  ctr                 REAL,
  average_cpc_micros  INTEGER,
  PRIMARY KEY (date, ad_group_id, ad_id)
);

-- Search term report (search_term_view)
-- Composite PK uses ad_group_id + search_term because the same term can show
-- up in multiple ad groups
CREATE TABLE IF NOT EXISTS search_term_daily (
  date                TEXT NOT NULL,
  ad_group_id         TEXT NOT NULL,
  search_term         TEXT NOT NULL,
  campaign_id         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  matched_keyword_id  TEXT,
  matched_keyword_text TEXT,
  matched_keyword_match_type TEXT,
  status              TEXT,     -- NONE, ADDED, EXCLUDED, ADDED_EXCLUDED, UNKNOWN
  impressions         INTEGER,
  clicks              INTEGER,
  cost_micros         INTEGER,
  conversions         REAL,
  ctr                 REAL,
  PRIMARY KEY (date, ad_group_id, search_term)
);

CREATE INDEX IF NOT EXISTS idx_search_term_daily_date ON search_term_daily(date);
CREATE INDEX IF NOT EXISTS idx_search_term_daily_status ON search_term_daily(status);
CREATE INDEX IF NOT EXISTS idx_search_term_daily_campaign ON search_term_daily(campaign_id);

-- Extension / asset performance
CREATE TABLE IF NOT EXISTS extension_daily (
  date                TEXT NOT NULL,
  feed_item_id        TEXT NOT NULL,
  attached_entity_id  TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  extension_type      TEXT,
  impressions         INTEGER,
  clicks              INTEGER,
  cost_micros         INTEGER,
  ctr                 REAL,
  PRIMARY KEY (date, feed_item_id, attached_entity_id)
);

-- Audience (user_list) performance on ad_group_criterion
CREATE TABLE IF NOT EXISTS audience_daily (
  date                TEXT NOT NULL,
  criterion_id        TEXT NOT NULL,   -- ad_group_criterion.criterion_id of the audience
  ad_group_id         TEXT NOT NULL,
  campaign_id         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  user_list_id        TEXT,
  bid_modifier        REAL,
  impressions         INTEGER,
  clicks              INTEGER,
  cost_micros         INTEGER,
  conversions         REAL,
  PRIMARY KEY (date, ad_group_id, criterion_id)
);

-- Segment-sliced campaign perf for geo/device/daypart (optional, kept flat)
CREATE TABLE IF NOT EXISTS campaign_segmented_daily (
  date                TEXT NOT NULL,
  campaign_id         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  segment_type        TEXT NOT NULL,   -- device, geo, hour, day_of_week
  segment_value       TEXT NOT NULL,
  impressions         INTEGER,
  clicks              INTEGER,
  cost_micros         INTEGER,
  conversions         REAL,
  PRIMARY KEY (date, campaign_id, segment_type, segment_value)
);

-- ============================================================
-- EVENT TABLES
-- ============================================================

-- From change_event / change_status (audit trail)
CREATE TABLE IF NOT EXISTS change_events (
  change_date_time    TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  resource_type       TEXT,      -- CAMPAIGN, AD_GROUP, KEYWORD, AD, etc.
  resource_name       TEXT,
  change_type         TEXT,      -- CREATE, UPDATE, REMOVE
  changed_fields      TEXT,      -- JSON list of changed field names
  old_resource_json   TEXT,      -- JSON snapshot pre-change (if available)
  new_resource_json   TEXT,      -- JSON snapshot post-change
  user_email          TEXT,
  client_type         TEXT,
  PRIMARY KEY (change_date_time, customer_id, resource_name, change_type)
);

CREATE INDEX IF NOT EXISTS idx_change_events_datetime ON change_events(change_date_time);
CREATE INDEX IF NOT EXISTS idx_change_events_resource ON change_events(resource_name);

-- Captured whenever an ad transitions into a non-approved state
CREATE TABLE IF NOT EXISTS disapproval_events (
  detected_at         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  ad_group_id         TEXT NOT NULL,
  ad_id               TEXT NOT NULL,
  previous_approval_status TEXT,
  new_approval_status TEXT,
  policy_topics       TEXT,      -- JSON
  PRIMARY KEY (detected_at, ad_group_id, ad_id)
);

-- Hourly pacing snapshots from pull/hourly_pacing.py
CREATE TABLE IF NOT EXISTS pacing_events (
  captured_at         TEXT NOT NULL,
  campaign_id         TEXT NOT NULL,
  customer_id         TEXT NOT NULL,
  budget_id           TEXT,
  daily_budget_micros INTEGER,
  cost_today_micros   INTEGER,
  pacing_ratio        REAL,      -- cost_today / (daily_budget * hours_elapsed / 24)
  delivery_status     TEXT,      -- AD_SERVING, NOT_SERVING, LIMITED, etc.
  PRIMARY KEY (captured_at, campaign_id)
);

-- ============================================================
-- ANALYSIS / PROVENANCE TABLES
-- ============================================================

-- Findings emitted by diagnose/*.py — the bridge to self-optimization
CREATE TABLE IF NOT EXISTS findings (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  detected_at         TEXT NOT NULL,
  detector            TEXT NOT NULL,   -- e.g. spend_collapse, quality_score_rot
  severity            TEXT NOT NULL,   -- critical, high, medium, low, info
  scope               TEXT,            -- e.g. a campaign name tag or funnel stage - filter tag
  entity_type         TEXT,            -- account, campaign, ad_group, keyword, ad, search_term
  entity_id           TEXT,
  entity_name         TEXT,            -- denormalized for quick reading
  customer_id         TEXT,
  summary             TEXT NOT NULL,
  details             TEXT,            -- JSON: whatever the detector wants to attach
  recommended_action  TEXT,            -- JSON: {writer: "negatives", args: {...}}
  status              TEXT NOT NULL DEFAULT 'new',  -- new, acknowledged, applied, dismissed, stale
  acknowledged_at     TEXT,
  applied_mutation_plan_id INTEGER,    -- FK-ish to mutation_plans.id when closed
  dismissed_reason    TEXT
);

CREATE INDEX IF NOT EXISTS idx_findings_status ON findings(status);
CREATE INDEX IF NOT EXISTS idx_findings_detected ON findings(detected_at);
CREATE INDEX IF NOT EXISTS idx_findings_detector ON findings(detector);
CREATE INDEX IF NOT EXISTS idx_findings_scope ON findings(scope);
CREATE INDEX IF NOT EXISTS idx_findings_severity ON findings(severity);
CREATE INDEX IF NOT EXISTS idx_findings_entity ON findings(entity_type, entity_id);

-- Provenance of every pull run
CREATE TABLE IF NOT EXISTS pull_runs (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at          TEXT NOT NULL,
  ended_at            TEXT,
  puller              TEXT NOT NULL,   -- daily_snapshot, backfill, hourly_pacing
  customer_id         TEXT,
  date_range_start    TEXT,
  date_range_end      TEXT,
  rows_written        INTEGER DEFAULT 0,
  tables_touched      TEXT,            -- JSON array of table names
  api_version         TEXT,
  status              TEXT NOT NULL,   -- running, success, partial, failed
  error               TEXT,            -- redacted error message
  duration_ms         INTEGER
);

CREATE INDEX IF NOT EXISTS idx_pull_runs_puller ON pull_runs(puller);
CREATE INDEX IF NOT EXISTS idx_pull_runs_status ON pull_runs(status);

-- Every mutation plan (dry-run or applied). The bridge from findings to execution.
CREATE TABLE IF NOT EXISTS mutation_plans (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at          TEXT NOT NULL,
  writer              TEXT NOT NULL,   -- e.g. negatives, customer_match, campaign_launch
  customer_id         TEXT,
  plan_yaml           TEXT NOT NULL,   -- the generated YAML, secrets redacted
  plan_hash           TEXT,            -- sha256 of plan_yaml for dedupe
  source_finding_id   INTEGER,         -- findings.id if this plan closes a finding
  source_spec_path    TEXT,            -- warehouse/google-ads/specs/... when spec-driven
  validate_only_status TEXT,           -- passed, failed, skipped
  validate_only_errors TEXT,           -- JSON list of partial_failure errors
  applied             INTEGER NOT NULL DEFAULT 0,  -- 0 = dry_run, 1 = applied
  applied_at          TEXT,
  apply_status        TEXT,            -- dry_run, applied, applied_with_errors, validation_failed, deferred
  apply_errors        TEXT,            -- JSON
  mutated_resource_names TEXT,         -- JSON array of resource_name strings returned by the API
  api_version         TEXT,
  operator            TEXT             -- 'cli' / 'agent:<name>' / 'cron'
);

CREATE INDEX IF NOT EXISTS idx_mutation_plans_writer ON mutation_plans(writer);
CREATE INDEX IF NOT EXISTS idx_mutation_plans_status ON mutation_plans(apply_status);
CREATE INDEX IF NOT EXISTS idx_mutation_plans_created ON mutation_plans(created_at);

-- ============================================================
-- MIGRATIONS
-- ============================================================
-- When you add a column or table, add a row to schema_versions with a note.
-- migrate.py reads the latest version and runs any additive ALTERs in between.
-- For v0.1 there's just the initial schema.
CREATE TABLE IF NOT EXISTS schema_versions (
  version         INTEGER PRIMARY KEY,
  applied_at      TEXT NOT NULL,
  note            TEXT
);

INSERT OR IGNORE INTO schema_versions (version, applied_at, note)
VALUES (1, datetime('now'), 'initial schema — accounts through mutation_plans');

INSERT OR IGNORE INTO schema_versions (version, applied_at, note)
VALUES (2, datetime('now'), 'add customer_negative_criteria, campaign_negative_criteria, ad_group_negative_criteria');
