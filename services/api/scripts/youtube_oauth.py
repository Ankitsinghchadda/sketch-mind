"""One-time YouTube OAuth bootstrap.

Run this ONCE on a workstation while signed into the platform's YouTube
channel. It opens a browser, walks through Google's consent screen, and
prints a long-lived `refresh_token` to stdout. Paste that into Secret
Manager (production) or `.env` as `YOUTUBE_REFRESH_TOKEN`.

Prereqs:
  1. Create an OAuth Desktop client in GCP Console (APIs & Services →
     Credentials → Create credentials → OAuth client ID → Desktop app).
  2. Export YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in your shell.
  3. `pip install google-auth-oauthlib google-api-python-client` if not
     already installed (these are in services/api/requirements.txt).

Usage:
  YOUTUBE_CLIENT_ID=... YOUTUBE_CLIENT_SECRET=... \
    python services/api/scripts/youtube_oauth.py

The running API service NEVER calls this — it only reads the produced
refresh token. This script is operator-only.
"""

from __future__ import annotations

import os
import sys

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]


def main() -> int:
    client_id = os.getenv("YOUTUBE_CLIENT_ID")
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET")
    if not client_id or not client_secret:
        print(
            "ERROR: set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET "
            "before running this script.",
            file=sys.stderr,
        )
        return 1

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

    flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    # Forces a refresh_token to be issued on every run (Google only emits one
    # when access_type=offline AND prompt=consent).
    creds = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
        open_browser=True,
    )

    if not creds.refresh_token:
        print(
            "ERROR: no refresh_token in response. Re-run and ensure you "
            "approve the consent screen rather than reusing a prior session.",
            file=sys.stderr,
        )
        return 2

    print("\n=== YouTube OAuth bootstrap successful ===")
    print(f"Channel scopes: {', '.join(SCOPES)}")
    print("\nPaste this into Secret Manager / .env:\n")
    print(f"YOUTUBE_REFRESH_TOKEN={creds.refresh_token}")
    print("\n(Keep YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET set in the same scope.)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
