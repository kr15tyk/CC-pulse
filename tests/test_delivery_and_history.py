"""Exercise daily/weekly delivery and recorded history without network access."""
from datetime import date, datetime, timedelta, timezone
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
            ("config", "pulse_events", "emailer", "reports", "delivery", "differ", "main")}
    obj = SimpleNamespace(**mods, root=tmp_path / "data", pe=mods["pulse_events"])
    obj.config.DASHBOARD_DIR = str(tmp_path / "site")
    monkeypatch.setattr(obj.emailer.smtplib, "SMTP", Mock(side_effect=AssertionError("unexpected SMTP call")))
    monkeypatch.setattr(obj.emailer.urllib.request, "urlopen", Mock(side_effect=AssertionError("unexpected POST")))
    return obj


def _change(title):
    return {"niap": {"pcl_all": {"added": [
        {"product_id": 41, "product_name": title, "status_sort": "Certified"}
    ]}}, "alerts": []}


def test_feed_publication_and_removal_context_keep_ids_and_delivery_selection(app, tmp_path):
    article = {"id": "/node/26007", "title": "Agency bulletin",
               "published": "Wed, 23 Dec 26 12:00:00 +0000"}
    day = "2026-12-24"
    diff = {"csfc": {"feeds": {"CISA Alerts": [article]}},
            "cc_portal": {"products": {"removed": [
                {"id": "2024.01", "name": "Router", "archive_date": "2027-05-01"},
                {"id": "2024.02", "name": "Gateway", "archive_date": day}]}}}
    view = app.pe.view({}, day, diff, archive=({}, []))
    news, = [r for r in view["today"] if r["source"] == "CISA Alerts"]
    assert news["detail"] == "Published 2026-12-23" and news["date"] == day
    article["published"] = "unknown"
    retry = app.pe.events(diff, day)
    assert {r["id"] for r in retry} == {r["id"] for r in view["today"]}
    assert not any("Published" in r["detail"] for r in retry)
    app.reports.prioritize(diff, view["today"])
    assert diff["alerts"] == []
    _, email = app.reports.daily(dict(diff, _view=view), day)
    app.pe.write_feeds(view, tmp_path)
    items = ElementTree.parse(tmp_path / "cc_pulse.rss").findall(".//item")
    assert len(items) == 3
    for when in ("before", "on or after"):
        label = f"Removed {when} listed archive date"
        assert label in email and any(label in item.findtext("title") for item in items)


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


def test_staging_keeps_saved_data_and_published_site_untouched(app, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["main.py", "--staging"])
    app.config.DASHBOARD_DIR = "docs"
    app.pe.save(app.root / "2026-12-24.json", {})
    app.pe.save(app.root / "diffs/2026-12-24_diff.json", _change("Local preview"))
    before = {p: p.read_bytes() for p in app.root.rglob("*.json")}
    app.main.main()
    out = Path("preview/staging")
    page = (out / "cc_dashboard.html").read_text()
    assert "Local preview" in page and "noindex" in page
    assert len(list(out.glob("*.rss"))) == 5
    assert not Path("docs").exists()
    assert {p: p.read_bytes() for p in app.root.rglob("*.json")} == before
    app.emailer.smtplib.SMTP.assert_not_called()
    app.emailer.urllib.request.urlopen.assert_not_called()


def test_optional_webex_guide_links_to_all_views_and_all_history(app, monkeypatch):
    post = Mock(return_value=True)
    monkeypatch.setattr(app.emailer, "send_message", post)
    assert app.emailer.send_readme_message()
    post.assert_called_once()
    message = post.call_args.args[0]
    site = "https://kr15tyk.github.io/CC-pulse/"
    for query in ("", "?tab=watchlist", "?tab=competitors", "?tab=history&period=all"):
        assert f"({site}cc_dashboard.html{query})" in message
    for guide in ("cc-pulse-team-walkthrough.html", "webex.html"):
        assert f"({site}{guide})" in message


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
    assert all("Competitor catalog unavailable" in call.args[0] for call in smtp.call_args_list)
    assert (Path(app.config.DASHBOARD_DIR) / "cc_dashboard.html").is_file()


