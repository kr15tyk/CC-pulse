"""Exercise daily/weekly delivery and recorded history without network access."""
from datetime import date
import importlib
from pathlib import Path
import smtplib
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest


@pytest.fixture
def app(tmp_path, monkeypatch):
    # The older unit suites use a stub config and replace several imported modules.
    for name in ("config", "source_health", "pulse_events", "reports", "emailer",
                 "delivery", "main", "differ", "dashboard", "collector"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    for key, value in {
        "CC_SNAPSHOT_DIR": str(tmp_path / "data"),
        "CC_DIFF_DIR": str(tmp_path / "data" / "diffs"),
        "CC_DRY_RUN": "false", "CC_EMAIL_USERNAME": "sender@example.invalid",
        "CC_EMAIL_PASSWORD": "fake", "CC_SMTP_HOST": "smtp.example.invalid",
        "CC_EMAIL_RECIPIENTS": "team@example.invalid", "CC_OPERATOR_RECIPIENTS": "ops@example.invalid",
        "CC_WEBHOOK_URL": "", "CC_WEBEX_ROOM_ID": "test-room", "CC_WEBEX_BOT_TOKEN": "fake"
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    mods = {key: importlib.import_module(key) for key in
            ("config", "pulse_events", "emailer", "reports", "delivery", "main")}
    obj = SimpleNamespace(**mods, root=tmp_path / "data", pe=mods["pulse_events"])
    obj.config.DASHBOARD_DIR = str(tmp_path / "site")
    monkeypatch.setattr(obj.emailer.smtplib, "SMTP", Mock(side_effect=AssertionError("unexpected SMTP call")))
    monkeypatch.setattr(obj.emailer.urllib.request, "urlopen", Mock(side_effect=AssertionError("unexpected POST")))
    return obj


def _change(title):
    return {"niap": {"pcl_all": {"added": [
        {"product_id": 41, "product_name": title, "status_sort": "Certified"}
    ]}}, "alerts": []}


def test_legacy_baseline_and_manual_capture(app):
    assert not app.pe.events(dict(_change("Initial listing"), period_start=""), "2026-03-28")
    manual = {"nato": {"cisco_added": [{"name": "Router", "manufacturer": "Cisco"}]}}
    assert len(app.pe.events(manual, "2026-03-28")) == 1


def test_archive_counts_once_across_all_three_lists(app):
    row = {"product_id": 41, "product_name": "Cisco Test", "status_sort": "Archived"}
    removed = {"name": "Cisco Test", "id": "2026.888", "link": "https://example.org/st_vid41-vr.pdf"}
    diff = {"niap": {key: {"newly_archived": [row]} for key in ("pcl_all", "cisco_ndcpp")},
            "cc_portal": {"products": {"removed": [removed]}}}
    event, = app.pe.events(diff, "2026-12-15")
    assert event["related_url"] == removed["link"]
    assert event["kind"] == "archived"
    assert event["before"] == "Certified" and event["after"] == "Archived"
    removed["name"] = "Another model"
    assert len(app.pe.events(diff, "2026-12-15")) == 2


def test_daily_email_reports_both_activity_and_stale_source(app):
    diff = dict(_change("<b>Router</b> & Co."), source_health={"labs": {
        "label": "Labs", "status": "stale", "detail": "Lightship 0/10"}})
    subject, body = app.reports.daily(diff, "2026-12-24", {"webex_alert": "failed"})
    assert "1 recorded change" in subject and "0 priority alerts" in subject
    assert "Lightship 0/10" in body and "Router &amp; Co." in body and "<b>Router</b>" not in body
    assert "webex alert — failed" in body and "products/41" in body


def test_weekly_uses_completed_utc_week_and_separate_destinations(app, monkeypatch):
    save = app.pe.save
    for day in (13, 14, 16, 17, 18, 19, 20, 21):
        iso = f"2026-12-{day}"
        save(app.root / "diffs" / f"{iso}_diff.json", _change("Record-" + str(day)))
    save(app.root / "2026-12-21.json", {})
    email = Mock(return_value=True)
    webex = Mock(side_effect=lambda message, webhook: None if webhook else True)
    monkeypatch.setattr(app.emailer, "_send_email", email)
    monkeypatch.setattr(app.emailer, "send_message", webex)
    app.main.run_weekly(date(2026, 12, 21))
    subject, content = email.call_args.args
    assert email.call_args.kwargs["recipients"] == ["ops@example.invalid"]
    assert "2026-12-14 to 2026-12-20" in subject
    assert "2026-12-15" in content and "6 of 7" in content
    assert all(f"Record-{day}" in content for day in (14, 16, 17, 18, 19, 20))
    assert "Record-13" not in content and "Record-21" not in content
    assert "Missing comparisons" not in webex.call_args_list[0].args[0]
    with pytest.raises(SystemExit) as duplicate:
        app.main.run_weekly(date(2026, 12, 22))
    assert duplicate.value.code == 0
    email.assert_called_once()
    assert len([c for c in webex.call_args_list if not c.kwargs["webhook"]]) == 1
    saved = app.pe.read(app.root / "delivery" / "2026-12-21-weekly.json")
    assert saved["completed"] and saved["stages"]["weekly_webhook"] == "skipped"


@pytest.mark.parametrize("mode", ["daily", "weekly"])
def test_resume_only_retries_definitely_failed_stage(app, mode):
    day = date(2026, 12, 21)
    send = Mock(return_value=True)
    failed = Mock(side_effect=[False, True])
    first = app.delivery.Delivery(day, mode)
    first.step("email", send)
    first.step("webex", failed)
    with pytest.raises(RuntimeError, match="webex"):
        first.finish()
    assert not app.pe.read(first.path)["completed"]
    retry = app.delivery.Delivery(day, mode, resume=True)
    retry.step("email", send)
    retry.step("webex", failed)
    retry.finish()
    send.assert_called_once()
    assert failed.call_count == 2 and app.pe.read(first.path)["completed"]


@pytest.mark.parametrize("uncertain", ["started", "unconfirmed"])
def test_uncertain_delivery_never_replays_automatically(app, uncertain):
    job = app.delivery.Delivery(date(2026, 12, 21), "daily")
    job.stages["webex"] = uncertain
    job.flush()
    retry = app.delivery.Delivery(date(2026, 12, 21), "daily", resume=True)
    send = Mock(return_value=True)
    retry.step("webex", send)
    send.assert_not_called()
    with pytest.raises(RuntimeError, match="webex"):
        retry.finish()


def test_failed_workflow_email_needs_no_webex_token(app, monkeypatch):
    app.config.WEBEX_BOT_TOKEN = app.config.WEBEX_ROOM_ID = ""
    send = Mock(return_value=True)
    monkeypatch.setattr(app.emailer, "_send_email", send)
    assert app.emailer.send_workflow_failure_alert(run_id="15", stages="Dashboard failed")
    assert "Dashboard failed" in send.call_args.args[1]
    assert send.call_args.kwargs["recipients"] == ["ops@example.invalid"]


def test_smtp_partial_acceptance_not_retried(app, monkeypatch):
    from unittest.mock import MagicMock
    server = MagicMock()
    server.__enter__.return_value.sendmail.return_value = {"two@example.invalid": (452, b"temporarily rejected")}
    monkeypatch.setattr(app.emailer.smtplib, "SMTP", Mock(return_value=server))
    with pytest.raises(app.emailer.UnconfirmedDelivery):
        app.emailer._send_email("Status", "body", ["one@example.invalid", "two@example.invalid"])
    server.__enter__.return_value.sendmail.assert_called_once()


def test_smtp_transient_login_retries_then_accepts(app, monkeypatch):
    from unittest.mock import MagicMock
    server = MagicMock()
    server.__enter__.return_value.login.side_effect = [smtplib.SMTPAuthenticationError(454, b"try later"), None]
    server.__enter__.return_value.sendmail.return_value = {}
    monkeypatch.setattr(app.emailer.smtplib, "SMTP", Mock(return_value=server))
    monkeypatch.setattr(app.emailer.time, "sleep", Mock())
    assert app.emailer._send_email("Status", "body") is True
    app.emailer.time.sleep.assert_called_once_with(15)
    server.__enter__.return_value.sendmail.assert_called_once()


def test_preview_skips_delivery_and_preserves_store(app, tmp_path):
    app.pe.save(app.root / "2026-12-24.json", {})
    app.pe.save(app.root / "diffs/2026-12-24_diff.json", _change("A & B"))
    before = {p: p.read_bytes() for p in app.root.rglob("*.json")}
    out = tmp_path / "preview"
    app.main.run_preview(date(2026, 12, 24), out)
    assert {p: p.read_bytes() for p in app.root.rglob("*.json")} == before
    app.emailer.smtplib.SMTP.assert_not_called()
    app.emailer.urllib.request.urlopen.assert_not_called()
    assert not Path(app.config.DASHBOARD_DIR).exists()
    assert (out / "weekly_email.html").is_file()
    assert len(list(out.glob("*.rss"))) == 5
    assert "A &amp; B" in (out / "daily_status_email.html").read_text()
    assert ElementTree.parse(out / "cc_pulse.rss").findtext(".//item/guid")
    with pytest.raises(SystemExit):
        app.main.run_preview(date(2026, 12, 24), app.root)


def test_feeds_include_exactly_30_dates_and_stable_ids(app, tmp_path):
    data = {"as_of": "2026-12-31", "events": [
        app.pe.events(_change("Cisco product"), day)[0]
        for day in ("2026-12-01", "2026-12-02", "2026-12-31")]}
    app.pe.write_feeds(data, tmp_path)
    def guids(name):
        return [e.text for e in ElementTree.parse(tmp_path / name).findall(".//item/guid")]
    first = guids("cc_pulse.rss")
    assert len(set(first)) == 2 and guids("cc_pulse_cisco.rss") == first
    assert not guids("cc_pulse_standards.rss")
    app.pe.write_feeds(data, tmp_path)
    assert guids("cc_pulse.rss") == first


def test_replay_ignores_future_records_and_reuses_manual_ledger(app):
    day = "2026-12-22"
    baseline = app.main._empty_snapshot()
    snapshot = app.main._empty_snapshot()
    baseline["collected_at"] = "2026-12-21T06:00:00Z"
    snapshot["collected_at"] = day + "T06:00:00Z"
    record = {"manufacturer": "Cisco", "name": "Cisco Test"}
    snapshot["nato"] = {"captured_at": day, "cisco_products": [record]}
    diff = app.main._prepare_diff(baseline, snapshot, date.fromisoformat(day))
    assert not diff["nato"]["cisco_added"] and not diff["alerts"]
    ledger = app.pe.events({"nato": {"cisco_added": [record]}}, day)
    future = app.pe.events(_change("Not yet recorded"), "2026-12-23")
    view = app.pe.view(snapshot, day, diff, archive=({"2026-12-23": future}, ledger))
    assert view["events"] == view["today"] == ledger


def test_daily_resume_after_smtp_failure_skips_accepted_webex(app, monkeypatch):
    day = date(2026, 12, 24)
    announcement = {"id": "1", "title": "NIAP update"}
    diff = {"period_end": day.isoformat(), "niap": {"news": {"added": [announcement]}}}
    app.pe.save(app.root / f"{day}.json", {})
    app.pe.save(app.root / "diffs" / f"{day}_diff.json", diff)
    webex = Mock(return_value=True)
    smtp = Mock(side_effect=[RuntimeError("failed"), True])
    monkeypatch.setattr(app.emailer, "send_message", webex)
    monkeypatch.setattr(app.emailer, "send_operator_email", smtp)
    rec = app.delivery.Delivery(day, "daily")
    rec.step("snapshot", lambda: None, local=True)
    rec.step("comparison", lambda: None, local=True)
    with pytest.raises(RuntimeError, match="daily_status_email"):
        app.main._publish_daily(day, {}, diff, rec)
    app.main.run_resume(day, "daily")
    webex.assert_called_once()
    assert smtp.call_count == 2 and app.pe.read(rec.path)["completed"]
    assert (Path(app.config.DASHBOARD_DIR) / "cc_dashboard.html").is_file()


def test_weekly_resume_sends_only_failed_webex(app, monkeypatch):
    monday = date(2026, 12, 21)
    app.pe.save(app.root / f"{monday}.json", {})
    app.pe.save(app.root / "diffs/2026-12-19_diff.json", _change("One product"))
    smtp = Mock(return_value=True)
    webex = Mock(side_effect=[False, None, True])
    monkeypatch.setattr(app.emailer, "send_message", webex)
    monkeypatch.setattr(app.emailer, "send_operator_email", smtp)
    with pytest.raises(RuntimeError, match="weekly_webex"):
        app.main.run_weekly(monday)
    app.main.run_resume(monday, "weekly")
    smtp.assert_called_once()
    assert [item.kwargs["webhook"] for item in webex.call_args_list] == [False, True, False]
    assert app.pe.read(app.root / "delivery/2026-12-21-weekly.json")["completed"]
