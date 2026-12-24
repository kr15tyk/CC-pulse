# Sends a weekly reminder email prompting a human to manually visit the
# NATO NIAPCL Cisco-filtered product search, copy the visible product text,
# and submit it via the "NATO Cisco Baseline Update" GitHub Issue template.
#
# This script never contacts ia.nato.int itself -- it only sends a reminder
# email. Triggered weekly by .github/workflows/nato_capture_reminder.yml.
from __future__ import annotations

import os
import sys
from datetime import date, datetime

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


def build_reminder(day: date) -> str:
    """Use the reminder date as an example, even when the capture happens later."""
    return f"""<!doctype html>
<html lang="en">
  <body style="font-family:Arial,sans-serif;line-height:1.5;max-width:640px;margin:0 auto;padding:16px">
    <h2>Friday NATO check for Cisco products</h2>
    <p>Allow about five minutes. Submit a capture even when the count is unchanged.
       One listing may have replaced another.</p>

    <h3>1. Open these two tabs</h3>
    <p><a href="{NATO_SEARCH_URL}">Tab 1 — NATO Cisco Product Catalogue</a><br>
       <a href="{ISSUE_TEMPLATE_URL}">Tab 2 — CC Pulse NATO submission form (GitHub)</a></p>
    <p>Sign in to GitHub. In the NATO tab, confirm the manufacturer is <strong>Cisco</strong>
       and note the total number of products across all pages.</p>

    <h3>2. Copy every results page into one box</h3>
    <p><strong>The GitHub issue is public.</strong> Paste only public NATO catalogue text.</p>
    <ol>
      <li>On page 1, click in the results. Press <strong>⌘ + A</strong> to select all,
          then <strong>⌘ + C</strong> to copy.</li>
      <li>Switch to GitHub. Click <strong>Product text (all pages)</strong> and press
          <strong>⌘ + V</strong> to paste.</li>
      <li>Open the next NATO results page and repeat. In the same GitHub box,
          place the cursor at the end, press Return and paste <strong>below</strong>
          the previous page. Continue through the last page.</li>
    </ol>
    <p>Copy the visible results. Avoid “View Page Source” because it can miss later pages.
       Headings and page numbers are fine. Individual product links are optional.
       On Windows, use Ctrl in place of ⌘.</p>

    <h3>3. Complete the GitHub form</h3>
    <p>If you capture on the day of this reminder, use the examples below.
       Otherwise, use your actual capture date in both fields.</p>
    <ul>
      <li><strong>Title</strong> — [NATO Cisco Update] {day.strftime("%B")} {day.day}, {day.year}</li>
      <li><strong>Capture date</strong> — {day.isoformat()} (YYYY-MM-DD)</li>
      <li><strong>Total product count shown on site</strong> — enter the number
          from NATO using digits only.</li>
    </ul>
    <p>Check that every page is included, then click <strong>Create</strong> once.</p>

    <h3>4. Check the comment on your issue</h3>
    <p>CC Pulse compares the listings, reports additions, updates, likely renames and
       removals, and refreshes the dashboard. New listings trigger email and Webex
       announcements. If the comment says “No changes from the current stored baseline,”
       no new-listing announcement is expected.</p>
    <ul>
      <li><strong>Issue closed automatically</strong> — you’re done.</li>
      <li><strong>Date or count rejected</strong> — check the date, total and all pages.
          Edit the original issue description and save it to retry.</li>
      <li><strong>Review required or delivery unconfirmed</strong> — leave the issue
          open for review. Avoid resubmitting or resending. If a saved capture needs
          a correction, use a new issue.</li>
    </ul>
    <p>After the issue closes, check the <a href="https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=nato">NATO dashboard</a>
       for the new capture date. CC Pulse flags the check as overdue after seven days and marks the capture stale
       after {config.MANUAL_CAPTURE_MAX_AGE_DAYS} days.</p>
  </body>
</html>"""


def main() -> None:
    if config.DRY_RUN:
        print("Dry run. No reminder sent.")
        return
    body = build_reminder(datetime.now(emailer.ET).date())
    if emailer._send_email(SUBJECT, body, recipients=[REMINDER_RECIPIENT]) is not True:
        raise SystemExit("NATO reminder delivery was not confirmed.")
    print("NATO reminder email accepted.")


if __name__ == "__main__":
    main()
