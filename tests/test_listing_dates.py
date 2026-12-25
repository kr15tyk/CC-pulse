"""The date a change was observed does not establish a revocation or extension."""
from copy import deepcopy
import json
import sys
from unittest.mock import patch

import pytest


DAY = "2026-12-24"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("CC_SNAPSHOT_DIR", str(tmp_path))
    monkeypatch.setenv("CC_DIFF_DIR", str(tmp_path / "diffs"))
    monkeypatch.setenv("CC_DRY_RUN", "true")
    # Test suites that mock config during discovery must not affect these imports.
    with patch.dict(sys.modules):
        for name in ("config", "source_health", "pulse_events", "competitor_data", "differ"):
            sys.modules.pop(name, None)
        import pulse_events
        yield pulse_events


def test_recent_portal_comparison_uses_last_listed_date_and_preserves_ids(app):
    start = "2026-12-23T12:58:19+00:00"
    retained = {"id": "2026.0001", "name": "Unchanged"}
    removed = [
        {"id": "2024.1286", "name": "Shared name", "archive_date": "2029-10-05"},
        {"id": "2024.1273", "name": "Shared name", "archive_date": "2029-10-05"},
        {"id": "2024.1349", "name": "Previous day", "archive_date": "2026-12-23"},
        {"id": "2024.1350", "name": "Same day", "archive_date": DAY},
        {"id": "2024.1351", "name": "Invalid", "archive_date": "2026-02-30"},
        {"id": "2024.1352", "name": "Unavailable"},
    ]
    health = {"cc_portal": {"status": "healthy"}}
    old = {"collected_at": start, "source_health": health, "cc_portal": {"products": [retained, *removed]}}
    new = {"source_health": health, "cc_portal": {"products": [retained]}}
    # The original saved diff format only included additions.
    diff = {"period_start": start, "cc_portal": {"products": {"added": []}}}
    original = deepcopy((old, new))
    app._enrich_recent(diff, old, new)
    events = app.events(diff, DAY)
    assert len(events) == len(removed)
    assert (old, new) == original and diff["cc_portal"]["products"]["removed"] == removed
    rows = {e["product_id"]: e for e in events}
    for pid, e in rows.items():
        assert e["id"] == app.identifier(DAY, "CC Portal Products", pid)
        assert e["kind"] == "removed"
    for pid in ("2024.1286", "2024.1273"):
        assert rows[pid]["archive_timing"] == "before"
        assert "before listed archive date 2029-10-05" in app.describe(rows[pid])
    for pid in ("2024.1349", "2024.1350"):
        assert rows[pid]["archive_timing"] == "on_or_after"
        assert "on or after listed archive date" in app.describe(rows[pid])
    for pid in ("2024.1351", "2024.1352"):
        assert "archive_timing" not in rows[pid] and "archive_date" not in rows[pid]
        assert "archive date" not in rows[pid]["detail"]


def test_same_product_in_two_registries_keeps_one_archive_event(app):
    diff = {
        "niap": {"pcl_all": {"newly_archived": [
            {"product_id": 11539, "product_name": "Device", "status_sort": "Archived"},
        ]}},
        "cc_portal": {"products": {"removed": [
            {"id": "2024.1345", "name": "Device", "archive_date": "2026-12-23",
             "link": "https://www.commoncriteriaportal.org/st_vid11539-vr.pdf"},
        ]}},
    }
    item, = app.events(diff, DAY)
    assert item["id"] == app.identifier(DAY, "NIAP PCL", "11539")
    assert item["kind"] == "archived" and item["archive_timing"] == "on_or_after"
    assert "Also left CC Portal (2024.1345)" in item["detail"]
    assert "listed archive date 2026-12-23" in item["detail"]


def _product(**extra):
    return {"product_id": 11415, "product_name": "Router", "vendor_id_name": "Cisco",
            "status_sort": "Certified", "sunset_date": "2026-05-29T00:00:00Z",
            "am_sort": "2027-05-29T00:00:00Z", **extra}


def test_post_sunset_maintenance_preserves_status_and_never_creates_a_reminder(app):
    from competitor_data import build_catalog, public_catalog

    row = _product(active_maintenances=[{"maintenance_id": 1, "title": "internal-only"},
                                       {"maintenance_id": 2}, None, {}])
    snapshot = {"collected_at": DAY + "T13:00:00Z", "niap": {"pcl": [row]}}
    original = deepcopy(snapshot)
    v = app.view(snapshot, DAY, archive=({}, []), include_catalog=True)
    assert v["events"] == v["today"] == v["milestones"] == []
    assert v["catalog"] == build_catalog(snapshot) == public_catalog(v["catalog"])
    product, = v["catalog"]["products"]
    watch, = v["inventory"]
    event, = app.events({"niap": {"pcl_all": {"updated": [row]}}}, DAY)
    for item in (product, watch, event):
        assert item["past_sunset"] is True and item["sunset_date"] == "2026-05-29"
        assert item["maintenance_count"] == 2
        assert "internal-only" not in json.dumps(item)
        assert "2027-05-29" not in json.dumps(item)
    assert product["status"] == watch["status"] == "Certified"
    assert product["deadline"] == "2026-05-29" and not watch["deadline"]
    assert "Maintenance on file" in app.describe(event)
    assert snapshot == original


@pytest.mark.parametrize("value", [None, [], "unknown", [None, {}, "unverified", {"unrelated": True}]])
def test_unconfirmed_maintenance_makes_no_claim(app, value):
    item = app.record(DAY, "NIAP PCL", "updated", _product(active_maintenances=value))
    assert item["past_sunset"] and "maintenance_count" not in item
    assert "Maintenance" not in item["detail"]


@pytest.mark.parametrize("status,sunset", [
    ("Archived", "2026-05-29"), ("In Progress", "2026-05-29"),
    ("Certified", DAY), ("Certified", "2026-12-25"), ("Certified", None),
    ("Certified", "2026-07-01invalid"), ("Certified", "2026-02-30"),
])
def test_neutral_for_other_statuses_and_non_past_or_unknown_dates(app, status, sunset):
    row = _product(status_sort=status, sunset_date=sunset, active_maintenances=[{"maintenance_id": 1}])
    assert app.niap_sunset_context(row, DAY) == {}
    assert app.niap_sunset_context(_product(), None) == {}
