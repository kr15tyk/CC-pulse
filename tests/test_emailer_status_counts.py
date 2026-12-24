"""The daily status email reports every recorded change, not only alerts."""
import sys
from unittest.mock import patch

import emailer


def _send(monkeypatch, diff):
    monkeypatch.setattr(sys.modules["config"], "DRY_RUN", False, raising=False)
    with patch.object(emailer, "_send_email") as send:
        emailer.send_daily_status_email(diff, run_date="2026-12-23")
    return send.call_args[0]


# Shape of the 2026-12-23 run, which was emailed as "No changes detected".
_DIFF = {
    "alerts": [],
    "niap": {"pcl_all": {"added": [], "newly_archived": [{}, {}]},
             "cisco_ndcpp": {"newly_archived": [{}]},
             "in_evaluation": {"added": [], "current_count": 30}},
    "cc_portal": {"products": {"added": [{}] * 6}},
    "csfc": {"feeds": {"CISA Alerts": [{}]}, "selection_links": {}},
    "eucc": {"pages": {"certificates": {"added": [{}] * 3, "removed": [{}]}},
             "cisco_added": [], "baseline_reset": False},
}


def test_changes_without_alerts_are_reported(monkeypatch):
    subject, html = _send(monkeypatch, _DIFF)
    assert "13 change(s) recorded, no alerts" in subject
    assert "CC Portal products: 6 added" in html
    assert "CISA Alerts: 1 new" in html
    assert "NIAP PCL: 2 newly archived" in html
    assert "EUCC certificates: 3 added, 1 removed" in html


def test_degraded_email_still_lists_changes(monkeypatch):
    diff = {**_DIFF, "source_health": {"cctl_labs": {"label": "CCTL Labs", "status": "stale"}}}
    subject, html = _send(monkeypatch, diff)
    assert "1 source(s) degraded" in subject
    assert "CC Portal products: 6 added" in html


def test_quiet_day_and_baseline_reset_report_no_changes(monkeypatch):
    for diff in ({"alerts": []},
                 {"eucc": {"baseline_reset": True,
                           "pages": {"certificates": {"added": [{}] * 45}}}}):
        subject, _ = _send(monkeypatch, diff)
        assert "No changes detected" in subject
