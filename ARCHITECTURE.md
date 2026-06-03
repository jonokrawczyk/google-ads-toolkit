# google-ads-toolkit: architecture

This is a Python package that wraps Google's Ads API into a safe, auditable CLI for managing ad accounts. It is designed to be reusable across any number of accounts; each invocation is scoped to one account via `CLIENT_DIR`.

## The problem it solves

Google Ads has a large API with roughly 100 resource types. Two failure modes the design is paranoid about:

1. **Accidentally mutating production.** Any write operation can blow a budget, pause the wrong campaign, or upload data that hurts performance. The goal is a system where mutations are physically impossible without a dedicated opt-in flag.
2. **Credential and PII leakage.** The API uses OAuth refresh tokens plus a developer token. Customer Match features upload hashed email lists. The goal is a system where secrets and PII can not accidentally land in logs, git, or test fixtures.

## Architecture at 30,000 feet

Three layers, each a directory under `google_ads_toolkit/`:

```
pull/      -- READ from Google Ads API -> write to local SQLite
diagnose/  -- READ from SQLite -> write "findings" rows to SQLite
write/     -- READ specs + findings -> mutate Google Ads API (gated)
```

The **SQLite database** (`db/schema.sql`, 28 tables) is the contract between layers. Every module reads and writes against it. Think of it as an ETL warehouse for one ad account. Tables break into:

