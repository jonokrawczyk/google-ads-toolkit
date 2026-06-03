"""CLI registration for Customer Match writers.

Exports `register(write_group)` which wires a `customer-match` subgroup
into the passed-in write Click group. The orchestrator calls this from cli.py
after Wave 3 completes.

Commands:
    gads write customer-match create-list --spec path.yaml [--apply]
    gads write customer-match upload-members --spec path.yaml [--apply]
"""

from __future__ import annotations

import sqlite3

import click
import yaml

from google_ads_toolkit.client import build_client
from google_ads_toolkit.config import load_config
from google_ads_toolkit.db.migrate import apply_schema
from google_ads_toolkit.write.customer_match import (
    CustomerMatchCreateList,
    CustomerMatchUploadMembers,
)


def register(write_group: click.Group) -> None:
    """Attach the customer-match subgroup to the write command group."""

    @write_group.group("customer-match")
    def customer_match_group() -> None:
        """Create and populate Customer Match user lists."""

    @customer_match_group.command("create-list")
    @click.option("--spec", required=True, type=click.Path(exists=True), help="Path to spec YAML.")
    @click.option("--apply", "do_apply", is_flag=True, default=False, help="Execute the mutation.")
    def create_list(spec: str, do_apply: bool) -> None:
        """Create a CRM_BASED Customer Match user list."""
        cfg = load_config()
        apply_schema(cfg.db_path)

        with open(spec) as fh:
            spec_dict = yaml.safe_load(fh)

        client = build_client(cfg)
        db_conn = sqlite3.connect(cfg.db_path)

        try:
            writer = CustomerMatchCreateList(
                client=client,
                customer_id=cfg.customer_id,
                api_version=cfg.api_version,
                spec=spec_dict,
                source_spec_path=spec,
            )
            result = writer.run(db_conn, apply=do_apply)
            db_conn.commit()
            click.echo(result.status)
        finally:
            db_conn.close()

    @customer_match_group.command("upload-members")
    @click.option("--spec", required=True, type=click.Path(exists=True), help="Path to spec YAML.")
    @click.option("--apply", "do_apply", is_flag=True, default=False, help="Execute the upload.")
    def upload_members(spec: str, do_apply: bool) -> None:
        """Hash a CSV and upload members to an existing Customer Match list."""
        cfg = load_config()
        apply_schema(cfg.db_path)

        with open(spec) as fh:
            spec_dict = yaml.safe_load(fh)

        client = build_client(cfg)
        db_conn = sqlite3.connect(cfg.db_path)

        try:
            writer = CustomerMatchUploadMembers(
                client=client,
                customer_id=cfg.customer_id,
                api_version=cfg.api_version,
                spec=spec_dict,
                warehouse_dir=cfg.warehouse_dir,
                source_spec_path=spec,
            )
            result = writer.run(db_conn, apply=do_apply)
            db_conn.commit()
            click.echo(result.status)
        finally:
            db_conn.close()
