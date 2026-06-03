"""CLI commands for campaign mutation writers.

Registers a ``campaign`` subgroup under the ``write`` Click group:

    gads write campaign launch --spec path.yaml [--apply]
    gads write campaign pause  --campaign-id ID  [--apply]

The orchestrator (CLAUDE.md) wires this into cli.py after Wave 3 via:

    from google_ads_toolkit.write.cli_campaigns import register
    register(write_group)
"""

from __future__ import annotations

from pathlib import Path

import click

from google_ads_toolkit.config import load_config
from google_ads_toolkit.db.migrate import apply_schema, get_connection


def register(write_group: click.Group) -> None:
    """Attach the ``campaign`` subgroup to the given ``write`` Click group."""

    @write_group.group("campaign")
    def campaign_group() -> None:
        """Campaign mutation commands. Dry-run by default; --apply to execute."""

    @campaign_group.command("launch")
    @click.option(
        "--spec",
        type=click.Path(exists=True, path_type=Path),
        required=True,
        help="Path to a campaign_launch YAML spec.",
    )
    @click.option(
        "--apply",
        "apply_flag",
        is_flag=True,
        default=False,
        help="Execute the mutation. Without this flag, prints a YAML dry-run plan.",
    )
    def campaign_launch(spec: Path, apply_flag: bool) -> None:
        """Launch a full Search campaign from a YAML spec.

        Builds a campaign, budget, ad groups, keywords, RSAs, and extensions.
        Dry-run by default — add --apply to execute after reviewing the plan.
        """
        import jsonschema

        from google_ads_toolkit.client import build_client
        from google_ads_toolkit.write.campaign_launcher import CampaignLauncher, load_spec

        try:
            spec_dict = load_spec(spec)
        except jsonschema.ValidationError as exc:
            raise click.ClickException(f"Spec validation error: {exc.message}") from exc

        cfg = load_config()
        client = build_client(cfg)
        apply_schema(cfg.db_path)
        conn = get_connection(cfg.db_path)

        try:
            launcher = CampaignLauncher(
                client=client,
                customer_id=cfg.customer_id,
                api_version=cfg.api_version,
                spec=spec_dict,
                source_spec_path=str(spec),
                operator="cli",
            )
            result = launcher.run(conn, apply=apply_flag)
            conn.commit()
        finally:
            conn.close()

        if result.status in ("validation_failed", "applied_with_errors"):
            raise click.ClickException(
                f"Campaign launch {result.status}: "
                f"{result.validate_only_errors or result.apply_errors}"
            )

        click.echo(f"Status: {result.status} | plan_id: {result.plan_id}")

    @campaign_group.command("pause")
    @click.option(
        "--campaign-id",
        required=True,
        help="Google Ads campaign ID to pause.",
    )
    @click.option(
        "--apply",
        "apply_flag",
        is_flag=True,
        default=False,
        help="Execute the pause. Without this flag, prints a dry-run plan.",
    )
    def campaign_pause(campaign_id: str, apply_flag: bool) -> None:
        """Pause an existing campaign.

        Dry-run by default — add --apply to execute after reviewing the plan.
        """
        from google_ads_toolkit.client import build_client
        from google_ads_toolkit.write.campaigns import PauseWriter

        cfg = load_config()
        client = build_client(cfg)
        apply_schema(cfg.db_path)
        conn = get_connection(cfg.db_path)

        try:
            writer = PauseWriter(
                client=client,
                customer_id=cfg.customer_id,
                api_version=cfg.api_version,
                campaign_id=campaign_id,
                operator="cli",
            )
            result = writer.run(conn, apply=apply_flag)
            conn.commit()
        finally:
            conn.close()

        if result.status in ("validation_failed", "applied_with_errors"):
            raise click.ClickException(
                f"Pause {result.status}: "
                f"{result.validate_only_errors or result.apply_errors}"
            )

        click.echo(f"Status: {result.status} | plan_id: {result.plan_id}")
