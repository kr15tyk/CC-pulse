# Sends a weekly reminder email prompting a human to manually visit the
# NATO NIAPCL Cisco-filtered product search, copy the visible product text,
# and submit it via the "NATO Cisco Baseline Update" GitHub Issue template.
#
# This script never contacts ia.nato.int itself -- it only sends a reminder
# email. Triggered weekly by .github/workflows/nato_capture_reminder.yml.
from __future__ import annotations

import os
import sys

# Running as `python scripts/send_nato_capture_reminder.py` only puts this
# file's own directory (scripts/) on sys.path, not the repo root -- add the
# root explicitly so `import config` (which lives at the repo root) works.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import emailer

REMINDER_RECIPIENT = os.environ.get("CC_NATO_REMINDER_RECIPIENT", "").strip() or "kriknowl@cisco.com"
NATO_SEARCH_URL = config.NATO_NIAPCL_URL
ISSUE_TEMPLATE_URL = (
    "https://github.com/kr15tyk/CC-pulse/issues/new?template=nato-cisco-update.yml"
)

SUBJECT = "NATO Cisco Baseline -- Friday capture reminder"

HTML_BODY = f"""
<html>
  <body style="font-family: sans-serif; line-height: 1.5;">
    <h2>NATO Cisco Baseline -- Friday capture reminder</h2>
    <p>It is time for this week's manual NATO NIAPCL Cisco baseline check. Steps:</p>
    <ol>
      <li>Open the NATO NIAPCL Cisco-filtered product search:<br>
          <a href="{NATO_SEARCH_URL}">{NATO_SEARCH_URL}</a></li>
      <li>On each results page, select all (Ctrl/Cmd+A) and copy. Page headings
          and the pager can come along; they are ignored.</li>
      <li>Open the intake issue form, enter the capture date and the total product
          count shown on the site, then paste all pages into the product box.<br>
          <a href="{ISSUE_TEMPLATE_URL}">{ISSUE_TEMPLATE_URL}</a></li>
      <li>Submit the issue and check its comment. A large change needs maintainer review.
          The issue closes after publication and confirmation of any new-listing notices.
          For a delivery problem, retry the saved issue after reviewing the channel statuses.</li>
    </ol>
    <p>Correct a rejected date or count on the same issue. Start a new issue to correct an
       already saved capture. CC Pulse reports NATO as stale
       once the last capture is more than {config.MANUAL_CAPTURE_MAX_AGE_DAYS} days old.</p>
    <p>Reminder: please do not use "View Page Source" for page 2+ -- it does not 
    reflect pagination. Select the visible rendered text instead.</p>
  </body>
</html>
"""


def main() -> None:
    if config.DRY_RUN:
        print("Dry run. No reminder sent.")
        return
    if emailer._send_email(SUBJECT, HTML_BODY, recipients=[REMINDER_RECIPIENT]) is not True:
        raise SystemExit("NATO reminder delivery was not confirmed.")
    print("NATO reminder email accepted.")


if __name__ == "__main__":
    main()
