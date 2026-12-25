"""Offline checks for the optional public vendor comparison catalog."""
import copy
import importlib
import json
import re
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def app(monkeypatch, tmp_path):
    # Other test suites replace config with a mock during discovery.
    for name in ("config", "source_health", "competitor_data", "pulse_events", "dashboard"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setenv("CC_SNAPSHOT_DIR", str(tmp_path))
    monkeypatch.setenv("CC_DIFF_DIR", str(tmp_path / "diffs"))
    monkeypatch.setenv("CC_DRY_RUN", "true")
    return SimpleNamespace(cd=importlib.import_module("competitor_data"),
                           pe=importlib.import_module("pulse_events"),
                           dashboard=importlib.import_module("dashboard"))


DAY = "2026-12-24"
PDF = "https://www.commoncriteriaportal.org/nfs/ccpfiles/report%20v2.pdf"


def pcl(pid, status):
    return dict(product_id=pid, status_sort=status, vendor_id_name="Example", product_name="Router",
                protection_profiles=[{"pp_id": 482}, {"pp_id": "482"}], assigned_lab_name="Lab",
                sunset_date="2027-03-10T00:00:00Z", certification_date="2026-03-10T00:00:00Z")


def component(role):
    return dict(href="https://www.niap-ccevs.org/Products/12345",
                text=f"{role} | Example | Router VID 998 | v2.1 | Evaluated (at Lab X) | 2026.03.10 | private-note")


def test_compare_only_active_registry_records_and_keep_separate_profile_ids(app):
    snapshot = {
        "niap": {
            "pcl": [pcl(20, "Archived"), pcl(21, "In Progress"), pcl(22, "In Review"),
                    dict(pcl("2026.0020", "Certified"), from_cc_portal=True)],
            "pps": [{"pp_id": 482, "pp_short_name": "CPP_ND_V3.0E", "pp_name": "Network Devices"},
                    {"pp_id": 999, "pp_name": "Unused"}],
        },
        "cc_portal": {"products": [dict(id="2026.0020", vendor="Example", name="Router",
                                        pps=["2020.0021", "2021.0002"], scheme="CA", link=PDF,
                                        archive_date="2027-03-10", certified="2026-03-10")]},
    }
    original = copy.deepcopy(snapshot)
    view = app.pe.view(snapshot, DAY, archive=({}, []), include_catalog=True)
    assert snapshot == original
    catalog = app.dashboard._explorer_data(view, str)["catalog"]
    assert catalog == view["catalog"]
    assert catalog["pp"] == {"482": ["CPP_ND_V3.0E", "Network Devices"]}
    niap = [r for r in catalog["products"] if r["source"] == "NIAP PCL"]
    assert {r["product_id"] for r in niap} == {"21", "22", "2026.0020"}
    assert all(r["pps"] == ["482"] and r["profile"] == "CPP_ND_V3.0E" for r in niap)
    imported, = [r for r in niap if r.get("from_cc_portal")]
    assert imported["url"] == "https://www.niap-ccevs.org/products/international-product/2026.0020"
    assert imported["certified"] == "2026-03-10" and imported["deadline_type"] == "Sunset"
    portal, = [r for r in catalog["products"] if r["source"] == "CC Portal Products"]
    assert portal["status"] == "Listed" and portal["url"] == PDF
    assert portal["deadline_type"] == "Archive" and portal["deadline"] == imported["deadline"] == "2027-03-10"
    assert portal["profile"] == "2020.0021, 2021.0002" and "pps" not in portal


def test_apl_status_and_roles_survive_niap_archival_and_use_url_id(app):
    snapshot = {
        "niap": {"pcl": [dict(pcl(12345, "Archived"), certification_date="2026-03-11", protection_profiles=[
            {"pp_id": 447, "pp_short_name": "CPP_ND_V2.2E", "pp_name": "Network Devices"}]),
            pcl(998, "Certified")]},
        "csfc": {"pages": {"apl": [component("IPsec VPN Gateway"), component("Firewall"),
                                   dict(component("Firewall"), version="v2.2")]}},
    }
    catalog = app.cd.build_catalog(snapshot)
    roles = [r for r in catalog["products"] if r["source"] == "CSfC APL"]
    assert len(roles) == 3
    assert {(r["role"], r["version"]) for r in roles} == {
        ("IPsec VPN Gateway", "v2.1"), ("Firewall", "v2.1"), ("Firewall", "v2.2")}
    assert catalog["pp"]["447"] == ["CPP_ND_V2.2E", "Network Devices"]
    for row in roles:
        assert row["status"] == "Listed" and row["niap_status"] == "Archived"
        assert row["product_id"] == "12345" and row["vid"] == "998"
        assert row["lab"] == "Lab X" and row["pps"] == ["447"]
        assert row["certified"] == "2026-03-11"
        assert row["url"] == app.pe.config.CSFC_PRODUCT_LIST_URL
        assert "deadline" not in row
    assert "private-note" not in json.dumps(catalog)


def test_existing_apl_ids_are_only_used_in_the_absence_of_a_link(app):
    row = dict(vendor="Example", name="Router", type="VPN", product_id="124")
    rows = [row, dict(row, type="Firewall",
                      href="https://www.niap-ccevs.org/products/international-product/2025.0014")]
    catalog = app.cd.build_catalog({"csfc": {"apl_structured": rows}})
    assert [(r["role"], r["product_id"]) for r in catalog["products"]] == [
        ("VPN", "124"), ("Firewall", "2025.0014")]


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "https://www.commoncriteriaportal.org@evil.example/report.pdf",
    "//evil.example", "https://www.commoncriteriaportal.org/report.pdf?token=private-note",
    "https://www.commoncriteriaportal.org.evil.example/report.pdf", {"key": "private-note"},
])
def test_invalid_portal_urls_and_malformed_rows_are_isolated(app, url):
    snapshot = {"cc_portal": {"products": [None, "bad", {
        "id": "2026.0001", "vendor": "Example", "name": "Router", "link": url,
        "archive_date": "2027-02-31", "pps": {"key": "private-note"}}]},
        "niap": {"pcl": [None, {}, pcl(True, "Certified"), pcl("123?token=private-note", "Certified")]},
        "csfc": {"apl_structured": [{"text": 1, "href": {}, "name": []}, component("VPN")]}}
    catalog = app.cd.build_catalog(snapshot)
    portal, apl = catalog["products"]
    assert not {"url", "deadline", "deadline_type", "profile"}.intersection(portal)
    assert apl["role"] == "VPN" and "niap_status" not in apl
    assert "private-note" not in json.dumps(catalog)
    assert app.cd.build_catalog({"niap": None, "cc_portal": 1, "csfc": "bad"}) == {
        "products": [], "pp": {}}


