# Sends a weekly reminder email prompting a human to manually visit the
# NATO NIAPCL Cisco-filtered product search, copy the visible product text,
# and submit it via the "NATO Cisco Baseline Update" GitHub Issue template.
#
# This script never contacts ia.nato.int itself -- it only sends a reminder
# email. Triggered weekly by .github/workflows/nato_capture_reminder.yml.
from __future__ import annotations

import os
import smtplib
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

# Running as `python scripts/send_nato_capture_reminder.py` only puts this
# file's own directory (scripts/) on sys.path, not the repo root -- add the
# root explicitly so `import config` (which lives at the repo root) works.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config

REMINDER_RECIPIENT = "kriknowl@cisco.com"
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
      <li>Open the intake issue form, enter today's date, and paste everything
          into the one product box:<br>
          <a href="{ISSUE_TEMPLATE_URL}">{ISSUE_TEMPLATE_URL}</a></li>
      <li>Submit the issue. Diffing, the baseline update and any new-Cisco-listing
          celebration happen automatically, and the result is posted on the issue.</li>
    </ol>
    <p>CC Pulse reports NATO as stale once the last capture is more than 14 days old.</p>
    <p>Reminder: please do not use "View Page Source" for page 2+ -- it does not 
    reflect pagination. Select the visible rendered text instead.</p>
  </body>
</html>
"""


def main() -> None:
    password = os.environ.get("CC_EMAIL_PASSWORD", config.EMAIL_PASSWORD)
    if not password:
        raise SystemExit("No email password configured -- aborting reminder send.")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = SUBJECT
    msg["From"] = config.EMAIL_FROM
    msg["To"] = REMINDER_RECIPIENT
    msg.attach(MIMEText(HTML_BODY, "html"))

    with smtplib.SMTP(config.EMAIL_SMTP_HOST, config.EMAIL_SMTP_PORT) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.login(config.EMAIL_USERNAME, password)
        smtp.sendmail(config.EMAIL_USERNAME, [REMINDER_RECIPIENT], msg.as_string())
    print(f"Reminder email sent to {REMINDER_RECIPIENT}")


if __name__ == "__main__":
    main()
