"""Exercise the Friday message without making network requests."""
from datetime import date, datetime
from email import policy
from email.parser import Parser
import importlib
from pathlib import Path
import re
import sys
from unittest.mock import MagicMock

import pytest
import yaml


@pytest.fixture
def reminder(monkeypatch):
    for key in ("config", "emailer", "scripts.send_nato_capture_reminder"):
        monkeypatch.delitem(sys.modules, key, raising=False)
    monkeypatch.setenv("CC_DRY_RUN", "false")
    monkeypatch.setenv("CC_EMAIL_USERNAME", "sender@example.invalid")
    monkeypatch.setenv("CC_EMAIL_PASSWORD", "test")
    monkeypatch.setenv("CC_NATO_REMINDER_RECIPIENT", "operator@example.invalid")
    module = importlib.import_module("scripts.send_nato_capture_reminder")
    monkeypatch.setattr(module.emailer.smtplib, "SMTP", MagicMock())
    return module


def test_instructions_follow_the_current_issue_form(reminder):
    form = yaml.safe_load((Path(__file__).resolve().parents[1] /
                           ".github/ISSUE_TEMPLATE/nato-cisco-update.yml").read_text())
    body = reminder.build_reminder(date(2026, 12, 25))
    urls = re.findall(r'<a href="([^"]+)">', body)
    assert urls[:2] == [reminder.config.NATO_NIAPCL_URL,
                        "https://github.com/kr15tyk/CC-pulse/issues/new?template=nato-cisco-update.yml"]
    assert "Manufacturer_10" in urls[0]
    text = " ".join(re.sub(r"<[^>]+>", " ", body).split())
    for field in form["body"]:
        if field.get("validations", {}).get("required"):
            assert field["attributes"]["label"] in text
    assert form["title"].strip() in text and "December 25, 2026" in text and "2026-12-25" in text
    assert all(x in text for x in ("⌘ + A", "⌘ + C", "⌘ + V", "below", "public", "Create"))
    assert "No changes from the current stored baseline" in text
    assert "delivery unconfirmed" in text
    next_week = reminder.build_reminder(date(2027, 1, 1))
    assert "January 1, 2027" in next_week and "2027-01-01" in next_week
    assert "2026-12-25" not in next_week


def test_reminder_delivery_is_private_and_respects_dry_run(reminder, monkeypatch):
    smtp = reminder.emailer.smtplib.SMTP
    transport = smtp.return_value.__enter__.return_value
    transport.sendmail.return_value = {}
    monkeypatch.setattr(reminder.config, "DRY_RUN", True)
    reminder.main()
    smtp.assert_not_called()
    monkeypatch.setattr(reminder.config, "DRY_RUN", False)
    monkeypatch.setattr(reminder, "datetime", MagicMock())
    reminder.datetime.now.return_value = datetime(2026, 12, 25, 7)
    reminder.main()
    reminder.datetime.now.assert_called_once_with(reminder.emailer.ET)
    transport.sendmail.assert_called_once()
    _, recipients, payload = transport.sendmail.call_args.args
    msg = Parser(policy=policy.default).parsestr(payload)
    assert recipients == ["operator@example.invalid"] and str(msg["To"]) == recipients[0]
    assert msg["Subject"] == "NATO Cisco Baseline -- Friday capture reminder"
    assert msg.get_body().get_content() == reminder.build_reminder(date(2026, 12, 25))
