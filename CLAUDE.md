# google-ads-toolkit — agent rails

This file is the contract every AI agent working in this package MUST follow. If you are an agent and you are about to write code in this package, read this file first, no exceptions.

Portions of this package are derived from https://github.com/googleads/google-ads-api-developer-assistant (Apache-2.0). Where behaviors are explicitly copied, the upstream source is noted. Apache headers are preserved verbatim on any file that was copied.

## What this toolkit is

A Python package that manages a Google Ads account end-to-end — search and standard campaigns, no ecommerce, no Shopping, no Merchant Center, no video. Each invocation is scoped to one account via the `CLIENT_DIR` environment variable.

The toolkit has four verbs, one per subcommand group:

| Verb | What it does | Touches API? | Touches DB? |
|------|--------------|--------------|-------------|
| `pull` | Fetches data via GAQL and upserts rows into SQLite | yes (read) | yes (write) |
| `diagnose` | Runs deterministic detectors against SQLite, emits findings | no | yes (read + finding writes) |
| `report` | Generates HTML / JSON reports from SQLite | no | yes (read) |
| `write` | Builds a mutation plan, validates it, executes if `--apply` is passed | yes (mutate, only under `--apply`) | yes (write, mutation_plans) |

Everything funnels through `sqlite3` — the SQLite DB is the contract. GAQL queries and detectors do not share data structures; they share rows in the DB.

## Non-negotiables

### 1. Authentication

- Load credentials from `CLIENT_DIR/.env` via `google_ads_toolkit.config`. Never from `~/google-ads.yaml`, never from a global keyring, never from `GoogleAdsClient.load_from_storage()`.
- The shim that builds a `GoogleAdsClient` lives in `google_ads_toolkit/client.py`. Every other module imports from there. Do not re-implement client construction.
- Required env vars: `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_REFRESH_TOKEN`, `GOOGLE_ADS_CUSTOMER_ID`. Optional: `GOOGLE_ADS_LOGIN_CUSTOMER_ID` (MCC login), `GOOGLE_ADS_LINKED_CUSTOMER_ID`. See `.env.example`.
- If `CLIENT_DIR` is not set, fail loudly. Never silently fall back to a default account.

### 2. No secrets, ever

- Never print, log, write to file, or include in an exception message: `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_REFRESH_TOKEN`, hashed or unhashed Customer Match PII, or any OAuth token.
- Use `google_ads_toolkit.util.secrets.redact(obj)` on anything that leaves the package boundary (stdout, log file, sqlite `mutation_plans.plan_yaml`, pytest output).
- Customer Match email hashing happens in `util/hashing.py`. The hashed email is the only form that goes over the wire or into a mutation plan. The raw email never persists anywhere.

### 3. GAQL rules (ported from the Google plugin's `GEMINI.md`)

Every query in `gaql/*.py` must satisfy these before you commit it:

1. **No `OR`.** Use `IN (a, b, c)` instead. The Google Ads API rejects `OR` in GAQL.
2. **Every field in `WHERE` must be in `SELECT`,** except `segments.date` and other core date segments. Put it in the SELECT even if the caller will drop the column.
3. **Date segments require `DURING` or `BETWEEN`.** `segments.date` queries must declare a range.
4. **`ORDER BY` fields must be in `SELECT`.**
5. **`click_view` queries require a single-day filter** (`segments.date = 'YYYY-MM-DD'`).
6. **`change_status` queries require `BETWEEN` on `change_status.last_change_date_time`** and `LIMIT` ≤ 10000.
7. **`policy_summary` queries select the parent, never sub-fields.** Policy topics are walked in Python after fetch, not in GAQL.
8. **No sub-fields of repeated messages.** `ad_group_ad.ad.responsive_search_ad.headlines` is illegal as a select field; fetch the parent and walk in Python.
9. **Metadata (`google_ads_field`) queries use unprefixed field names** — `name`, not `google_ads_field.name`. They also have no `FROM` clause.

Before committing a new GAQL query, dry-run it through `google_ads_toolkit.util.gaql_validate.validate(query)` which calls the API with `validate_only=true`. Add a fixture to `tests/fixtures/gaql_mocks/<report>.json` for the parsed-row shape.

### 4. Dry-run is the default for every writer

Every module under `google_ads_toolkit/write/` must inherit from `write.base.MutationPlan`. The base class enforces the pipeline:

1. Build the mutate request (no API call yet).
2. Serialize the request to YAML, redact secrets, print to stdout and write to `mutation_plans.plan_yaml`.
3. Run `validate_only=True` against the real service.
4. If `validate_only` failed: log the error, mark `mutation_plans.status='validation_failed'`, exit non-zero.
5. If the caller did NOT pass `--apply`: exit 0 with `status='dry_run'`.
6. If the caller DID pass `--apply`: call the real mutate, log the result to `mutation_plans.status='applied'` (or `'applied_with_errors'`), and return.

A writer module that calls `service.mutate_*` outside of this pipeline is a bug. Every writer has a pytest named `test_no_mutate_without_apply` that asserts the pipeline is honored.

### 5. The SQLite schema is the contract

- `google_ads_toolkit/db/schema.sql` is the single source of truth for table structure.
- To add a column or a table: edit `schema.sql`, add a migration note, and update every puller and reader that touches it in the same PR.
- Use `db.migrate.apply(db_path)` to initialize a DB. It is idempotent — running it against an existing DB is a no-op plus any additive migrations.
- Every puller writes inside a single transaction per run. Dimension rows upsert on primary key. Fact rows (`*_daily`) upsert on composite PK (`date`, `<entity>_id`).
- Every `pull` run writes a provenance row to `pull_runs` (started_at, ended_at, puller, customer_id, rows_written, status, error). No exceptions.
- Every `write` dry-run or apply writes a row to `mutation_plans` (plan_yaml, status, validate_only_errors, apply_errors, mutated_resource_names). No exceptions.