@pytest.mark.parametrize("failure", ["build", "presentation", "empty"])
def test_optional_catalog_warning_keeps_daily_delivery_complete(app, monkeypatch, tmp_path, caplog, failure):
    from scripts.check_delivery import inspect_run

    day = date(2026, 12, 24)
    diff = _change("Change still recorded")
    catalog = importlib.import_module("competitor_data")
    snapshot = {"niap": {"pcl": [{"product_id": 41, "status_sort": "Certified",
                                   "vendor_id_name": "Vendor", "product_name": "Router"}]}}
    if failure == "build":
        monkeypatch.setattr(catalog, "build_catalog", Mock(side_effect=ValueError("private-diagnostic")))
    elif failure == "presentation":
        original = catalog.public_catalog
        def project(rows, safe_url=None):
            if safe_url is not None:
                raise ValueError("private-diagnostic")
            return original(rows)
        monkeypatch.setattr(catalog, "public_catalog", project)
    else:
        snapshot = {}
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    operator, team = Mock(return_value=True), Mock()
    monkeypatch.setattr(app.emailer, "send_operator_email", operator)
    monkeypatch.setattr(app.emailer, "send_message", team)
    receipt = app.delivery.Delivery(day, "daily")
    receipt.step("snapshot", lambda: app.pe.save(app.root / f"{day}.json", snapshot), local=True)
    receipt.step("comparison", lambda: app.pe.save(app.root / "diffs" / f"{day}_diff.json", diff), local=True)
    app.main._publish_daily(day, snapshot, diff, receipt)
    saved = app.pe.read(receipt.path)
    assert saved["warnings"] == ["competitor_catalog_unavailable"]
    assert saved["completed"] and not saved["errors"] and not inspect_run(app.root, day, "daily")
    assert set(saved["stages"]) == {"snapshot", "comparison", "render", "daily_status_email"}
    team.assert_not_called()
    operator.assert_called_once()
    subject, body = operator.call_args.args
    assert "Competitor catalog unavailable" in subject and "Competitor catalog unavailable" in body
    assert "Competitor catalog unavailable" in summary.read_text()
    site = Path(app.config.DASHBOARD_DIR)
    html = (site / "cc_dashboard.html").read_text()
    assert 'id="catalog-warning"' in html and "Change still recorded" in html and "Change still recorded" in body
    assert len(list(site.glob("*.rss"))) == 5 and "Change still recorded" in (site / "cc_pulse.rss").read_text()
    assert "private-diagnostic" not in caplog.text + str(saved) + subject + body + html + summary.read_text()


@pytest.mark.parametrize("capture", [None, "invalid", "2025-10-03junk", "future", "later", "earlier"])
def test_redash_uses_only_confirmed_manual_dates(app, monkeypatch, capture):
    today = datetime.now(timezone.utc).date()
    day = today - timedelta(days=3)
    captured = {"future": str(today + timedelta(days=7)), "later": str(today - timedelta(days=1)),
                "earlier": str(today - timedelta(days=5))}.get(capture, capture)
    snapshot = {"nato": {"captured_at": captured},
                "source_health": {"nato": {"label": "NATO NIAPCL", "status": "healthy", "checked_at": str(day)}}}
    app.pe.save(app.root / f"{day}.json", snapshot)
    app.pe.save(app.root / "diffs" / f"{day}_diff.json", {})
    render = Mock(return_value=())
    monkeypatch.setattr(app.main, "_render", render)
    app.main.run_redash()
    view = render.call_args.args[0]["_view"]
    assert view["as_of"] == (captured if capture == "later" else str(day))
    assert view["nato_date"] == view["freshness"]["NATO NIAPCL"]
    assert view["nato_date"] == (captured if capture in ("later", "earlier") else "")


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


def _component(name, role, version="1.0", vendor="Cisco"):
    link = "https://www.niap-ccevs.org/products/11999"
    return dict(vendor=vendor, type=role, name=name, version=version, href=link,
                text=" | ".join((role, vendor, name, version)))


