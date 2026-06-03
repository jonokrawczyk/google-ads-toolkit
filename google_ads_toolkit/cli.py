"""gads CLI — the main entry point.

Four verbs, one subgroup each:
    gads db migrate
    gads db version
    gads pull daily-snapshot
    gads pull backfill --days 90
    gads pull hourly-pacing
    gads pull account-meta
    gads diagnose all [--scope SomeTag] [--out path.json]
    gads diagnose <detector> [--threshold N]
    gads report weekly --weeks 2 --out path.html
    gads report campaigns [--name-like %brand%]
    gads write negatives --spec path.yaml [--apply]
    gads write customer-match create-list --spec path.yaml [--apply]
    gads write customer-match upload-members --list name --csv path [--apply]
    gads write campaign launch --spec path.yaml [--apply]
    gads write pause --campaign <id> [--apply]
    gads write offline-conversions --csv path [--apply]

All write subcommands require an explicit --apply flag to actually mutate
the account. Without it, the command prints a YAML plan and exits.

Wave 0 ships only `db migrate`, `db version`, and subcommand stubs that raise
NotImplementedError with a clear message. Wave 1+ builder agents fill in the
concrete handlers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click
from rich.console import Console

from google_ads_toolkit.config import ConfigError, load_config
from google_ads_toolkit.db.migrate import apply_schema, current_schema_version, get_connection
from google_ads_toolkit.write.cli_budgets import register as _register_budgets
from google_ads_toolkit.write.cli_campaigns import register as _register_campaigns
from google_ads_toolkit.write.cli_customer_match import (
    register as _register_customer_match,
)
from google_ads_toolkit.write.cli_keyword_pause import (
    register as _register_keyword_pause,
)
from google_ads_toolkit.write.cli_negatives import register as _register_negatives
from google_ads_toolkit.write.cli_offline_conversions import (
    register as _register_offline_conversions,
)

console = Console()
err_console = Console(stderr=True)


def _load_or_die() -> object:
    """Load config or print a redacted error and exit non-zero."""
    try:
        return load_config()
    except ConfigError as e:
        err_console.print(f"[red]config error:[/red] {e}")
        sys.exit(2)


# ============================================================
# Root group
# ============================================================


@click.group()
@click.version_option(package_name="google-ads-toolkit")
def main() -> None:
    """gads — Google Ads toolkit for B2B SaaS accounts.

    Read packages/google-ads-toolkit/CLAUDE.md before modifying this tool.
    """


# ============================================================
# db subgroup
# ============================================================


@main.group("db")
def db_group() -> None:
    """SQLite database operations."""


@db_group.command("migrate")
@click.option(
    "--db",
    "db_path",
    type=click.Path(),
    default=None,
    help="Override the SQLite path (defaults to $CLIENT_DIR/warehouse/google-ads/ads.db).",
)
def db_migrate(db_path: str | None) -> None:
    """Apply schema.sql to the target DB idempotently."""
    if db_path is None:
        cfg = _load_or_die()
        target = cfg.db_path  # type: ignore[attr-defined]
    else:
        target = Path(db_path)
    apply_schema(target)
    version = current_schema_version(target)
    console.print(f"[green]schema applied:[/green] {target} (version {version})")


@db_group.command("version")
@click.option(
    "--db",
    "db_path",
    type=click.Path(),
    default=None,
)
def db_version(db_path: str | None) -> None:
    """Print the current schema version."""
    if db_path is None:
        cfg = _load_or_die()
        target = cfg.db_path  # type: ignore[attr-defined]
    else:
        target = Path(db_path)
    version = current_schema_version(target)
    console.print(str(version))


@db_group.command("paths")
def db_paths() -> None:
    """Print resolved paths for the active client (sanity check)."""
    cfg = _load_or_die()
    payload = {
        "client_dir": str(cfg.client_dir),  # type: ignore[attr-defined]
        "warehouse_dir": str(cfg.warehouse_dir),  # type: ignore[attr-defined]
        "db_path": str(cfg.db_path),  # type: ignore[attr-defined]
        "specs_dir": str(cfg.specs_dir),  # type: ignore[attr-defined]
        "diagnostics_dir": str(cfg.diagnostics_dir),  # type: ignore[attr-defined]
        "readouts_dir": str(cfg.readouts_dir),  # type: ignore[attr-defined]
        "customer_id": cfg.customer_id,  # type: ignore[attr-defined]
        "api_version": cfg.api_version,  # type: ignore[attr-defined]
    }
    console.print_json(json.dumps(payload))


# ============================================================
# pull subgroup (stubs; Wave 2 fills these in)
# ============================================================


@main.group("pull")
def pull_group() -> None:
    """Fetch data from Google Ads API and upsert to SQLite."""


@pull_group.command("daily-snapshot")
@click.option("--date", default=None, help="Date to pull (YYYY-MM-DD); defaults to yesterday UTC.")
def pull_daily_snapshot(date: str | None) -> None:
    """Nightly incremental pull — all GAQL modules for a single date."""
    from google_ads_toolkit.pull.daily_snapshot import run as daily_run

    cfg = _load_or_die()
    summary = daily_run(cfg, date=date)  # type: ignore[arg-type]
    if summary.status == "failed":
        raise click.ClickException(f"pull failed: {summary.error}")


@pull_group.command("backfill")
@click.option(
    "--days", type=int, default=90, show_default=True, help="How many days of history to pull."
)
@click.option(
    "--start-date",
    default=None,
    help="ISO date (YYYY-MM-DD) to start counting back from. Defaults to yesterday.",
)
def pull_backfill(days: int, start_date: str | None) -> None:
    """Backfill N days of history (descending from start-date or yesterday)."""
    from rich.table import Table

    from google_ads_toolkit.pull.backfill import run as backfill_run

    cfg = _load_or_die()
    summaries = backfill_run(cfg, days=days, start_date=start_date)  # type: ignore[arg-type]

    t = Table(title=f"Backfill — {days} days")
    t.add_column("Date")
    t.add_column("Rows", justify="right")
    t.add_column("Status")

    failed_count = 0
    for s in summaries:
        total_rows = sum(s.rows_by_module.values()) if s.rows_by_module else 0
        colour = {"ok": "green", "partial": "yellow", "failed": "red"}.get(s.status, "white")
        t.add_row(s.date, str(total_rows), f"[{colour}]{s.status}[/{colour}]")
        if s.status == "failed":
            failed_count += 1

    console.print(t)
    if failed_count > 0:
        err_console.print(f"[red]{failed_count} day(s) failed during backfill.[/red]")
        sys.exit(1)


@pull_group.command("hourly-pacing")
def pull_hourly_pacing() -> None:
    """Light pull: budgets + today's spend → pacing_events."""
    from google_ads_toolkit.pull.hourly_pacing import run as pacing_run

    cfg = _load_or_die()
    summary = pacing_run(cfg)  # type: ignore[arg-type]
    if summary.status == "failed":
        raise click.ClickException(f"hourly-pacing failed: {summary.error}")


