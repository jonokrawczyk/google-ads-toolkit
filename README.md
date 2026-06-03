# google-ads-toolkit

A Python toolkit and `gads` CLI for managing Google Ads accounts safely. It pulls account data into SQLite, runs deterministic diagnostics on top of that data, generates HTML and XLSX reports, and performs mutations that are dry-run by default and gated behind an explicit `--apply` flag.

The design is data-layer first: every metric, dimension, and event is pulled into a local SQLite database, and detectors, reports, and writers all read and write against that single database. Mutations never touch the live account unless you pass `--apply`.

Derived in part from [google-ads-api-developer-assistant](https://github.com/googleads/google-ads-api-developer-assistant) (Apache-2.0). See `reference/NOTICE`.

## Features

- **Pull**: GAQL queries against the Google Ads API, upserted into SQLite with per-run provenance and transactional loads.
- **Diagnose**: deterministic detectors (spend collapse, disapproved ads, conversion-tracking gaps, display-network leaks, search-term negatives, bid-strategy health, and more) that read SQLite and write findings rows.
- **Report**: HTML and XLSX readouts generated from the database, including a weekly performance readout and a negative-keyword audit.
- **Write**: mutation writers (campaigns, ad groups, keywords, responsive search ads, extensions, negatives, shared sets, customer match, offline conversions) that are dry-run by default and require `--apply` to execute.
- **Safety throughout**: secret and PII redaction, a mutation audit log, validate-before-execute against the real API, and a forbidden-pinning rule for responsive search ads.

## Install

From source:

```bash
git clone https://github.com/jonokrawczyk/google-ads-toolkit.git
cd google-ads-toolkit
python3 -m venv .venv
source .venv/bin/activate
pip install -e .[dev]
```

A PyPI release will be published later; for now install from source.

## Configuration

The toolkit loads credentials from `$CLIENT_DIR/.env`. `CLIENT_DIR` is the working directory for one Google Ads account. It is required: the toolkit never silently falls back to a default account.

```bash
export CLIENT_DIR=/path/to/client/
```

Copy `.env.example` to `$CLIENT_DIR/.env` and fill it in:

```
GOOGLE_ADS_DEVELOPER_TOKEN=...
GOOGLE_ADS_CLIENT_ID=...
GOOGLE_ADS_CLIENT_SECRET=...
GOOGLE_ADS_REFRESH_TOKEN=...
GOOGLE_ADS_CUSTOMER_ID=1234567890        # account you are operating on
GOOGLE_ADS_LOGIN_CUSTOMER_ID=0987654321  # optional MCC login
GOOGLE_ADS_API_VERSION=v21               # optional version pin
```

See `.env.example` for the full list, including the optional `GOOGLE_ADS_LINKED_CUSTOMER_ID`, `GOOGLE_ADS_DB_PATH`, and `GOOGLE_ADS_WAREHOUSE_DIR` overrides.

The SQLite database defaults to `$CLIENT_DIR/warehouse/google-ads/ads.db` and is created on first run. To rotate a refresh token, run `python scripts/refresh_oauth.py --env-file /path/to/client/.env`.

## Quickstart

```bash
export CLIENT_DIR=/path/to/client/

# Initialize the SQLite schema
gads db migrate

# Pull 90 days of account data
gads pull backfill --days 90

# Nightly incremental pull
gads pull daily-snapshot

# Run all deterministic detectors
gads diagnose all

# Scope a diagnosis to one campaign and write the findings to JSON
gads diagnose all --scope "Brand Search" --out warehouse/google-ads/diagnostics/brand.json

# Weekly readout (HTML)
gads report weekly --weeks 2 --out warehouse/google-ads/readouts/week-4.html

# Dry-run a campaign launch from a YAML spec (no writes hit the account)
gads write campaign launch --spec warehouse/google-ads/specs/campaign-launch.yaml

# Execute the launch (requires the explicit flag)
gads write campaign launch --spec warehouse/google-ads/specs/campaign-launch.yaml --apply
```

Spec file names (for example `campaign-launch.yaml` or `negatives.yaml`) are arbitrary; the writer reads whatever path you pass to `--spec`.

## Safety model

- **Dry-run is mandatory and default.** Every `write` command defaults to dry-run. The mutation pipeline lives in `write.base.MutationPlan`, and a writer that calls a mutate service outside that pipeline is a bug. Each writer ships a `test_no_mutate_without_apply` test that proves the real mutate method is never called without `--apply`.
- **`--apply` is the only gate to a live mutation.** Without it, the writer serializes the plan, runs the API's `validate_only=True` check, records a `dry_run` row in the audit log, and exits without mutating.
- **Validate before execute.** Every plan is checked against the live API in `validate_only` mode first. If the API rejects it, the run stops and records `validation_failed`.
- **Secret and PII redaction.** Developer tokens, client secrets, refresh tokens, OAuth tokens, and Customer Match email PII never land in logs, stdout, the database, or test output. Everything that leaves the package boundary passes through `util/secrets`. Customer Match emails are hashed in `util/hashing`; the raw email never persists.
- **Mutation audit log.** Every dry-run and every applied mutation writes a row to the `mutation_plans` table with the serialized (redacted) plan, status, and the resource names of mutated entities.
- **New campaigns default to PAUSED.** A spec must explicitly set `status: ENABLED` to launch live.
- **No RSA pinning.** Pinning headlines or descriptions on responsive search ads is forbidden by policy because it degrades optimization and Quality Score.

## CLI overview

The CLI groups commands under four verbs plus a `db` group:

| Group | What it does | API | DB |
|-------|--------------|-----|-----|
| `gads pull` | Fetch data via GAQL and upsert into SQLite (`backfill`, `daily-snapshot`, `hourly-pacing`, `negatives`, `account-meta`) | read | write |
| `gads diagnose` | Run deterministic detectors against SQLite, emit findings (`all`, plus scoped detectors) | none | read + write findings |
| `gads report` | Generate HTML / XLSX reports from SQLite (`weekly`, `negative-audit`) | none | read |
| `gads write` | Build, validate, and (with `--apply`) execute mutations (`campaign`, `negatives`, `shared-sets`, `customer-match`, `offline-conversions`, `keyword pause`, `budgets`) | mutate, only under `--apply` | write `mutation_plans` |
| `gads db` | Initialize and inspect the SQLite schema (`migrate`, `version`, `paths`) | none | write |

Run `gads --help` or `gads <group> --help` for the full command list and flags.

## Module layout

```
google_ads_toolkit/
  gaql/      # pure GAQL strings + row parsers (no API calls)
  pull/      # orchestrators: API -> SQLite, with transaction + provenance
  diagnose/  # deterministic detectors (read SQLite, write findings)
  report/    # HTML / JSON / XLSX generators (read SQLite only)
  write/     # mutation writers, all inheriting from write.base.MutationPlan
  db/        # schema.sql + migrate + upsert helpers
  util/      # ruff pre-flight, gaql_validate, hashing, secrets
reference/   # read-only Apache-2.0 example scripts from the Google plugin
```

See `ARCHITECTURE.md` for the design rationale, the database schema contract, and the mutation safety pipeline. `CLAUDE.md` documents the non-negotiable rails for AI agents operating the toolkit.

## Scope

Built for search and standard campaign management. It does not handle Shopping, Performance Max retail, Merchant Center, product feeds, video, hotel ads, or app campaigns.

## Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .[dev]
pytest
ruff check .
```

The test suite is the safety gate. Tests use mocks and fixtures, never live API calls. Every writer has a test asserting the mutate method is not called in dry-run, and every detector has a fixture-based test exercising its rule.

## License

MIT. See `LICENSE`. Portions are derived from Google's Apache-2.0 example scripts under `reference/`; see `reference/LICENSE` and `reference/NOTICE`.
