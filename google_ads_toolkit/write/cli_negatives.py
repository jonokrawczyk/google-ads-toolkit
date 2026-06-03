"""CLI subcommands for negatives and shared-sets writers.

Register with the write group via:

    from google_ads_toolkit.write.cli_negatives import register
    register(write_group)

This module does NOT import cli.py -- the orchestrator wires this in.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import click
import yaml

from google_ads_toolkit.config import load_config
from google_ads_toolkit.db.migrate import apply_schema


def register(write_group: click.Group) -> None:
    """Attach negatives and shared-sets subcommands to write_group."""
    write_group.add_command(negatives_cmd)
    write_group.add_command(shared_sets_cmd)


@click.command("negatives")
@click.option(
    "--spec",
    "spec_path",
    required=True,
    type=click.Path(exists=True, readable=True, path_type=Path),
    help="Path to a YAML spec file (negatives.schema.json shape).",
)
@click.option(
    "--apply",
    "do_apply",
    is_flag=True,
    default=False,
    help="Execute the mutation. Without this flag, only a dry-run is performed.",
)
def negatives_cmd(spec_path: Path, do_apply: bool) -> None:
    """Add negative keywords to a campaign or shared set.

    Reads a YAML spec, validates it, runs a dry-run, and optionally applies.
    Default is dry-run. Pass --apply to send changes to the API.
    """
    from google_ads_toolkit.client import build_client
    from google_ads_toolkit.write.negatives import NegativesWriter

    cfg = load_config()
    client = build_client(cfg)

    with spec_path.open() as fh:
        spec = yaml.safe_load(fh)

    apply_schema(cfg.db_path)
    conn = sqlite3.connect(cfg.db_path)

    try:
        writer = NegativesWriter(
            client=client,
            customer_id=cfg.customer_id,
            api_version=cfg.api_version,
            spec=spec,
            source_spec_path=str(spec_path),
        )
        result = writer.run(conn, apply=do_apply)
        conn.commit()
    finally:
        conn.close()

    click.echo(result.status)
    if result.status == "validation_failed":
        sys.exit(1)


@click.command("shared-sets")
@click.option(
    "--spec",
    "spec_path",
    required=True,
    type=click.Path(exists=True, readable=True, path_type=Path),
    help="Path to a YAML spec file (shared_sets.schema.json shape).",
)
@click.option(
    "--apply",
    "do_apply",
    is_flag=True,
    default=False,
    help="Execute the mutation. Without this flag, only a dry-run is performed.",
)
def shared_sets_cmd(spec_path: Path, do_apply: bool) -> None:
    """Create, update, attach, or detach a shared negative keyword list.

    Reads a YAML spec, validates it, runs a dry-run, and optionally applies.
    Default is dry-run. Pass --apply to send changes to the API.
    """
    from google_ads_toolkit.client import build_client
    from google_ads_toolkit.write.shared_sets import SharedSetWriter

    cfg = load_config()
    client = build_client(cfg)

    with spec_path.open() as fh:
        spec = yaml.safe_load(fh)

    apply_schema(cfg.db_path)
    conn = sqlite3.connect(cfg.db_path)

    try:
        writer = SharedSetWriter(
            client=client,
            customer_id=cfg.customer_id,
            api_version=cfg.api_version,
            spec=spec,
            source_spec_path=str(spec_path),
        )
        result = writer.run(conn, apply=do_apply)
        conn.commit()
    finally:
        conn.close()

    click.echo(result.status)
    if result.status == "validation_failed":
        sys.exit(1)