@pull_group.command("negatives")
def pull_negatives() -> None:
    """Pull all negative criteria (customer, shared lists, campaign, ad group).

    Dimension-only pull — no date range. Run on demand or as part of daily-snapshot.
    """
    from google_ads_toolkit.pull.negatives import run as negatives_run

    cfg = _load_or_die()
    summary = negatives_run(cfg)  # type: ignore[arg-type]
    if summary.status == "failed":
        raise click.ClickException(f"negatives pull failed: {summary.error}")


@pull_group.command("account-meta")
def pull_account_meta() -> None:
    """One-shot pull of account metadata (descriptive_name, currency, timezone, flags).

    Account metadata is static config — run on setup, not daily.
    """
    from google_ads_toolkit.pull.account_meta import run as account_meta_run

    cfg = _load_or_die()
    summary = account_meta_run(cfg)  # type: ignore[arg-type]
    if summary.status == "failed":
        raise click.ClickException(f"account-meta pull failed: {summary.error}")


# ============================================================
# diagnose subgroup (stubs; Wave 1 fills these in)
# ============================================================


@main.group("diagnose")
def diagnose_group() -> None:
    """Run deterministic detectors against SQLite, emit findings."""


@diagnose_group.command("all")
@click.option("--scope", default=None, help="Filter by campaign name substring.")
@click.option("--out", "out_path", type=click.Path(), default=None)
def diagnose_all(scope: str | None, out_path: str | None) -> None:
    """Run every detector and print a summary table."""
    from rich.table import Table

    from google_ads_toolkit.diagnose import DETECTORS

    cfg = _load_or_die()
    conn = get_connection(cfg.db_path)
    try:
        all_findings: list[dict] = []
        detector_stats: list[tuple[str, int, dict[str, int]]] = []

        for name, detector in DETECTORS.items():
            try:
                findings = detector(conn, customer_id=cfg.customer_id, as_of=None)
            except Exception as exc:  # noqa: BLE001
                err_console.print(f"[yellow]⚠ detector '{name}' failed: {exc}[/yellow]")
                detector_stats.append((name, 0, {"ERROR": 1}))
                continue

            all_findings.extend(findings)
            severity_counts: dict[str, int] = {}
            for f in findings:
                sev = f.get("severity", "unknown")
                severity_counts[sev] = severity_counts.get(sev, 0) + 1
            detector_stats.append((name, len(findings), severity_counts))

        # Rich summary table
        table = Table(title="Diagnose All — Summary")
        table.add_column("Detector", style="cyan")
        table.add_column("Findings", justify="right")
        table.add_column("Severities")

        for name, count, sevs in detector_stats:
            sev_str = ", ".join(f"{k}: {v}" for k, v in sorted(sevs.items())) if sevs else "—"
            table.add_row(name, str(count), sev_str)

        console.print(table)

        if scope:
            console.print(f"\n[dim]Scope filter: {scope}[/dim]")

        console.print(
            f"\n[bold]{len(all_findings)}[/bold] total findings across [bold]{len(DETECTORS)}[/bold] detectors."
        )

        # Write JSON output if requested
        if out_path:
            out = Path(out_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(all_findings, indent=2, default=str))
            console.print(f"\n[green]Findings written to {out}[/green]")
    finally:
        conn.close()


