"""Test the shared public projection with saved records and no external calls."""
import importlib
import json
import re
import sys
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest


@pytest.fixture
def app(monkeypatch, tmp_path):
    # Legacy test modules substitute mocks for these modules at collection.
    for name in ("config", "source_health", "pulse_events", "dashboard"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setenv("CC_SNAPSHOT_DIR", str(tmp_path))
    monkeypatch.setenv("CC_DIFF_DIR", str(tmp_path / "diffs"))
    monkeypatch.setenv("CC_DRY_RUN", "true")
    return SimpleNamespace(pe=importlib.import_module("pulse_events"),
                           dashboard=importlib.import_module("dashboard"), root=tmp_path)


DAY = "2026-12-24"
LINK = "https://www.niap-ccevs.org/products/11632"


def component(role="IPsec VPN Gateway"):
    return dict(name="Cisco Router, as detailed in VID 11631", href=LINK, type=role, vendor="Cisco",
                text=f"{role} | Cisco | Cisco Router, as detailed in VID 11631 | IOS 17.5 | "
                     "NIAP Validation Completed (at Example Lab) | 2025.12.01 | Use the evaluated configuration.")


def render(app, view):
    app.dashboard.render_dashboard({"_view": view}, str(app.root))
    page = (app.root / "cc_dashboard.html").read_text(encoding="utf-8")
    data = json.loads(re.search(r'id="pulse-data">(.*?)</script>', page, re.S)[1])
    return page, data


def test_separate_program_products_and_agency_news_across_history_and_rss(app):
    old = dict(id="saved-id", date="2026-12-23", source="CSfC Feed · NSA News", kind="new",
               title="Older news", tags=["industry"], url="", profile="", before="", after="", detail="")
    diff = {"csfc": {
        "pages": {"apl": {"added": [component()]}, "schedule": {"updated": [
            dict(name="Mobile access", phase="Review", version="2", projected_release="TBD",
                 old_values={"projected_release": "Q4", "version": "1"})]}},
        "feeds": {"CISA Alerts": [{"id": "123", "title": "Agency bulletin"}]},
    }}
    view = app.pe.view({}, DAY, diff, archive=({old["date"]: [old]}, []))
    groups = {g["label"]: g["count"] for g in app.dashboard._daily_groups(view["today"])}
    assert groups["CSfC products"] == groups["CSfC program"] == groups["NSA / CISA news"] == 1
    assert sum(groups.values()) == 3
    assert old["source"] == "CSfC Feed · NSA News"
    records = {row["source"]: row for row in view["events"]}
    assert records["NSA News"]["id"] == "saved-id"
    assert records["CISA Alerts"]["id"] == app.pe.identifier(DAY, "CSfC Feed · CISA Alerts", "123")
    schedule = records["CSfC Schedule"]
    assert schedule["id"] == app.pe.identifier(DAY, "CSfC Schedule", "Mobile access")
    assert "Q4" in schedule["before"] and "TBD" in schedule["after"] and not view["milestones"]
    app.pe.write_feeds(view, app.root)
    xml = ElementTree.parse(app.root / "cc_pulse.rss")
    titles = [item.text for item in xml.findall("channel/item/title")]
    assert "New · CISA Alerts · Agency bulletin" in titles
    assert "New · NSA News · Older news" in titles
    assert not any("CSfC Feed" in title for title in titles)


def test_component_identity_includes_role_name_and_software_and_keeps_legacy_links(app):
    row = component()
    other = dict(row, type="Traffic Filtering Firewall")
    records = [row, other, dict(row, name="Another router"),
               dict(row, version="IOS 17.6"), dict(row, version="IOS 17.7")]
    changes = app.pe.events({"csfc": {"pages": {"apl": {"added": records}}}}, DAY)
    assert len({x["id"] for x in changes}) == len(records)
    legacy = app.pe.identifier(DAY, "CSfC APL", (LINK, row["name"], row["type"]))
    assert any(x["id"] == legacy for x in changes)
    assert all(x["kind"] == "new" for x in changes)


def test_watchlist_preserves_listed_components_with_archived_niap_status(app):
    snapshot = {
        "niap": {"pcl": [{"product_id": 11632, "product_name": "Cisco Router", "v_id": "11631",
                           "status_sort": "Archived", "certification_date": "2025-12-01T00:00:00Z"}]},
        "csfc": {"apl_structured": [component(), component("IPS")]},
    }
    view = app.pe.view(snapshot, DAY, archive=({}, []))
    _, data = render(app, view)
    rows = [item for item in data["inventory"] if item["source"] == "CSfC APL"]
    assert {r["role"] for r in rows} == {"IPsec VPN Gateway", "IPS"}
    assert all(r["niap_status"] == "Archived" and r["csfc_status"] == "Listed"
               for r in data["inventory"])
    for row in rows:
        assert row["status"] == "Listed"
        assert row["product_id"] == "11632" and row["vid"] == "11631"
        assert row["version"] == "IOS 17.5" and row["lab"] == "Example Lab"
        assert row["csfc_date"] == "2025-12-01" and row["notes"] == "Use the evaluated configuration."
        assert row["url"] == LINK and row["csfc_url"] == app.pe.config.CSFC_PRODUCT_LIST_URL
    assert "product_id" not in snapshot["csfc"]["apl_structured"][0]


def test_nato_updated_uses_prior_name_and_only_restores_exact_product_links(app):
    direct = "https://www.ia.nato.int/niapc/Product/1234"
    app.pe.save(app.root / "links" / "nato.json", {"router 17.5": direct})
    updated = {"name": "Router 17.5", "old_values": {"name": "Router 17.4"}}
    snapshot = {"nato": {"cisco_products": [updated, {"name": "Router 17.6"}], "captured_at": DAY}}
    view = app.pe.view(snapshot, DAY, {"nato": {"cisco_updated": [updated]}}, archive=({}, []))
    event, = view["today"]
    assert (event["kind"], event["before"], event["after"]) == ("updated", "Router 17.4", "Router 17.5")
    assert event["url"] == view["inventory"][0]["url"] == direct
    assert view["inventory"][1]["catalogue_search"]
    assert "link" not in updated


@pytest.mark.parametrize("date, expected", [
    ("2026-12-17", "7 days old"), ("2026-12-16", "8 days old · Overdue"),
    ("2026-12-10", "14 days old · Overdue"), ("2026-12-09", "15 days old · Stale"),
])
def test_manual_capture_age_uses_report_date(app, date, expected):
    data = app.dashboard._explorer_data({"as_of": DAY, "nato_date": date}, str)
    assert data["nato_age"] == expected
