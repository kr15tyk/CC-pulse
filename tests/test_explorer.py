"""Offline regression tests for the standalone dashboard's shared event view."""
import json
import re
from types import SimpleNamespace

import pytest

import dashboard


@pytest.fixture
def render(monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard, "config", SimpleNamespace(
        STAGING_DIR="docs/staging", WATCH_KEYWORDS=[],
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