def test_same_title_technical_decisions_route_by_identifier(app):
    day = "2026-12-09"
    title = "Updates to FCS_CKM.1/WPA and FCS_CKM.2/GTK Tests for MOD_WLAN_AS"
    old = dict(identifier="TD1059", title=title, old_status="Published", new_status="Archived")
    new = dict(identifier="TD1071", title=title)
    diff = {"niap": {"tds": {"added": [new], "newly_archived": [old]}}}
    diff["alerts"] = app.differ.flag_alerts(diff)
    events = app.pe.events(diff, day)
    app.reports.prioritize(diff, events)
    ids = {a["record_id"]: a["event_id"] for a in diff["alerts"]}
    assert ids == {e["product_id"]: e["id"] for e in events}
    assert set(ids) == {"TD1059", "TD1071"}
    receipt = app.delivery.Delivery(day, "daily", preview=True)
    app.main._fire_alerts(diff, app.emailer, receipt)
    messages = receipt.messages
    generic, dedicated = messages["webex_alert"], messages["new_tds_webex"]
    assert "TD1059 —" in generic and "TD1071" not in generic and "ARCHIVED" in generic
    assert "TD1071 —" in dedicated and "TD1059" not in dedicated
    assert ids["TD1059"] in generic
    subject, body = messages["alert_email"]
    assert "Certification and standards (2)" in subject and "Cisco" not in subject
    for ident in ids:
        assert ident + " —" in body and ids[ident] in body


def test_stored_replay_preserves_distinct_decisions_from_legacy_diffs(app, monkeypatch):
    monkeypatch.delitem(sys.modules, "scripts.webex.replay_stored", raising=False)
    replay = importlib.import_module("scripts.webex.replay_stored")
    title = "Shared decision title"
    rows = [dict(source="NIAP TD", title=title, kind=kind,
                 url="https://www.niap-ccevs.org/technical-decisions/" + ident)
            for ident, kind in (("TD1059", "archived"), ("TD1071", "new"))]
    other = dict(source="NIAP News", title=title, kind="new")
    new = dict(identifier="TD1071", title=title)
    app.pe.save(app.root / "diffs/2026-12-09_diff.json", {
        "niap": {"tds": {"added": [new]}}, "alerts": [*rows, other]})
    webex = replay.select("2026-12-09", None, None, "webex")
    assert [group[2] for group in webex] == [[rows[0], other], [new]]
    assert replay.select("2026-12-09", None, None, "webhook")[0][2] == [*rows, other]
    with pytest.raises(ValueError, match="found 2"):
        replay.select("2026-12-09", "NIAP TD", title, "webex")


def test_celebrating_a_certification_does_not_hide_unrelated_same_title_changes(app):
    day = "2026-12-09"
    title = "Cisco Example"
    product = dict(product_id=13, product_name=title, vendor_id_name="Cisco", status_sort="Certified")
    diff = {"niap": {"cisco_ndcpp": {"added": [product]},
                     "pcl_all": {"added": [product], "removed": [dict(product, product_id=14)]}},
            "cc_portal": {"products": {"added": [{"id": 15, "name": title, "vendor": "Cisco"}]}}}
    app.reports.prioritize(diff, app.pe.events(diff, day))
    receipt = app.delivery.Delivery(day, "daily", preview=True)
    app.main._fire_alerts(diff, app.emailer, receipt)
    messages = receipt.messages
    assert title in messages["niap_cisco_cert_celebration_webex"]
    for text in (messages["webex_alert"], messages["alert_email"][1]):
        assert "/products/14" in text and "/products/13" not in text
        assert "CC Portal" in text


def _csfc_preview(app, **changes):
    day = "2026-12-02"
    diff = {"csfc": {"pages": {"apl": changes}}}
    diff["alerts"] = app.differ.flag_alerts(diff)
    events = app.pe.events(diff, day)
    app.reports.prioritize(diff, events)
    receipt = app.delivery.Delivery(day, "daily", preview=True)
    app.main._fire_alerts(diff, app.emailer, receipt)
    return events, diff["alerts"], receipt.messages


