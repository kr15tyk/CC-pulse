"""Exercise opt-in competitor rules and read-only replay with synthetic registry rows."""

import importlib
import json
import sys
from copy import deepcopy
from types import SimpleNamespace

import pytest

from competitor_alerts import DEFAULT_VENDORS, candidates


@pytest.fixture
def app(monkeypatch, tmp_path):
    # Other suites substitute a test config during discovery.
    for name in ("config", "main", "differ", "reports", "pulse_events", "source_health",
                 "scripts.preview_competitor_alerts"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delenv("CC_COMPETITOR_ALERT_VENDORS", raising=False)
    monkeypatch.setenv("CC_SNAPSHOT_DIR", str(tmp_path))
    monkeypatch.setenv("CC_DRY_RUN", "true")
    preview = importlib.import_module("scripts.preview_competitor_alerts")
    return SimpleNamespace(preview=preview, pe=preview.pe, config=preview.config,
                           reports=importlib.import_module("reports"))


def product(vendor="HPE Juniper Networking", **extra):
    return dict(product_id=123, vendor_id_name=vendor, product_name="Router",
                status_sort="Certified", **extra)


def test_disabled_until_team_opts_in_and_multiple_profiles_give_one_alert(app, monkeypatch):
    item = product(protection_profiles=[{"pp_short_name": pp} for pp in
                                        ("CPP_ND_V3.0E", "MOD_WLANC_v1.0", "Other", "CPP_ND_V3.0E")])
    entries = app.pe.events({"niap": {"pcl_all": {"added": [item]}}}, "2026-12-01")
    assert app.config.COMPETITOR_ALERT_VENDORS == ()
    assert candidates(entries, []) == []
    diff = {}
    app.reports.prioritize(diff, entries)
    assert diff["alerts"] == []
    monkeypatch.setattr(app.config, "COMPETITOR_ALERT_VENDORS", ("juniper", "Juniper"))
    app.reports.prioritize(diff, entries)
    alert, = diff["alerts"]
    assert alert["competitor"] == "Juniper"
    assert alert["vendor"] == "HPE Juniper Networking"
    assert alert["record_id"] == "123" and alert["event_id"] == entries[0]["id"]
    assert alert["monitored_profiles"] == ["CPP_ND_V3.0E", "MOD_WLANC_v1.0"]
    assert "CPP_ND_V3.0E" in alert["detail"]
    assert alert["category"] == "Industry intelligence"


def test_only_selected_semantic_changes_and_confirmed_early_removals(app):
    day = "2026-12-24"

    def event(source, kind, vendor, **extra):
        return app.pe.record(day, source, kind, dict(name="Test device", vendor=vendor, **extra))

    first = event("NIAP PCL", "evaluation", "Fortinet, Inc.")
    early = event("CC Portal Products", "removed", "Palo Alto Networks, Inc.", archive_date="2027-01-01")
    skipped = [
        event("NIAP PCL", "updated", "Juniper"),
        event("NIAP PCL", "archived", "Juniper"),
        event("NIAP PCL", "listed", "Juniper"),
        event("NIAP PCL", "certified", "Cisco Systems, Inc."),
        event("NIAP PCL", "certified", "Fortinetics"),
        event("NIAP PCL", "certified", "Unrelated"),
        event("CSfC APL", "updated", "HPE Aruba Networking", type="VPN Gateway"),
        event("CC Portal Products", "new", "Juniper", certified=day),
        event("CC Portal Products", "removed", "Juniper", archive_date=day),
        event("CC Portal Products", "removed", "Juniper", archive_date="unknown"),
    ]
    # IDs can coincide for synthetic source rows without a registry ID.
    assert candidates(skipped, [], (*DEFAULT_VENDORS, "Cisco")) == []
    rows = candidates([first, early], [], DEFAULT_VENDORS)
    assert [a["competitor"] for a in rows] == ["Fortinet", "Palo Alto Networks"]
    assert "before" in rows[1]["detail"] and "2027-01-01" in rows[1]["detail"]


def test_early_portal_removal_combined_with_niap_archive_only_counts_once(app):
    portal = dict(id="2024.1345", vendor="Juniper", name="Router", archive_date="2027-12-01",
                  link="https://www.commoncriteriaportal.org/st_vid123-vr.pdf")
    diff = {
        "niap": {"pcl_all": {"newly_archived": [dict(product(), status_sort="Archived")]}},
        "cc_portal": {"products": {"removed": [portal]}},
    }
    entries = app.pe.events(diff, "2026-12-24")
    alert, = candidates(entries, [], DEFAULT_VENDORS)
    assert alert["record_id"] == "123" and "before" in alert["reason"]
    assert candidates(entries, [{"related_event_ids": [alert["event_id"]]}], DEFAULT_VENDORS) == []


def test_component_roles_stay_separate_and_existing_alerts_take_precedence(app):
    def role(kind, name):
        return app.pe.record("2026-12-05", "CSfC APL", kind, {
            "name": "Gateway", "vendor": "Aruba, a Hewlett Packard Enterprise Company",
            "link": "https://www.niap-ccevs.org/products/123", "type": name,
        })
    a, b = role("removed", "Firewall"), role("new", "VPN")
    entries = [a, b, b]
    original = deepcopy(entries)
    assert [v["role"] for v in candidates(entries, [], DEFAULT_VENDORS)] == ["Firewall", "VPN"]
    result, = candidates(entries, [{"event_id": a["id"]}], DEFAULT_VENDORS)
    assert result["role"] == "VPN" and result["competitor"] == "HPE Aruba"
    assert result["url"] == b["url"] and result["source"] == "CSfC APL"
    assert entries == original


def test_cli_replays_saved_pairs_without_publishing_or_modifying_data(app, tmp_path, monkeypatch, capsys):
    app.pe.save(tmp_path / "2026-12-01.json", {"collected_at": "2026-12-01", "niap": {"pcl": []}})
    with pytest.raises(ValueError, match="at least two"):
        app.preview.replay(tmp_path, DEFAULT_VENDORS)
    app.pe.save(tmp_path / "2026-12-03.json", {"collected_at": "2026-12-03", "niap": {"pcl": [product()]}})
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    monkeypatch.setattr(app.config, "COMPETITOR_ALERT_VENDORS", ("Juniper",))
    monkeypatch.setattr(sys, "argv", ["preview_competitor_alerts", "--vendor", "Juniper", "--json"])
    app.preview.run()
    summary = json.loads(capsys.readouterr().out)
    assert summary["missing_dates"] == ["2026-12-02"]
    assert summary["comparisons"] == summary["additional_items"] == 1
    assert summary["by_vendor"] == {"Juniper": 1}
    assert summary["already_flagged"] == 0
    assert summary["alert_dates"] == ["2026-12-03"]
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}