# ============================================================
# report subgroup (stubs; Wave 1 fills these in)
# ============================================================


@main.group("report")
def report_group() -> None:
    """Generate HTML/JSON reports from SQLite."""


@report_group.command("negative-audit")
@click.option(
    "--out",
    "out_path",
    type=click.Path(),
    default=None,
    help="Output .xlsx path. Defaults to <readouts_dir>/negative-audit-<YYYY-MM-DD>.xlsx.",
)
@click.option(
    "--search-term-days",
    "search_term_days",
    type=int,
    default=60,
    show_default=True,
    help="Trailing days of search_term_daily to analyse for gaps.",
)
@click.option(
    "--research-json",
    "research_json",
    type=click.Path(),
    default=None,
    help=(
        "Path to negative keyword research JSON. "
        "Defaults to <CLIENT_DIR>/warehouse/google-ads/research/"
        "negative-keyword-research-<today>.json if it exists."
    ),
)
def report_negative_audit(
    out_path: str | None,
    search_term_days: int,
    research_json: str | None,
) -> None:
    """Multi-tab XLSX negative keyword audit.

    Covers account-level negatives, shared lists, campaign/ad-group directs,
    coverage matrix, search term gaps, research candidates, and an action plan.

    Queries SQLite only. No Google Ads API calls.
    """
    from datetime import datetime

    from google_ads_toolkit.report.negative_audit import render

    cfg = _load_or_die()

    # Resolve research JSON default
    research_path: Path | None = None
    if research_json:
        research_path = Path(research_json)
    else:
        today_str = datetime.utcnow().date().isoformat()
        default_research = (
            cfg.client_dir  # type: ignore[attr-defined]
            / "warehouse"
            / "google-ads"
            / "research"
            / f"negative-keyword-research-{today_str}.json"
        )
        if default_research.exists():
            research_path = default_research
            console.print(f"[dim]Using research JSON: {default_research}[/dim]")

    # Resolve output path
    if out_path:
        dest = Path(out_path)
    else:
        today_str = datetime.utcnow().date().isoformat()
        readouts_dir: Path = cfg.readouts_dir  # type: ignore[attr-defined]
        readouts_dir.mkdir(parents=True, exist_ok=True)
        dest = readouts_dir / f"negative-audit-{today_str}.xlsx"

    stats = render(
        db_path=cfg.db_path,  # type: ignore[attr-defined]
        out_path=dest,
        search_term_days=search_term_days,
        research_json=research_path,
    )
    console.print(f"[bold green]Done:[/bold green] {dest}")
    console.print(
        f"  {stats['sheets_written']} sheets | "
        f"{stats['coverage_gap_campaigns']} coverage gap campaigns | "
        f"{stats['uncovered_search_terms']} uncovered search terms | "
        f"{stats['research_candidates']} research candidates"
    )


@report_group.command("weekly")
@click.option(
    "--weeks", type=int, default=2, show_default=True, help="Trailing window in weeks (default: 2)."
)
@click.option(
    "--as-of", "as_of", default=None, help="Reporting date ISO YYYY-MM-DD. Defaults to today UTC."
)
@click.option(
    "--out",
    "out_path",
    type=click.Path(),
    default=None,
    help="Output path. Defaults to <readouts_dir>/week-<N>.html.",
)
def report_weekly(weeks: int, as_of: str | None, out_path: str | None) -> None:
    """CFO-ready Monday morning readout.

    Queries SQLite only. No Google Ads API calls.
    """
    from datetime import date, datetime

    from google_ads_toolkit.report.weekly_readout import generate_weekly_readout

    cfg = _load_or_die()
    conn = get_connection(cfg.db_path)  # type: ignore[attr-defined]
    try:
        html = generate_weekly_readout(
            conn,
            customer_id=cfg.customer_id,  # type: ignore[attr-defined]
            weeks=weeks,
            as_of=as_of,
        )
    finally:
        conn.close()

    if out_path:
        dest = Path(out_path)
    else:
        as_of_date = date.fromisoformat(as_of) if as_of else datetime.utcnow().date()
        week_num = as_of_date.isocalendar()[1]
        readouts_dir: Path = cfg.readouts_dir  # type: ignore[attr-defined]
        readouts_dir.mkdir(parents=True, exist_ok=True)
        dest = readouts_dir / f"week-{week_num}.html"

    dest.write_text(html, encoding="utf-8")
    console.print(str(dest))


# ============================================================
# write subgroup (Wave 3 writers wired in below)
# ============================================================


@main.group("write")
def write_group() -> None:
    """Mutation writers. Dry-run by default; --apply to execute."""


# Wave 3 writer registrations. Each cli_<name> module exports register(write_group)
# that adds its subcommands to the write group.
_register_negatives(write_group)
_register_customer_match(write_group)
_register_campaigns(write_group)
_register_offline_conversions(write_group)
_register_budgets(write_group)
_register_keyword_pause(write_group)


if __name__ == "__main__":
    main()
