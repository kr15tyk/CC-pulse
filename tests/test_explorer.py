"""Offline regression tests for the standalone dashboard's shared event view."""
import json
import re
from types import SimpleNamespace

import pytest

import dashboard


@pytest.fixture
def render(monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard, "config", SimpleNamespace(
        STAGING_DIR="preview/staging", WATCH_KEYWORDS=[],
        NATO_NIAPCL_URL="", EUCC_REQUIREMENTS_URL="", EUCC_CERTIFICATES_URL="",
        CSFC_PRODUCT_LIST_URL="", CSFC_BASE="", CSFC_PAGES={"announcements": ""},
    ))

    def render_view(view, **extra):
        diff = {"period_end": "2026-12-24T13:00:00Z", "_view": view, **extra}
        dashboard.render_dashboard(diff, str(tmp_path))
        html = (tmp_path / "cc_dashboard.html").read_text(encoding="utf-8")
        payload = re.search(r'<script type="application/json" id="pulse-data">(.*?)</script>', html, re.S)
        return html, json.loads(payload.group(1))

    return render_view


def test_daily_totals_use_the_shared_event_once(render):
    row = dict(id="abc123", date="2026-12-24", title="Cisco router", source="NIAP PCL",
               tags=["cisco"], kind="archived", before="Certified", after="Archived",
               url="https://example.test/product/1")
    # Both NIAP collections report the same product. The public event view
    # already resolved that duplication before the dashboard was rendered.
    raw = {"newly_archived": [{"product_id": "1"}]}
    html, data = render(
        dict(as_of=row["date"], events=[row], today=[row]),
        niap={"pcl_all": raw, "cisco_ndcpp": raw},
        alerts=[dict(row, event_id=row["id"], matched_keywords=["Cisco"])],
    )
    assert "1 change · 1 priority alert" in html
    assert html.count('data-event="abc123"') == 1
    assert 'href="#event-abc123"' in html
    assert "<b>Before</b> Certified" in html and "<b>After</b> Archived" in html
    assert data["events"] == [row]
    assert "today" not in data


def test_reference_uses_config_and_related_alerts_retain_history_links(render, monkeypatch):
    monkeypatch.setattr(dashboard.config, "WATCH_KEYWORDS", ["NDcPP", "Example <watch>"])
    monkeypatch.setattr(dashboard.config, "CC_RELEVANCE_KEYWORDS", ["CNSA"], raising=False)
    alert = dict(source="CSfC Capability Package", title="Annex", kind="updated", event_id="new1",
                 related_event_ids=["old2", "new3"], matched_keywords=["CSfC"])
    html, _ = render(dict(events=[], today=[]), alerts=[alert])
    assert 'id="priority-search"' in html and "Competitor alerts are off" in html
    assert "General watch terms · 2" in html and "Government news terms · 1" in html
    assert "Example &lt;watch&gt;" in html and "Certification and standards" in html
    for key in ("new1", "old2", "new3"):
        assert f'href="#event-{key}"' in html


def test_public_payload_escapes_html_and_excludes_private_details(render):
    title = 'A & B </script><script>alert("untrusted")</script>'
    row = dict(id="abc123", date="2026-12-24", title=title, source="NIAP News",
               tags=[], kind="new", url="javascript:bad()", diagnostic="internal-token")
    html, data = render(
        dict(events=[row], today=[row], delivery="internal-token"),
        source_health={"details": "internal-token"},
    )
    assert "internal-token" not in html
    assert "javascript:bad()" not in html
    assert title not in html
    assert data["events"][0]["title"] == title
    assert not data["events"][0].get("url")


def test_quiet_day_keeps_history_inventory_and_today_deadline(render):
    row = dict(id="n1", title="AnyConnect", source="NATO NIAPCL", status="Listed")
    html, data = render(dict(
        as_of="2026-12-24", history_start="2026-12-18", gaps=["2026-12-21"],
        today=[], events=[dict(row, date="2026-12-19", kind="new")],
        inventory=[row], milestones=[dict(row, days=0, deadline="2026-12-24")],
        nato_date="2026-12-22", freshness={"CCTL Labs": "2026-12-23"},
    ))
    assert "0 changes · 0 priority alerts" in html
    assert "Last manual capture · 2026-12-22" in html
    assert "CCTL Labs</span> 2026-12-23" in html
    assert data["gaps"] == ["2026-12-21"]
    assert data["inventory"] == [row]
    assert data["milestones"][0]["days"] == 0
    assert data["events"][0]["date"] == "2026-12-19"


def test_dashboard_discovers_five_feeds_without_replacing_them(render, tmp_path):
    rss = tmp_path / "cc_pulse.rss"
    rss.write_text("rolling feed", encoding="utf-8")
    html, _ = render({})
    for suffix in ("", "_cisco", "_standards", "_international", "_industry"):
        assert html.count(f'href="cc_pulse{suffix}.rss"') == 2
    assert html.count('rel="alternate" type="application/rss+xml"') == 5
    assert rss.read_text(encoding="utf-8") == "rolling feed"


