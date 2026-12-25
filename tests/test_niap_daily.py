"""Follow NIAP content changes from two snapshots through the daily message previews."""
from datetime import date
import sys
from unittest.mock import patch

import pytest


@pytest.fixture
def preview(empty_snapshot, monkeypatch, tmp_path):
    # Other suites substitute mock config and mail modules during discovery.
    monkeypatch.setenv("CC_SNAPSHOT_DIR", str(tmp_path))
    monkeypatch.setenv("CC_DIFF_DIR", str(tmp_path / "diffs"))
    monkeypatch.setenv("CC_DRY_RUN", "true")
    with patch.dict(sys.modules):
        for name in ("config", "source_health", "pulse_events", "reports", "emailer", "delivery", "differ", "main"):
            sys.modules.pop(name, None)
        import config
        import delivery
        import emailer
        import main
        import pulse_events
        import reports

        config.WATCH_KEYWORDS = ["priority"]
        day = date(2024, 6, 2)

        def messages(section, before, after):
            old = dict(empty_snapshot, niap={**empty_snapshot["niap"], section: before})
            new = dict(empty_snapshot, niap={**empty_snapshot["niap"], section: after},
                       collected_at=f"{day}T06:00:00+00:00")
            diff = main._prepare_diff(old, new, day)
            # Direct callers and the dashboard-backed production path should agree.
            subject, _ = reports.daily(diff, str(day))
            diff["_view"] = pulse_events.view(new, str(day), diff, archive=({}, []))
            receipt = delivery.Delivery(day, "daily", preview=True)
            main._fire_alerts(diff, emailer, receipt)
            assert receipt.messages["daily_status_email"][0] == subject
            return receipt.messages

        yield messages


@pytest.mark.parametrize("section,source", [
    ("news", "NIAP News"), ("events", "NIAP Events"), ("policies", "NIAP Policies"),
])
@pytest.mark.parametrize("change", ["added", "revised", "retired", "reactivated", "removed"])
def test_niap_only_change_is_reported_without_a_keyword_match(preview, section, source, change):
    if section == "policies":
        record = dict(policy_id=19, policy_num=19, policy_title="Public notice", archived=False)
        inactive = dict(record, archived=True)
        retired = "archived"
    else:
        record = dict(id=19, title="Public notice", active=True)
        inactive = dict(record, active=False)
        retired = "deactivated"
    before, after = {
        "added": ([], [record]),
        "revised": ([record], [dict(record, description="Revised wording")]),
        "retired": ([record], [inactive]),
        "reactivated": ([inactive], [record]),
        "removed": ([record], []),
    }[change]
    messages = preview(section, before, after)
    subject, html = messages["daily_status_email"]
    action = retired if change == "retired" else change
    label = {"added": "New", "revised": "Updated"}.get(action, action.capitalize())
    assert "1 recorded change · 0 priority alerts" in subject
    assert f"{label} · {source}" in html and "Public notice" in html
    assert "No changes were recorded" not in html
    assert set(messages) == {"daily_status_email", "niap_news_webex"}
    assert action.upper() in messages["niap_news_webex"] and "Public notice" in messages["niap_news_webex"]


def test_keyword_match_is_one_change_and_one_dedicated_webex_notice(preview):
    messages = preview("news", [], [dict(id=7, title="Priority announcement")])
    assert "1 recorded change · 1 priority alert" in messages["daily_status_email"][0]
    assert "webex_alert" not in messages
    assert messages["niap_news_webex"].count("Priority announcement") == 1


def test_unchanged_announcement_stays_quiet(preview):
    news = [dict(id=7, title="Priority announcement")]
    messages = preview("news", news, news)
    assert set(messages) == {"daily_status_email"}
    subject, html = messages["daily_status_email"]
    assert "0 recorded changes · 0 priority alerts" in subject
    assert "No changes were recorded" in html
