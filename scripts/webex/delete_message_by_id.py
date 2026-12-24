#!/usr/bin/env python3
"""Delete a single Webex message by its ID.

Unlike delete_failure_alerts.py (which scans the room and deletes anything
matching the failure-alert marker), this deletes one explicit message ID —
useful for removing a specific bad post.

Message ID comes from argv[1] or, failing that, the MESSAGE_ID env var, so it
works both from the "Delete Webex Message (one-time)" workflow and locally with
CC_WEBEX_BOT_TOKEN exported.
"""
import os
import sys
import urllib.request
import urllib.error
from urllib.parse import quote


def main() -> int:
    message_id = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MESSAGE_ID", "")).strip()
    if not message_id or message_id in (".", "..") or any(c.isspace() for c in message_id):
        print("Provide one valid message ID through the argument or MESSAGE_ID.")
        return 2
    if os.environ.get("CC_DRY_RUN", "").lower() in ("1", "true", "yes"):
        print(f"Would delete one message ending in {message_id[-6:]!r}. No request sent.")
        return 0
    token = os.environ["CC_WEBEX_BOT_TOKEN"]

    req = urllib.request.Request(
        f"https://webexapis.com/v1/messages/{quote(message_id, safe='')}",
        headers={"Authorization": f"Bearer {token}"},
        method="DELETE",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            print(f"Deleted one message (HTTP {r.status})")
            return 0
    except urllib.error.HTTPError as e:
        print(f"Failed to delete the message (HTTP {e.code})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