def test_csfc_revision_combines_changed_paragraphs_but_preserves_activity(app):
    old = [{"text": "The Continuous Monitoring (CM) Annex Version 1.1.0 governs CSfC."},
           {"text": "Download the Continuous Monitoring Annex V1.1.0 for CSfC.", "href": "https://www.nsa.gov/old.pdf"}]
    new = [{"text": "The CSfC Continuous Monitoring Annex 2.0.0 defines " + "monitoring " * 18},
           {"text": "Download the Continuous Monitoring Annex V2.0.0 for CSfC.", "href": "https://www.nsa.gov/new.pdf"}]
    diff = {"csfc": {"pages": {"cap_packages": {"added": new, "removed": old}}}}
    diff["alerts"] = app.differ.flag_alerts(diff)
    events = app.pe.events(diff, "2026-11-26")
    assert len(events) == len(diff["alerts"]) == 4
    app.reports.prioritize(diff, events)
    alert, = diff["alerts"]
    assert alert["category"] == "Certification and standards"
    assert alert["url"].endswith("/new.pdf") and alert["kind"] == "updated"
    assert "1.1.0 → 2.0.0" in alert["detail"]
    assert {alert["event_id"], *alert["related_event_ids"]} == {e["id"] for e in events}
    assert app.pe.events(diff, "2026-11-26") == events
    assert "1 Priority Alert" in app.emailer.build_webex_alert([alert])
    assert "1 priority alert" in app.reports.daily(diff, "2026-11-26")[0]


def test_csfc_ambiguous_versions_and_unrelated_packages_stay_separate(app):
    diff = {"csfc": {"pages": {"cap_packages": {
        "added": [{"text": "CSfC Continuous Monitoring Annex 2.0"},
                  {"text": "CSfC Continuous Monitoring Annex 3.0"},
                  {"text": "CSfC Mobile Access Capability Package 2.0"}],
        "removed": [{"text": "CSfC Continuous Monitoring Annex 1.0"}]}}}}
    diff["alerts"] = app.differ.flag_alerts(diff)
    app.reports.prioritize(diff, app.pe.events(diff, "2026-11-26"))
    assert len(diff["alerts"]) == 4
    assert all("related_event_ids" not in a for a in diff["alerts"])


def test_long_names_and_shared_niap_links_yield_one_priority_per_role(app):
    product = "Adaptive Security Appliance " + " on Firepower" * 12
    roles = ["IPsec VPN Gateway", "Traffic Filtering Firewall", "IPS"]
    rows = [_component(product, role) for role in roles]
    events, alerts, messages = _csfc_preview(app, removed=rows)
    assert len(events) == len(alerts) == 3
    assert {a["event_id"] for a in alerts} == {e["id"] for e in events}
    assert {a["role"] for a in alerts} == set(roles)
    assert "3 Priority Alerts" in messages["webex_alert"]
    assert "Cisco activity (3)" in messages["alert_email"][0]
    assert "3 priority alerts" in messages["daily_status_email"][0]
    assert not any("celebration" in key for key in messages)


def test_component_and_vendor_identity_drive_announcements(app):
    added = [_component("Router", "Firewall"), _component("Router", "Firewall", "2.0")]
    events, alerts, messages = _csfc_preview(app, added=added, removed=[_component("Router", "VPN")])
    assert len(events) == len(alerts) == 3
    subject, body = messages["csfc_cisco_cert_email"]
    msg = messages["csfc_cisco_cert_celebration_webex"]
    assert "2 New Cisco CSfC Listings" in subject
    assert "2 New Listings" in msg
    assert "certification" not in (msg + body + subject).lower()
    assert app.config.CSFC_PRODUCT_LIST_URL in msg and app.config.CSFC_PRODUCT_LIST_URL in body
    assert "VPN" in messages["webex_alert"] and "VPN" not in msg
    assert "alert_email" in messages
    other = _component("Gateway interoperable with Cisco equipment", "IPsec", vendor="Example")
    _, _, messages = _csfc_preview(app, added=[other])
    assert not any("celebration" in key for key in messages)


