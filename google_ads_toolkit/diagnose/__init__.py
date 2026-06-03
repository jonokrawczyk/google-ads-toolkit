"""Deterministic detectors.

Every module in this package reads from SQLite and writes to the `findings`
table. No API calls (except lp_health which makes HTTP HEAD requests).

Each detector module exports:
  DETECTOR: str            — the detector name (matches the module file)
  DEFAULT_THRESHOLDS: dict — default threshold values with explanatory comments
  run(conn, *, customer_id, as_of, thresholds) -> list[dict]

DETECTORS is a registry of all detector run() callables keyed by detector name.
The CLI iterates over it to run all detectors in sequence.
"""

from google_ads_toolkit.diagnose import (
    ad_strength,
    auction_loss,
    bidding_health,
    budget_limited,
    change_anomalies,
    conversion_gap,
    cpc_drift,
    disapprovals,
    display_network_leak,
    lp_health,
    negative_cannibalization,
    pacing,
    quality_score,
    spend_collapse,
    sqr_negatives,
    sqr_winners,
)

DETECTORS: dict[str, object] = {
    spend_collapse.DETECTOR: spend_collapse.run,
    quality_score.DETECTOR: quality_score.run,
    budget_limited.DETECTOR: budget_limited.run,
    disapprovals.DETECTOR: disapprovals.run,
    conversion_gap.DETECTOR: conversion_gap.run,
    sqr_negatives.DETECTOR: sqr_negatives.run,
    sqr_winners.DETECTOR: sqr_winners.run,
    ad_strength.DETECTOR: ad_strength.run,
    cpc_drift.DETECTOR: cpc_drift.run,
    pacing.DETECTOR: pacing.run,
    lp_health.DETECTOR: lp_health.run,
    bidding_health.DETECTOR: bidding_health.run,
    auction_loss.DETECTOR: auction_loss.run,
    change_anomalies.DETECTOR: change_anomalies.run,
    display_network_leak.DETECTOR: display_network_leak.run,
    negative_cannibalization.DETECTOR: negative_cannibalization.run,
}

__all__ = ["DETECTORS"]
