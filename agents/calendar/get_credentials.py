"""One-time OAuth2 flow to generate token.json for the calendar agent.

Prerequisites:
  1. Create an OAuth 2.0 *Desktop app* client in Google Cloud Console.
  2. Download the JSON and save it as ``client_secrets.json`` next to this script.

Usage:
  python get_credentials.py

A browser window will open for consent. After approval the script writes
``token.json`` in the current directory. Mount that file into the container
via GOOGLE_TOKEN_FILE.
"""

from __future__ import annotations

from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/calendar"]
CLIENT_SECRETS = Path(__file__).parent / "client_secrets.json"
TOKEN_OUT = Path(__file__).parent / "token.json"


def main() -> None:
    if not CLIENT_SECRETS.exists():
        raise SystemExit(
            f"Missing {CLIENT_SECRETS}.\n"
            "Download your OAuth Desktop-app credentials JSON from "
            "https://console.cloud.google.com/apis/credentials "
            "and save it as client_secrets.json in agents/calendar/."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS), SCOPES)
    creds = flow.run_local_server(port=0)

    TOKEN_OUT.write_text(creds.to_json())
    print(f"Token saved to {TOKEN_OUT}")


if __name__ == "__main__":
    main()
