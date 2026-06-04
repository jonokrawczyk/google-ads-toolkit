# Contributing to google-ads-toolkit

Thanks for your interest in contributing. This toolkit wraps Google's Ads API into a
safe, auditable `gads` CLI: it pulls account data into SQLite, runs deterministic
diagnostics on that data, generates reports, and performs mutations that are dry-run by
default and gated behind an explicit `--apply` flag.

Read `ARCHITECTURE.md` first for the design rationale, the three-layer model
(pull, diagnose, write), the SQLite schema contract, and the mutation safety pipeline.
This guide covers how to set up, test, and submit changes.

## Dev setup

```bash
git clone https://github.com/jonokrawczyk/google-ads-toolkit.git
cd google-ads-toolkit
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

This installs the package in editable mode plus the dev extras (pytest, pytest-mock).
Python 3.11 or newer is required.

Credentials are loaded per-account from `$CLIENT_DIR/.env`, where `CLIENT_DIR` is the
working directory for one Google Ads account. See `.env.example` for the full list of
variables. You generally do not need live API access to contribute: the test suite mocks
every API call, so you can develop and run tests entirely offline. You only need real
credentials to run `gads` against an actual account.

## Running tests

```bash
pytest tests/ -q
```

Tests use mocked Google Ads API responses (fixtures live under `tests/fixtures/`), so the
whole suite runs offline with no credentials. The suite is the safety gate, not a
formality. It is currently around 406 tests, and every PR must keep it green.

The two load-bearing test patterns:

- Every writer has a `test_no_mutate_without_apply` asserting the real mutate method is
  never called in dry-run mode, and a `test_apply_calls_mutate` asserting it is called
  with `--apply`. These are the teeth of the safety gate.
- Every detector has a fixture-based test that seeds an in-memory SQLite DB with synthetic
  rows and asserts the findings it produces.

## Code style

The project uses `ruff` for linting and formatting (already a dependency). Before opening a
PR, run:

```bash
ruff check .
ruff format .
```

Config lives in `pyproject.toml` (line length 100, target py311). In prose, docstrings, and
comments: no em dashes. Keep comments clear and factual. Document the non-obvious decision,
not the obvious line.

## The safety contract

This is the most important section. Every mutation path in this toolkit follows a fixed
contract, pulled straight from `CLAUDE.md`. If you touch the `write/` layer, you must honor
all of it.

- **Dry-run by default, `--apply` is the only gate.** Every `gads write` command defaults
  to dry-run. Without `--apply`, the writer builds the plan, validates it, records the plan
  to the audit log, and exits without mutating. A live mutation is impossible without an
  explicit `--apply`.
- **Every writer inherits from `write.base.MutationPlan`.** A module that calls a
  `mutate_*` service outside that pipeline is a bug.
- **Validate before execute.** Every plan is run against the live API in `validate_only=True`
  mode first. If the API rejects it, the run stops and records `validation_failed`. The real
  mutate is reached only with `--apply`.
- **Audit everything.** Every dry-run and every applied mutation writes a row to the
  `mutation_plans` table with the serialized (redacted) plan, the status, and the resource
  names of mutated entities. No exceptions.
- **No secrets or PII in logs, output, the DB, or git.** Developer tokens, client secrets,
  refresh tokens, OAuth tokens, emails, and gclids must be redacted or hashed before they
  leave the package boundary. Redaction goes through `util/secrets`; Customer Match emails
  are hashed in `util/hashing` and the raw email never persists. Full gclids are never
  stored.
- **No RSA pinning.** Do not emit `pinned_field` on responsive search ads, and do not add
  pin guidance to copy briefs or specs. Pins degrade Quality Score. This is a hard rule.

Any new writer must follow this contract and ship with tests that assert both "no mutate
without `--apply`" and "apply calls mutate".

## Where things live and what to add

The package layout is documented in `ARCHITECTURE.md`. The short version:

- **New GAQL pull module** (`google_ads_toolkit/gaql/` + `pull/`): put the GAQL string and
  `parse_row` function in `gaql/` (no API calls there), and the orchestrator that loads rows
  into SQLite in `pull/`. Add any new table or column to `db/schema.sql` in the same change,
  and add a fixture to `tests/fixtures/gaql_mocks/`. Follow the GAQL rules in `CLAUDE.md` (no
  `OR`, every `WHERE` field in `SELECT`, date segments need `DURING`/`BETWEEN`, and so on).
- **New diagnose detector** (`google_ads_toolkit/diagnose/`): drop a module that reads SQLite
  and writes rows to the `findings` table. It makes no API calls. Register the detector and
  add a fixture-based test.
- **New writer** (`google_ads_toolkit/write/`): inherit from `MutationPlan`, implement
  `build_operations`, the `validate_only` check, and `execute_mutate`. Add a JSON schema under
  `write/schemas/`, register the CLI subcommand, and ship the two safety tests above. The base
  class handles the dry-run/`--apply` pipeline and the audit log.
- **Report** (`google_ads_toolkit/report/`): read SQLite only, render HTML/JSON/XLSX, no API
  calls and no writes back to data tables.

The SQLite schema in `db/schema.sql` is the contract between layers. If you change it, update
every puller and reader that touches the affected table in the same PR.

## PR process

1. Fork the repo and branch off `main`.
2. Keep each change focused on one thing. Smaller PRs review faster.
3. Include tests. New behavior without a test will not be merged.
4. Run `pytest tests/ -q` and `ruff check .` locally and make sure both are green.
5. Write a clear PR description: what changed, why, and how you verified it. Conventional-ish
   commit messages (`add:`, `fix:`, `update:`) are encouraged.

If a change is ambiguous in scope, open an issue first and we will sort it out before you
write code.

## License

By contributing, you agree that your contributions are licensed under the project's MIT
License. See the `LICENSE` file at the repo root. Portions of this project are derived from
Google's Apache-2.0 example scripts under `reference/`; do not edit anything in
`reference/api_examples/`.