def test_four_destinations_and_source_filters_use_registry_not_event_tags(render):
    records = [
        dict(source="CC Portal Products", title="EUCC-listed device", tags=["international"]),
        dict(source="EUCC Certificates", title="Same device", tags=[]),
        dict(source="NIAP PCL", title="Archived product", tags=["international"]),
        dict(source="CCTL · atsec", title="Lab news", tags=[]),
    ]
    html, data = render(dict(as_of="2026-12-24", events=records, today=records,
                             milestones=[dict(source="NIAP Protection Profiles", days=1)]))
    assert re.findall(r'data-tab="([^"]+)"', html) == ["today", "watchlist", "competitors", "history"]
    assert data["areas"] == {
        "NIAP PCL": "us", "CC Portal Products": "intl", "EUCC Certificates": "eu",
        "CCTL · atsec": "intl", "NIAP Protection Profiles": "us",
    }
    assert data["events"] == records
    assert 'id="competitors"' in html and 'id="date-options"' in html


def test_source_summary_exposes_only_public_dates_and_states(render):
    html, data = render(dict(
        as_of="2026-12-24", nato_date="2026-12-22",
        freshness={"CCTL Labs": "2026-12-23", "NIAP": "2026-12-24",
                   "NATO NIAPCL": "2026-12-22", "CC Portal": ""},
    ), source_health={"cctl_labs": {"label": "CCTL Labs", "status": "stale",
                                   "detail": "private lab diagnostic"}})
    assert data["health"] == {"CCTL Labs": "Retained", "NIAP": "Current",
                              "NATO NIAPCL": "Manual", "CC Portal": "Unavailable"}
    assert "Partial coverage" not in html and "private lab diagnostic" not in html
    assert 'aria-label="CCTL Labs · Changes unconfirmed"' in html
    assert 'aria-label="CC Portal · Changes unconfirmed"' in html
    assert 'aria-label="NIAP · 0 changes"' in html
    assert 'Last confirmed 2026-12-23 · Check incomplete' in html
    assert 'id="health"' not in html


def test_agency_news_has_its_own_health_and_does_not_display_internal_ids(render):
    article = dict(id="kept", source="CISA Alerts", kind="new", product_id="/node/26007",
                   title="Bulletin", url="https://www.cisa.gov/example")
    product = dict(id="device", source="NIAP PCL", kind="evaluation", product_id="26007")
    records = [article, product]
    html, data = render(dict(as_of="2026-12-24", freshness={"CSfC":"2026-12-24"},
                             today=records, events=records), source_health={
        "csfc": {"label":"CSfC", "status":"healthy", "feeds":{
            "NSA News": {"status":"failed", "detail":"private diagnostic"},
        }},
    })
    assert "private diagnostic" not in html and "/node/26007" not in html
    assert data["events"][0]["id"] == "kept" and article["product_id"] == "/node/26007"
    assert data["events"][1]["product_id"] == "26007"
    assert "Some agency feeds could not be verified" in html
    assert 'aria-label="NSA / CISA news · 1 change"' in html
    assert 'aria-label="CSfC · 0 changes"' in html
    assert '>In evaluation</span>' in html


def test_portal_timing_breakdown_keeps_removal_total_and_handles_unknown_date(render):
    rows = [dict(id=str(i), source="CC Portal Products", title="Example", kind="removed", **extra)
            for i, extra in enumerate([{"archive_timing":"before", "archive_date":"2028-03-05"},
                                       {"archive_timing":"on_or_after", "archive_date":"2026-12-20"}, {}])]
    html, data = render(dict(today=rows, events=rows))
    assert 'id="note-all" hidden>3 removed</span>' in html
    assert '1 removed before listed archive date' in html
    assert '1 removed on or after listed archive date' in html
    assert data["events"] == rows


@pytest.mark.parametrize("stamp", ["", None, "invalid", "2026-12-25"])
def test_unconfirmed_nato_capture_never_looks_current_or_overdue(render, stamp):
    html, data = render(dict(as_of="2026-12-24", nato_date=stamp, freshness={"NATO NIAPCL": stamp}))
    assert data["nato_attention"] and data["nato_age"] == "Capture age unknown"
    assert data["nato_date"] == "" and data["health"]["NATO NIAPCL"] == "Capture age unknown"
    notice = re.search(r'<p id="nato-warning"[^>]*>(.*?)</p>', html, re.S)[1]
    assert "Capture age unknown" in notice
    assert "Overdue" not in notice and "Stale" not in notice
    if stamp:
        assert stamp not in notice
