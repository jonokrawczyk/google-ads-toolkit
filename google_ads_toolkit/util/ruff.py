"""ruff --fix pre-flight gate for generated Python scripts.

Ported from the Google plugin's GEMINI.md §3.2. Writers that generate a
standalone Python file (e.g., saved/code/campaign_launch.py) must call
`fix_or_raise(path)` before returning the path to the caller.

If `ruff` is not on PATH, we raise — we do not silently skip. The gate is
blocking by design.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class RuffNotInstalled(RuntimeError):
    pass


class RuffCheckFailed(RuntimeError):
    def __init__(self, path: Path, stderr: str) -> None:
        super().__init__(f"ruff check --fix failed on {path}: {stderr}")
        self.path = path
        self.stderr = stderr


def fix_or_raise(path: str | Path) -> Path:
    """Run `ruff check --fix` on a single file. Raise on any failure."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(target)
    if shutil.which("ruff") is None:
        raise RuffNotInstalled(
            "ruff is not on PATH. Install it: pip install ruff (part of this package's deps)."
        )
    result = subprocess.run(
        ["ruff", "check", "--fix", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuffCheckFailed(target, result.stderr or result.stdout)
    return target