def test_repeat_roles_survive_reordering_or_removing_first_listing(app):
    a, b = [_component(n, "Firewall") for n in ("Router A", "Router B")]
    compare = app.differ._diff_csfc_apl
    assert not any(compare([a, b], [b, a]).values())
    assert compare([a, b], [b]) == {"added": [], "removed": [a], "updated": []}
    revised = dict(b, text=b["text"] + " updated")
    result = compare([a, b], [revised, a])
    assert not result["removed"] and not result["added"]
    assert result["updated"][0]["_old_text"] == b["text"]


def test_selection_hashes_detect_in_place_updates_without_token_noise(app):
    def collected(token, fingerprint):
        url = "https://example.org/firewall.pdf?ver=" + token
        return {"selection_links": {"Firewall": url},
                "selection_documents": {"Firewall": {"url": url, "sha256": fingerprint}}}
    compare = app.differ.diff_csfc
    old = collected("1", "first")
    assert not compare(old, collected("2", "first"))["selection_links"]
    assert not compare(collected("1", ""), old)["selection_links"]
    diff = {"csfc": compare(old, collected("1", "revised"))}
    assert diff["csfc"]["selection_links"]["Firewall"]["hash_changed"]
    assert len(app.differ.flag_alerts(diff)) == 1
    assert len(app.pe.events(diff, "2026-12-24")) == 1


def test_schedule_and_added_package_baseline_preserve_real_revisions(app):
    compare = app.differ.diff_csfc
    def project(name, eta):
        return {"name": name, "phase": "Draft", "projected_release": eta,
                "href": "https://example.org/schedule", "text": name + " " + eta}
    def data(eta):
        return {"component_schema": 2, "pages": {"schedule": [project("One", "TBD"), project("Two", eta)]},
                "documents": {"campus_wlan": {"sha256": "changed"}, "data_at_rest": {"sha256": "first"}}}
    old = {"documents": {"campus_wlan": {"sha256": "original"}}}
    rollout = compare(old, data("TBD"))
    assert "schedule" not in rollout["pages"] and not rollout["documents"]["added"]
    assert rollout["documents"]["updated"][0]["key"] == "campus_wlan"
    delta = compare(data("TBD"), data("2027 Q2"))
    schedule = delta["pages"]["schedule"]
    assert not schedule["added"] and not schedule["removed"]
    assert schedule["updated"][0]["old_values"] == {"projected_release": "TBD"}
    assert app.pe.events({"csfc": delta}, "2026-12-24")[0]["source"] == "CSfC Schedule"


def test_nato_releases_and_lapsed_capture_stay_visible(app):
    old = {"name": "Cisco 9300 (IOS-XE 17.15.2)", "link": "https://www.ia.nato.int/niapc/Product/X_1"}
    new = dict(old, name="Cisco 9300 (IOS-XE 17.15.3)")
    delta = app.differ.diff_nato({"cisco_products": [old]}, {"cisco_products": [new]})
    assert not delta["cisco_added"] and not delta["cisco_renamed"]
    events = app.pe.events({"nato": delta}, "2026-12-24")
    assert len(events) == 1 and events[0]["kind"] == "updated"
    assert "17.15.2" in events[0]["before"] and "17.15.3" in events[0]["after"]
    health = {"nato": {"label": "NATO", "mode": "manual", "status": "healthy",
                       "capture_overdue": True, "captured_at": "2026-12-15"}}
    _, message = app.reports.daily({"source_health": health}, "2026-12-24")
    assert "Weekly check overdue" in message and "2026-12-15" in message


def test_partial_document_gap_is_not_reported_as_a_full_csfc_failure(app):
    health = {"csfc": {"label": "CSfC", "status": "failed", "partial": True,
                      "detail": "Selection PDF unavailable · VoIP Applications",
                      "feeds": {"NSA News": {"label": "NSA News", "status": "stale", "detail": "previous items retained"}}}}
    _, summary = app.reports.daily({"source_health": health}, "2026-12-24")
    _, alert = app.emailer.build_source_health_email(health)
    assert "CSfC — partial coverage" in summary and "VoIP Applications" in summary
    assert "NSA News — stale" in summary and "CSfC feed" not in summary
    assert "PARTIAL COVERAGE" in alert and "FAILED" not in alert
