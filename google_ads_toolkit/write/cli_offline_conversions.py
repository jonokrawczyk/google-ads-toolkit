"""CLI subcommand for the offline conversions writer.

Register with the write group via:

    from google_ads_toolkit.write.cli_offline_conversions import register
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
    """Attach offline-conversions subcommand to write_group."""
    write_group.add_command(offline_conversions_cmd)


@click.command("offline-conversions")
@click.option(
    "--spec",
    "spec_path",
    type=click.Path(exists=True, readable=True, path_type=Path),
    default=None,
    help="Path to a YAML spec file (offline_conversions.schema.json shape).",
)
@click.option(
    "--csv",
    "csv_path_override",
    type=click.Path(path_type=Path),
    default=None,
    help="CSV path (relative to warehouse_dir). Convenience form; requires --action.",
)
@click.option(
    "--action",
    "action_id",
    type=str,
    default=None,
    help="Default conversion action ID. Used with --csv to build an in-memory spec.",
)
@click.option(
    "--apply",
    "do_apply",
    is_flag=True,
    default=False,
    help="Execute the upload. Without this flag, only a dry-run is performed.",
)
def offline_conversions_cmd(
    spec_path: Path | None,
    csv_path_override: Path | None,
    action_id: str | None,
    do_apply: bool,
) -> None:
    """Upload offline click conversions from a CSV.

    Pass --spec for a full YAML spec, or --csv + --action for a quick in-memory
    spec. Both paths go through the same writer and mutation plan pipeline.
    Default is dry-run. Pass --apply to send conversions to the API.
    """
    from google_ads_toolkit.client import build_client
    from google_ads_toolkit.write.offline_conversions import OfflineConversionsWriter

    if spec_path is None and csv_path_override is None:
        raise click.UsageError("Provide --spec or --csv (with optional --action).")

    cfg = load_config()
    client = build_client(cfg)
    apply_schema(cfg.db_path)

    if spec_path is not None:
        with spec_path.open() as fh:
            spec = yaml.safe_load(fh)
        spec_path_str = str(spec_path)
    else:
        # Convenience: build a minimal in-memory spec
        csv_rel = str(csv_path_override)
        spec = {"csv_path": csv_rel}
        if action_id:
            spec["default_conversion_action_id"] = action_id
        spec_path_str = None

    conn = sqlite3.connect(cfg.db_path)
    try:
        writer = OfflineConversionsWriter(
            client=client,
            customer_id=cfg.customer_id,
            api_version=cfg.api_version,
            spec=spec,
            cfg=cfg,
            db_conn_for_dedupe=conn,
            source_spec_path=spec_path_str,
        )
        result = writer.run(conn, apply=do_apply)
        conn.commit()
    finally:
        conn.close()

    click.echo(result.status)
    if result.status == "validation_failed":
        sys.exit(1)