def test_dashboard_rechecks_fields_links_and_profile_names(app, tmp_path):
    snapshot = {"niap": {"pcl": [dict(pcl(1, "Certified"), internal="private-note",
                                         product_name='Router </script><script>attack()</script>')]}}
    view = app.pe.view(snapshot, DAY, archive=({}, []), include_catalog=True)
    view["catalog"]["products"][0].update(raw_text="private-note", url="javascript:attack()",
                                           detail={"token": "private-note"})
    view["catalog"]["pp"].update({"482": ["Example", {"token": "private-note"}],
                                  "unused": ["private-note", "unused"]})
    view["catalog"]["source_health"] = {"token": "private-note"}
    # Only NIAP is represented. The rest of the catalog remains usable.
    assert app.dashboard.render_dashboard({"_view": view}, str(tmp_path)) == ()
    html = (tmp_path / "cc_dashboard.html").read_text(encoding="utf-8")
    assert "private-note" not in html and "<script>attack()" not in html
    data = json.loads(re.search(r'id="pulse-data">(.*?)</script>', html, re.S)[1])
    assert not data["catalog_unavailable"] and 'id="catalog-warning"' not in html
    assert data["catalog"]["pp"] == {"482": ["Example", ""]}
    assert data["catalog"]["products"][0]["url"] == "https://www.niap-ccevs.org/products/1"


def test_optional_catalog_failure_does_not_interrupt_changes(app, monkeypatch, caplog):
    def fail(snapshot):
        raise ValueError("private-diagnostic")

    monkeypatch.setattr(app.cd, "build_catalog", fail)
    diff = {"niap": {"pcl_all": {"added": [pcl(17, "Certified")]}}}
    regular = app.pe.view({}, DAY, diff, archive=({}, []))
    assert "catalog" not in regular and not caplog.records
    dashboard = app.pe.view({}, DAY, diff, archive=({}, []), include_catalog=True)
    assert dashboard.pop("catalog") == {"products": [], "pp": {}}
    assert dashboard.pop("catalog_unavailable") is True
    assert dashboard == regular and dashboard["today"][0]["product_id"] == "17"
    assert "Unable to build" in caplog.text and "private-diagnostic" not in caplog.text


@pytest.mark.parametrize("failure", ["missing_import", "projection", "empty"])
def test_optional_public_projection_fails_closed(app, failure, monkeypatch, caplog, tmp_path):
    snapshot = {"niap": {"pcl": [pcl(17, "Certified")]}}
    view = app.pe.view(snapshot, DAY, archive=({}, []), include_catalog=True)
    view["catalog"]["products"][0]["internal"] = "private-diagnostic"
    if failure == "missing_import":
        monkeypatch.setitem(sys.modules, "competitor_data", None)
    elif failure == "projection":
        def fail(*args):
            raise ValueError("private-diagnostic")
        monkeypatch.setattr(app.cd, "public_catalog", fail)
    else:
        view["catalog"]["products"][0]["vendor"] = ""
    warnings = app.dashboard.render_dashboard({"_view": view}, str(tmp_path))
    html = (tmp_path / "cc_dashboard.html").read_text(encoding="utf-8")
    data = json.loads(re.search(r'id="pulse-data">(.*?)</script>', html, re.S)[1])
    assert warnings == ("competitor_catalog_unavailable",)
    assert data["catalog_unavailable"] is True and data["catalog"] == {"products": [], "pp": {}}
    assert 'id="catalog-warning"' in html
    assert "private-diagnostic" not in html + caplog.text