- **Dimensions**: `campaigns`, `ad_groups`, `keywords`, `ads` -- what exists in the account
- **Daily facts**: `campaign_daily`, `keyword_daily`, `search_term_daily` -- time-series metrics
- **Events**: `change_events` (who changed what), `recommendations` (Google's suggestions)
- **`findings`**: diagnoser output -- "this campaign has a spend collapse", "this keyword is burning money"
- **`mutation_plans`**: audit log of every write operation, dry-run or real, with timestamps, the YAML plan, and which findings it closed
- **`pull_runs`**: provenance for every ETL run (which module, start/end, row counts, status)

## Layer 1: `pull/` -- data sync

`gads pull backfill --days 90` and `gads pull daily-snapshot` run Google's query language (GAQL) against 13 different resource types and load them into SQLite. The puller handles:

- **Transactional loads**: one sqlite connection per run, `BEGIN` at start, `COMMIT` at end, rollback on hard failure. Soft failures log and continue.
- **Retries**: 3 attempts with 2/4/8s backoff on `UNAVAILABLE` / `DEADLINE_EXCEEDED` / `RESOURCE_EXHAUSTED`. The retry check reads gRPC status codes by *name* so the module is importable in tests without the Google SDK installed.
- **Special cases**: `recommendations` loads into the `findings` table (they are basically pre-computed diagnoses). `change_history` goes to `change_events` with extra error handling because the API is flaky. `audiences` needs two queries joined together.
- **Separation of time-series vs static config**: account metadata (currency, time zone, manager flag) is static and should not be in the nightly loop. That is `gads pull account-meta`, a separate one-shot command.

Result: after a backfill, you have 90 days of campaign, keyword, search-term, and spend data in local SQLite, plus the change log and Google's own recommendations.

## Layer 2: `diagnose/` -- rules-based anomaly detection

`gads diagnose all` runs 16 detectors against the SQLite data and writes findings. Examples of what the detectors look for:

- **Spend collapse**: campaign spend dropped more than N% week-over-week
- **Disapproved ads**: ads Google blocked
- **Conversion tracking gap**: account reports clicks but no conversions in N days
- **Display network leak**: search campaigns accidentally running on the display network (a common money-waster)
- **Negative keyword cannibalization**: a broad-match keyword in one campaign is eating a more-specific keyword in another
- **Search-term negatives**: the search query report has terms you should add as negative keywords
- **Bidding health**: bid strategy misconfigurations

Each finding is a row in the `findings` table with a type, severity, affected resource, and suggested fix. Findings are the bridge to Layer 3: you can close the loop by generating a mutation from a finding.

## Layer 3: `write/` -- the mutate layer with safety rails

This is where the safety engineering lives. Every writer inherits from `MutationPlan` in `write/base.py`, which enforces a fixed pipeline:

1. **`load_spec`** -- read a YAML file (e.g. `campaign-launch.yaml`) describing what to do
2. **`validate_spec`** -- JSON Schema check against `write/schemas/*.json`
3. **`build_operations`** -- translate the spec into Google Ads API `MutateOperation` protos
4. **`validate_only=True`** -- first, call the API's dry-run mode. If it rejects, stop.
5. **Gate check**: `if not --apply: write mutation_plans row, exit`
6. **`execute_mutate`** -- only reached with `--apply`. The real API call happens here.
7. **Post-hoc**: write resource names of mutated entities back to `mutation_plans`

Every CLI write command defaults `--apply=False`. You can not forget. Even if you do, `base.py::MutationPlan.run()` refuses to call the mutate method. Every test has a `test_no_mutate_without_apply` that proves the gate holds by mocking the API and asserting the real method was never called (or was called with `validate_only=True`).

The writers:

| Writer | What it does |
|---|---|
| **`campaign_launcher`** | Compose writer -- reads one YAML file and launches a whole campaign: budget -> campaign -> ad groups -> keywords -> Responsive Search Ads (RSAs) -> extensions, in dependency order |
| **`campaigns`** (`CampaignWriter`) | Create/update one campaign. **Safety rail: new campaigns default to `PAUSED`.** The spec must explicitly say `status: ENABLED` to launch live. |
| **`ad_groups`** | Ad groups within a campaign |
| **`keywords`** | Keywords with match type (exact/phrase/broad) |
| **`rsa`** | Responsive Search Ads -- headlines + descriptions Google auto-combines |
| **`extensions`** | Sitelinks, callouts, structured snippets (extra bits under a search ad) |
| **`pause`** | Pause a running campaign immediately |
| **`negatives`** | Add negative keywords (words you never want to show for) at the campaign or shared-set level |
| **`shared_sets`** | Create/update/attach/detach shared negative lists across campaigns |
| **`customer_match`** | Upload hashed email lists to Google Ads for audience targeting |
| **`offline_conversions`** | Report offline conversions back to Google Ads (e.g., a CRM deal closed from a click) so bidding can optimize |

Two writers have shapes worth explaining:

**`customer_match`** uses Google's "Long-Running Operation" API. You create a job, add operations, run it, then poll until it finishes. It does not fit the standard pipeline cleanly (there is no `validate_only`), so it fully overrides `run()` -- but it still writes the `mutation_plans` row, still refuses without `--apply`, still redacts emails everywhere, and still bounds the poll with capped backoff. Note the gotcha: the override must pass `scrub_emails=True` on every path that emits a plan, including any delegation back to `super().run()`.

**`offline_conversions`** reads a CRM CSV (one row per closed deal with a `gclid` -- the click ID Google assigned when the prospect first arrived), uploads via `ClickConversionUploadService`, and needs dedupe across runs. The dedupe trick: it stores only a 4-character prefix of each uploaded gclid in `mutation_plans.mutated_resource_names`, never the full ID. This gives privacy (a gclid is PII-adjacent) at the cost of possible prefix collisions (two different gclids hashing to the same 4 chars). That tradeoff is intentional and documented at the dedupe site. The dedupe query also filters on `customer_id` so that gclids from one account never bleed into another account's dedupe set.

## The CLI

Everything lives under one entry point: `gads` (a Python script). Structure:

```
gads pull       backfill | daily-snapshot | hourly-pacing | negatives | account-meta
gads diagnose   all | spend-collapse | disapprovals | sqr-negatives | ...
gads report     weekly | negative-audit                  # HTML / XLSX readouts
gads write      campaign launch --spec campaign-launch.yaml [--apply]
                campaign pause --id 1234 [--apply]
                customer-match create-list --spec list.yaml [--apply]
                customer-match upload-members --list MyList --csv members.csv [--apply]
                negatives --spec negatives.yaml [--apply]
                negatives --from-findings --apply        # close the loop on diagnoser output
                shared-sets ...
                offline-conversions --csv conversions.csv [--apply]
```

`--apply` defaults to false everywhere.

## Auth + credentials

Credentials live per-account in `$CLIENT_DIR/.env`, never in `~/google-ads.yaml` (the API's default location). The shim in `client.py` calls `GoogleAdsClient.load_from_dict()` -- never `load_from_storage()` -- which forces every call to specify which account it is acting on. No silent default, no wrong-account risk. If `CLIENT_DIR` is unset, the toolkit fails loudly rather than guess.

## Build methodology: "waves"

The package was built in waves, each containing parallelizable work.

| Wave | What | Status |
|---|---|---|
| **0** | Scaffolding: agent rails, schema, CLI root, MutationPlan base, auth shim, reference scripts copied from Google's Apache-licensed example repo, initial tests | done |
| **1** | 13 `pull/` GAQL modules + 16 `diagnose/` detectors + `report/weekly` HTML generator | done |
| **2** | `pull/` runtime layer: transactional loads, retries, daily_snapshot orchestrator, backfill, hourly_pacing | done |
| **3** | All 8 `write/` modules -- the safety-rail mutate layer | done |
| **4** | Rubric review of the write layer: rails followed, ruff clean, tests pass, `--apply` gate enforced, secrets redacted | done |
| **5** | Example campaign specs -- worked YAML specs for campaign launch, negatives, and customer-match lists | done |
| **6** | End-to-end live shakeout: verify the pull -> diagnose -> report cycle against a real account | pending live-account validation |

## Testing philosophy

All tests use Python mocks (no live API calls). The test suite is the safety gate:

- Every writer has a `test_no_mutate_without_apply` that mocks the API service, runs the writer in dry-run mode, and asserts the real mutate method was never called with `validate_only=False`. This is the teeth of the `--apply` gate.
- Every detector has a fixture-based test with synthetic SQLite data exercising the rule.
- `test_end_to_end_mocked` fakes a full `daily_snapshot` run against a mock API and asserts the 13 pulls + transaction commit happen correctly.

Known gotcha: when mocking Google's protobuf message classes, `MagicMock(spec_set=False)` locks the mock to a `bool` type (because `False` is interpreted as the spec value). Tests instead use dynamically-named mock classes: `type("CampaignBudgetOperation", (MagicMock,), {})()`. The campaign launcher dispatches on `type(op).__name__`, so the mock class name has to be right.

## What you'd touch to extend it

- **Add a new diagnoser**: drop a module in `diagnose/`, register the detector, add a fixture test. It reads SQLite, writes to `findings`. No API calls.
- **Add a new writer**: inherit from `MutationPlan`, implement `build_operations` + `validate_only` + `execute_mutate`, add a JSON schema under `write/schemas/`, register a CLI subcommand. The base class handles the safety rails.
- **Add a new GAQL pull**: drop a module in `pull/`, add the table to `db/schema.sql`, register in `daily_snapshot.run()`'s ordered list (respect parent -> child dependencies).

## What's explicitly NOT in here

- No creative generation (auto-writing headlines from a brief). RSA copy is expected to be authored or reviewed by a human, not synthesized.
- No multi-account hierarchy (MCC / manager accounts). Each run is scoped to one `customer_id` from the env file.
- No bid automation. Google's Smart Bidding handles that; the toolkit favors transparency over auto-bidding.
- No budget modification writer enabled by default. That is the kind of mutation where even a typo can cost real money, so it is held to a higher safety bar.
- No `auction_insights` puller. Google has no GAQL path for competitor-domain data; it needs a non-GAQL service call. Stubbed as `NotImplementedError`.

## The non-obvious decisions (if you have to debug this)

1. **`CLIENT_DIR/.env` pattern, never `~/google-ads.yaml`.** Every call explicitly specifies which account.
2. **Mutate policy is `dry-run + --apply` at the base class, not per-writer.** Tested at every layer.
3. **SQLite is the contract between layers.** Schema changes require updating every caller in the same commit.
4. **`findings` + `mutation_plans` are the self-optimization bridge.** Diagnosers write findings; writers can take a finding ID via `--from-findings` and close the loop when applied.
5. **All PII and secret redaction goes through `util/redact.py`.** No ad-hoc masking. Logs never contain raw emails, refresh tokens, developer tokens, or full gclids.

Everything lives in one package directory. No microservices, no queues -- it is a CLI you run manually, or wrap in a cron once you trust it enough.
