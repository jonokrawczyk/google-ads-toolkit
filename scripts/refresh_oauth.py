#!/usr/bin/env python3
"""One-shot Google Ads OAuth refresh-token rotation.

Loads a client's .env file, runs the installed-app OAuth flow in a local
browser, and rewrites the GOOGLE_ADS_REFRESH_TOKEN line in place. All other
lines, comments, and blank space are preserved.

Usage:
    python scripts/refresh_oauth.py [--env-file PATH]

Defaults --env-file to ./.env in the current working directory. Point it at
a client's env file with --env-file /path/to/client/.env.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_ENV = Path(".env")

OAUTH_SCOPES = ["https://www.googleapis.com/auth/adwords"]
REFRESH_KEY = "GOOGLE_ADS_REFRESH_TOKEN"


def parse_env_file(path: Path) -> dict[str, str]:
    """Return a dict of KEY=VALUE for uncommented lines only.

    Quoted values have surrounding single/double quotes stripped.
    """
    values: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        values[key] = val
    return values


def replace_or_append_refresh_token(path: Path, new_token: str) -> None:
    """Rewrite path in place, replacing the first uncommented
    GOOGLE_ADS_REFRESH_TOKEN= line. Append the line if none exists.

    Comments, blank lines, and non-matching lines are preserved verbatim.
    """
    original = path.read_text()
    # Preserve trailing newline behavior.
    had_trailing_newline = original.endswith("\n")
    lines = original.splitlines()

    replaced = False
    for i, raw in enumerate(lines):
        stripped = raw.lstrip()
        # Skip comments: only replace the live (uncommented) entry.
        if stripped.startswith("#"):
            continue
        # Detect KEY= at the start of the uncommented content.
        if "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip()
        if key == REFRESH_KEY and not replaced:
            lines[i] = f"{REFRESH_KEY}={new_token}"
            replaced = True

    if not replaced:
        lines.append(f"{REFRESH_KEY}={new_token}")

    out = "\n".join(lines)
    if had_trailing_newline or not replaced:
        out += "\n"
    path.write_text(out)


def run_oauth_flow(client_id: str, client_secret: str) -> str:
    """Run the installed-app flow and return the new refresh token."""
    # Imported lazily so --help works even if deps are missing.
    from google_auth_oauthlib.flow import InstalledAppFlow

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }

    flow = InstalledAppFlow.from_client_config(client_config, scopes=OAUTH_SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, prompt="consent")

    token = getattr(creds, "refresh_token", None)
    if not token:
        raise SystemExit(
            "OAuth flow completed but no refresh_token was returned. "
            "Ensure prompt=consent is used and the OAuth client is of type "
            "'Desktop app' / installed application."
        )
    return token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the Google installed-app OAuth flow and write a fresh "
            "GOOGLE_ADS_REFRESH_TOKEN into the target .env file."
        )
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV,
        help=f"Path to the client .env file (default: {DEFAULT_ENV})",
    )
    args = parser.parse_args(argv)

    env_path: Path = args.env_file
    if not env_path.exists():
        print(f"ERROR: env file not found: {env_path}", file=sys.stderr)
        return 2

    env = parse_env_file(env_path)
    client_id = env.get("GOOGLE_ADS_CLIENT_ID")
    client_secret = env.get("GOOGLE_ADS_CLIENT_SECRET")

    if not client_id or not client_secret:
        missing = [
            k
            for k in ("GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET")
            if not env.get(k)
        ]
        print(
            f"ERROR: missing required keys in {env_path}: {', '.join(missing)}",
            file=sys.stderr,
        )
        return 2

    print(f"Starting OAuth flow for env file: {env_path}")
    print("A browser window will open. Complete Google sign-in and consent.")
    new_token = run_oauth_flow(client_id, client_secret)

    replace_or_append_refresh_token(env_path, new_token)
    print(f"Refresh token updated in {env_path}. Length: {len(new_token)} chars.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
