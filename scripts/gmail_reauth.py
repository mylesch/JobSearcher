"""Regenerate token.json via the interactive Google OAuth consent flow.

Run this on your host machine, not inside Docker -- it opens a real browser
window via a temporary local server, which a container can't do. The
backend container mounts token.json read-write from the repo root, so once
this finishes it picks up the new one on its next Gmail call.

Usage: python scripts/gmail_reauth.py

Important: this writes token.json IN PLACE (same inode) rather than
deleting and recreating it. Docker Desktop's WSL2 backend binds a
single-file mount (like token.json here) to the specific host inode, not
just the path -- delete-and-recreate orphans that mount, and the backend
container won't even restart afterwards until it's recreated
(`docker compose up -d --force-recreate backend`). If you ever do end up
deleting token.json some other way, recreate the container, not just
restart it.
"""

import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.gmail_tools import GMAIL_SCOPES  # noqa: E402

TOKEN_FILE = Path(__file__).resolve().parent.parent / "token.json"
CREDENTIALS_FILE = Path(__file__).resolve().parent.parent / "credentials.json"

if __name__ == "__main__":
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), GMAIL_SCOPES)
    creds = flow.run_local_server(port=0)
    TOKEN_FILE.write_text(creds.to_json())
    print(f"Wrote a fresh token to {TOKEN_FILE} (in place)")