### 6. `ruff` is a pre-flight gate on every generated mutation script

The upstream plugin runs `ruff --fix` on every Python file it generates into `saved/code/` before saving. We inherit that gate. When a writer generates a saved script (e.g., `saved/code/launch_campaign.py` for the user to inspect), `util.ruff.fix_or_raise(path)` must be called before the path is returned to the caller. If ruff is not on PATH, raise — do not silently skip.

### 7. Reference code is read-only

`reference/api_examples/` contains scripts copied verbatim from the Apache-2.0 Google plugin. Do not edit them. They're a grep corpus. When writing new code, prefer to grep this directory for patterns (service name, request shape, error handling) before inventing.

### 8. Logging and observability

- Use `rich.console.Console` for terminal output.
- Use the standard library `logging` module for structured logs. The CLI root sets up logging with the `secrets.redact` filter attached.
- Never log raw API responses. Log the resource name, not the payload.

### 9. Testing

Every module under `gaql/`, `diagnose/`, `pull/`, `report/`, `write/` ships with a pytest. Tests use fixtures, never the live API.

- `gaql/*.py` tests: given a canned API response (`tests/fixtures/gaql_mocks/<report>.json`), `parse_row` yields the expected rows.
- `pull/*.py` tests: monkeypatch `client.py` to return a fake stream, assert row counts in sqlite after `pull` runs.
- `diagnose/*.py` tests: seed an in-memory SQLite DB with fixture rows, run the detector, assert `findings` rows.
- `report/*.py` tests: seed an in-memory DB, render, assert HTML contains expected values.
- `write/*.py` tests: `test_no_mutate_without_apply` asserts mutate is not called in dry-run; `test_apply_calls_mutate` asserts it is called with `--apply`.

### 10. Scope discipline

This toolkit is B2B SaaS only. Do not add modules for: Shopping campaigns, Performance Max retail, Merchant Center, product feeds, video/TrueView, hotel ads, app campaigns. If a ticket asks for one, push back.

### 11. RSA pinning is forbidden

Do not pin headlines or descriptions on Responsive Search Ads. No `pinned_field` on any asset, ever. This is a hard rule, not a default.

- When generating ad-copy markdown or YAML specs, do not emit `pinned_field`. Do not include "Pin H1 to position 1" or any soft/hard pin guidance in copy briefs.
- When cloning a campaign template, strip `pinned_field` lines before writing the new spec.
- Pre-apply check (dry-run): if any RSA in the spec has `pinned_field` set, fail the dry-run with a clear error. The writer in `write/rsas.py` still mechanically applies `pinned_field` if present — that is intentional API surface for emergencies, not policy. Policy is enforced upstream in spec generation and validation.

**Why:** pins reduce Google's optimization space and degrade Quality Score. Let Google rotate headlines and descriptions freely.

## GAQL validate-before-act protocol

Before your first GAQL query of a session, you MUST verify the API version. Ported from the Google plugin §1.3:

1. WebFetch https://developers.google.com/google-ads/api/docs/release-notes
2. Identify the latest MAJOR stable version (e.g., `v23`).
3. Present the URL + version to the user and wait for confirmation.
4. Lock the version for the session — pass it explicitly to `GoogleAdsClient` constructors via the `version=` kwarg.
5. If the user overrides, the user wins.

The toolkit defaults `GOOGLE_ADS_API_VERSION=v21` in `.env.example` but this field must be validated against the live release notes on each session.

## Conversion troubleshooting sub-context

When the task involves conversions (debugging `NO_CONVERSION_ACTION_FOUND`, `CLICK_NOT_FOUND`, `CONVERSION_PRECEDES_EVENT`, offline conversion upload failures), also read the port of the conversions sub-context at `reference/conversions-context.md`. It covers proto-plus inspection patterns and the standard diagnostic workflow.

## File layout (what each directory is for)

```
google_ads_toolkit/
  gaql/          # pure GAQL strings + parse_row functions (no API calls)
  pull/          # orchestrators: call API, upsert to sqlite, log to pull_runs
  diagnose/      # deterministic detectors: read sqlite, write findings
  report/        # output generators: read sqlite, render HTML/JSON/YAML
  write/         # dry-run-gated mutation writers, MutationPlan base class
  db/            # schema.sql + migrate + upsert helpers + read helpers
  util/          # ruff, gaql_validate, hashing, secrets
reference/       # read-only: api_examples from Google plugin (Apache 2.0)
tests/
  fixtures/
    gaql_mocks/  # one JSON fixture per gaql/ module
```

## Red flags (if you're about to do one of these, stop)

- Writing a mutate call without going through `write.base.MutationPlan`
- Logging a value that came from `os.environ["GOOGLE_ADS_*"]`
- Reading `~/google-ads.yaml` or calling `load_from_storage()`
- Writing GAQL with `OR`
- Using `segments.date` without a `DURING` or `BETWEEN`
- Committing a `.db` file (the `.gitignore` catches it but don't test the net)
- Hardcoding a customer_id
- Adding a dependency on Shopping / Merchant / video / app services
- Editing anything under `reference/api_examples/`
- Silently catching `GoogleAdsException`

If you're unsure whether a change is in scope, re-read this file. If it's still unclear, leave a comment in `mutation_plans` with `status='deferred_unclear_scope'` and raise it with the user.
