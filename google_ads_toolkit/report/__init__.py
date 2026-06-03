"""Report generators.

HTML/JSON/YAML output, rendered from SQLite. No API calls. Templates live under
google_ads_toolkit/report/templates/.

The weekly readout target audience is marketing and finance stakeholders —
quant-first, spend-vs-pipeline framing. Keep reporting tone consistent and factual.
"""

from google_ads_toolkit.report.weekly_readout import generate_weekly_readout

__all__ = ["generate_weekly_readout"]
