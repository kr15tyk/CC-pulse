"""Degraded CSfC news feeds appear in the daily status email even though
they don't change the CSfC domain's own health status."""
import sys
from unittest.mock import patch

import emailer


def test_daily_status_lists_degraded_feed(monkeypatch):
    # emailer reads DRY_RUN from whatever "config" module is loaded; other
    # test modules replace it with a MagicMock.
    monkeypatch.setattr(sys.modules["config"], "DRY_RUN", False, raising=False)
    diff = {
        "alerts": [],
        "niap": {}, "nato": {}, "eucc": {}, "cc_crypto": {},
        "source_health": {"csfc": {
            "label": "CSfC", "status": "healthy",
            "feeds": {"DISA STIGs & APL News": {
                "status": "failed",
                "detail": "returned 0 items; minimum expected 1",
            }},
        }},
    }
    with patch.object(emailer, "_send_email") as send:
        emailer.send_daily_status_email(diff, run_date="2026-12-03")

    subject, html = send.call_args[0]
    assert "1 source(s) degraded" in html or "1 source(s) degraded" in subject
    assert "CSfC feed: DISA STIGs &amp; APL News" in html or "CSfC feed: DISA STIGs & APL News" in html
