#!/usr/bin/env -S uv run --script
# /// script
# dependencies = ["google-auth-oauthlib"]
# ///
# One-time Google login: opens the browser, you click Allow, saves a refresh token (0600).
# Re-run only if the token is revoked. Reads ~/.config/google-calendar-to-timeline-studio/client.json.
import os
from pathlib import Path
from google_auth_oauthlib.flow import InstalledAppFlow

d = Path.home() / ".config/google-calendar-to-timeline-studio"
flow = InstalledAppFlow.from_client_secrets_file(d / "client.json", ["https://www.googleapis.com/auth/calendar.readonly"])
creds = flow.run_local_server(port=0, open_browser=True)
tok = d / "token.json"
tok.touch(mode=0o600, exist_ok=True)
tok.write_text(creds.to_json())
os.chmod(tok, 0o600)
print("saved", tok, "scopes:", creds.scopes)
