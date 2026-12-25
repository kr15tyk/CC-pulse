"""Offline regressions for NSA role tables, PDF coverage, holds and migration."""
import copy
import importlib
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from test_page_protection import _load


@pytest.fixture
def app(monkeypatch):
    # The shared suite stubs third-party imports. Use the real parser with
    # local fixtures, and a fresh configuration independent of import order.
    if isinstance(sys.modules.get("bs4"), MagicMock):
        monkeypatch.delitem(sys.modules, "bs4")
    soup = importlib.import_module("bs4").BeautifulSoup
    monkeypatch.delenv("CC_APPROVED_SOURCES", raising=False)
    config = _load("config")
    monkeypatch.setitem(sys.modules, "config", config)
    guard = _load("source_health")
    monkeypatch.setitem(sys.modules, "source_health", guard)
    main = _load("main")
    main.DOMAIN_KEYS = ("csfc",)
    return SimpleNamespace(c=_load("collector"), cfg=config, guard=guard, main=main,
                           d=_load("differ"), html=lambda raw: soup(raw, "html.parser"))


def test_inline_selection_roles_do_not_overwrite_file_encryption(app):
    page = app.html("""
        <h3>File Encryption</h3><p><a href="/file.pdf">Click for Selections</a></p>
        <p>General Purpose Operating System<br><a href="/OS.pdf">Click for Selection</a></p>
        <p>General Purpose Compute Platform<br><a href="/compute.pdf">Click for Selections</a></p>
        <h3>Unrelated</h3><a href="https://example.org/x.pdf">Click for Selection</a>
    """)
    assert app.c._scrape_csfc_selection_links(page) == {
        "File Encryption": "https://www.nsa.gov/file.pdf",
        "General Purpose Operating System": "https://www.nsa.gov/OS.pdf",
        "General Purpose Compute Platform": "https://www.nsa.gov/compute.pdf",
    }


def test_hardware_note_empty_rows_and_different_vid(app):
    page = app.html("""
        <h3>Hardware Full Drive Encryption</h3>
        <h3>&#8203;Note: Products that only fulfill Authorization Acquisition...</h3>
        <table><tr><th>Vendor</th><th>Model</th><th>Version</th></tr>
        <tr><td>&nbsp;</td><td></td><td> </td></tr>
        <tr><td>Example</td><td>Model VID 456</td><td>v2</td>
        <td><a href="https://www.niap-ccevs.org/Products/457">Validated (at Lab A)</a></td>
        <td>2026.01.02</td><td>Firmware update</td></tr>
        <tr><td>Example</td><td>Other, VID 2026.456</td><td>v3</td>
        <td><a href="https://www.niap-ccevs.org/products/international-product/2026.456">
        Validated (at Lab B)</a></td><td>2026.01.03</td><td></td></tr></table>""")
    first, other = app.c._parse_csfc_apl_structured(page)
    assert first["type"] == "Hardware Full Drive Encryption"
    assert first["product_id"] == "457" and first["v_id"] == "456"
    assert (first["certification_date"], first["lab"], first["version"]) == ("2026-01-02", "Lab A", "v2")
    assert first["notes"] == "Firmware update"
    assert other["product_id"] == "2026.456" and other["href"].endswith("2026.456")
    assert other["v_id"] == "2026.456"
    assert app.guard.component_rows([{**other, "v_id": "2026"}])[0]["v_id"] == "2026.456"


def test_shared_pdf_fetched_once_and_assigned_to_both_roles(app):
    refs = {name: {"label": name, "url": "https://www.nsa.gov/disk.pdf"}
            for name in ("Hardware", "Software")}
    app.c._fetch_fixed_source = Mock(return_value={"sha256": "verified", "size": 128,
                                                  "etag": "file", "last_modified": ""})
    result = app.c._fingerprint_csfc_documents(refs)
    app.c._fetch_fixed_source.assert_called_once()
    assert [r["sha256"] for r in result.values()] == ["verified", "verified"]
    assert all("sha256" not in r for r in refs.values())


def test_extended_capabilities_skip_control_mappings_and_comments(app):
    page = app.html("""
       <a href="/mapping.pdf">DAR CP 5.1 800-53 Control Mappings</a>
       <a href="/dar.pdf">Approved DAR CP v5.1.0 - March 2026</a>
       <a href="/gray.pdf">Enterprise Gray Implementation Requirements Annex v1.2</a>
       <a href="/wids.pdf">Wireless Intrusion Detection System/Wireless Intrusion Protection System Annex</a>
       <a href="/monitoring.pdf">Continuous Monitoring Annex V2</a>
       <a href="/draft.pdf">EUD Composition Guidance Addendum 2.0 Draft 1</a>
       <a href="/comment.pdf">EUD Composition Guidance Addendum Draft Comment Matrix</a>
    """)
    docs = app.c._find_csfc_capability_documents(page)
    assert set(docs) == set(app.cfg.CSFC_EXTRA_DOCUMENT_LABELS)
    assert docs["data_at_rest"]["url"].endswith("/dar.pdf")
    assert docs["eud_composition_draft"]["url"].endswith("/draft.pdf")
    assert app.cfg.SANITY_MIN_CSFC_PQC_DOCUMENTS == 5


def test_schedule_preserves_projection_and_has_quiet_first_read(app):
    page = app.html("""
       <table><tr><th>Projected Final Release Date</th></tr>
       <tr><td>1</td><td>Campus WLAN</td><td>3.2</td><td>1</td><td>May 2026</td>
       <td>Expected changes</td></tr></table>""")
    rows = app.c._scrape_csfc_schedule(page, "https://www.nsa.gov/schedule")
    assert rows[0]["projected_release"] == "May 2026"
    data = {"pages": {"schedule": rows}}
    assert not app.d.diff_csfc({}, data)["pages"]
    later = copy.deepcopy(data)
    later["pages"]["schedule"][0]["projected_release"] = "TBD"
    changes = app.d.diff_csfc(data, later)["pages"]["schedule"]
    assert changes["updated"][0]["old_values"] == {"projected_release": "May 2026"}


def _snapshot(app):
    rows = [{"type": "IPS", "name": f"Device {n}", "text": f"Product {n}",
             "href": f"https://www.niap-ccevs.org/products/{n}"} for n in range(1, 11)]
    rows.append({"type": "Gateway", "name": "Gateway", "text": "Gateway",
                 "href": "https://www.niap-ccevs.org/products/11"})
    links = {k: f"https://www.nsa.gov/{k}.pdf" for k in ("IPS", "Gateway")}
    docs = {k: {"url": url, "sha256": k} for k, url in links.items()}
    return {"collected_at": "2026-12-01T06:00:00Z", "csfc": {
        "component_schema": 2, "selection_links": links, "selection_documents": docs,
        "pages": {"apl": rows, "announcements": [{"text": "Example"}]}, "apl_structured": rows,
        "documents": {k: {"sha256": k} for k in
                      (*app.cfg.CSFC_PQC_DOCUMENT_LABELS, *app.cfg.CSFC_EXTRA_DOCUMENT_LABELS)},
    }}


def test_disappearing_role_and_selection_held_independently(app, monkeypatch):
    old = app.main._apply_source_health(_snapshot(app))
    raw = _snapshot(app)
    raw["csfc"]["pages"]["apl"].pop()
    raw["csfc"]["selection_links"].pop("Gateway")
    raw["csfc"]["selection_documents"].pop("Gateway")
    raw["csfc"]["pages"]["apl"][1]["text"] = "Amended product"
    held = app.main._apply_source_health(copy.deepcopy(raw), old)
    pending = held["source_health"]["csfc"]["pending"]
    assert {r["key"] for r in pending} == {"component_role.Gateway", "selection_role.Gateway"}
    diff = app.d.diff_csfc(old["csfc"], held["csfc"])
    assert not diff["selection_links"] and not diff["pages"]["apl"]["removed"]
    assert len(diff["pages"]["apl"]["updated"]) == 1
    monkeypatch.setenv("CC_APPROVED_SOURCES", ",".join(r["token"] for r in pending))
    released = app.main._apply_source_health(raw, held)
    assert len(released["csfc"]["apl_structured"]) == 10
    assert "Gateway" not in released["csfc"]["selection_documents"]
    assert "Gateway" not in released["csfc"]["selection_links"]


def test_malformed_component_url_cannot_be_approved(app):
    old = app.main._apply_source_health(_snapshot(app))
    new = _snapshot(app)
    new["csfc"]["pages"]["apl"][-1]["href"] = ""
    app.main._apply_source_health(new, old)
    health = new["source_health"]["csfc"]
    assert health["pages"]["component_role.Gateway"]["status"] == "stale"
    assert not health.get("pending")
    assert not app.d.diff_csfc(old["csfc"], new["csfc"])["pages"]


def test_failed_optional_documents_keep_hash_and_allow_healthy_changes(app):
    old = app.main._apply_source_health(_snapshot(app))
    new = _snapshot(app)
    new["csfc"]["documents"].pop("data_at_rest")
    new["csfc"]["selection_documents"]["IPS"] = {"url": "https://www.nsa.gov/unreadable.pdf"}
    new["csfc"]["selection_links"]["IPS"] = "https://www.nsa.gov/unreadable.pdf"
    new["csfc"]["documents"]["mobile_access"]["sha256"] = "changed"
    app.main._apply_source_health(new, old)
    health = new["source_health"]["csfc"]
    assert health["partial"] and health["status"] == "stale"
    assert new["csfc"]["selection_links"] == old["csfc"]["selection_links"]
    diff = app.d.diff_csfc(old["csfc"], new["csfc"])
    assert list(r["key"] for r in diff["documents"]["updated"]) == ["mobile_access"]
    assert not diff["documents"]["removed"] and not diff["selection_links"]


@pytest.mark.parametrize("filename, changed", [
    ("IPS.pdf?ver=old", False),
    ("IPS.pdf?ver=new", False),
    ("IPS.pdf?doc=2&ver=new", True),
    ("IPS-2026-12-03.pdf?ver=new", True),
])
def test_first_verified_selection_preserves_existing_link_comparison(app, filename, changed):
    prior = _snapshot(app)
    prior["csfc"].pop("component_schema")
    prior["csfc"].pop("selection_documents")
    old_url = "https://www.nsa.gov/IPS.pdf?ver=old"
    prior["csfc"]["selection_links"]["IPS"] = old_url
    old = app.main._apply_source_health(prior)
    key = "selection_documents.IPS"
    url = "https://www.nsa.gov/" + filename
    raw = _snapshot(app)
    raw["csfc"]["selection_links"]["IPS"] = url
    raw["csfc"]["selection_documents"]["IPS"] = {"url": url}
    for day in (2, 3):
        raw["collected_at"] = f"2026-12-0{day}T06:00:00Z"
        failed = app.main._apply_source_health(copy.deepcopy(raw), old)
        check = failed["source_health"]["csfc"]["pages"][key]
        assert check["status"] == "failed" and not check["last_success_at"]
        assert check["consecutive_failures"] == day - 1
        assert failed["csfc"]["selection_links"]["IPS"] == old_url
        assert not app.d.diff_csfc(old["csfc"], failed["csfc"])["selection_links"]
        # A stored report from the old code may have a spurious date.
        check["last_success_at"] = prior["collected_at"]
        old = failed

    raw["collected_at"] = "2026-12-04T06:00:00Z"
    raw["csfc"]["selection_documents"]["IPS"]["sha256"] = "verified"
    recovered = app.main._apply_source_health(copy.deepcopy(raw), old)
    check = recovered["source_health"]["csfc"]["pages"][key]
    assert check["last_success_at"] == raw["collected_at"] and not check["consecutive_failures"]
    baseline = app.main._diff_baseline_with_recoveries(old, recovered)
    delta = app.d.diff_csfc(baseline["csfc"], recovered["csfc"])["selection_links"]
    expected = {"IPS": {"changed": True, "old_href": old_url, "new_href": url}}
    assert delta == (expected if changed else {})
    assert old["csfc"]["selection_links"]["IPS"] == old_url
    again = app.main._apply_source_health(raw, recovered)
    baseline = app.main._diff_baseline_with_recoveries(recovered, again)
    assert not app.d.diff_csfc(baseline["csfc"], again["csfc"])["selection_links"]


def test_first_recovery_without_links_or_hashes_is_quiet(app):
    old = _snapshot(app)
    old["csfc"]["selection_links"].pop("IPS")
    old["csfc"]["selection_documents"].pop("IPS")
    old["csfc"]["documents"].pop("data_at_rest")
    old["csfc"].pop("component_schema")
    old = app.main._apply_source_health(old)
    raw = _snapshot(app)
    raw["csfc"]["selection_documents"]["IPS"].pop("sha256")
    raw["csfc"]["documents"].pop("data_at_rest")
    raw["csfc"]["documents"].pop("mobile_access")
    failed = app.main._apply_source_health(raw, old)
    checks = failed["source_health"]["csfc"]["pages"]
    assert not checks["documents.data_at_rest"]["last_success_at"]
    assert checks["documents.mobile_access"]["last_success_at"] == old["collected_at"]
    recovered = app.main._apply_source_health(_snapshot(app), failed)
    baseline = app.main._diff_baseline_with_recoveries(failed, recovered)
    diff = app.d.diff_csfc(baseline["csfc"], recovered["csfc"])
    assert not diff["selection_links"] and not any(diff["documents"].values())


def test_selection_token_rotation_does_not_hold_verified_documents(app):
    def snapshot(token):
        raw = _snapshot(app)
        for i in range(16):
            role = f"Role {i}"
            url = f"https://www.nsa.gov/{i}.pdf?ver={token}"
            raw["csfc"]["selection_links"][role] = url
            raw["csfc"]["selection_documents"][role] = {"url": url, "sha256": str(i)}
        return raw

    old = app.main._apply_source_health(snapshot("old"))
    raw = snapshot("new")
    raw["csfc"]["selection_documents"]["Role 1"]["sha256"] = "revised"
    new = app.main._apply_source_health(raw, old)
    assert not new["source_health"]["csfc"].get("pending")
    delta = app.d.diff_csfc(old["csfc"], new["csfc"])["selection_links"]
    assert list(delta) == ["Role 1"] and delta["Role 1"]["hash_changed"]


def test_legacy_normalization_does_not_publish_repairs_as_changes(app):
    old = _snapshot(app)
    prior = old["csfc"]
    prior.pop("component_schema")
    prior.pop("selection_documents")
    prior["selection_links"]["File Encryption"] = "https://www.nsa.gov/General%20Purpose%20Compute%20Platform%20Selectors.pdf"
    note = "\u200bNote: Products that only fulfill Authorization Acquisition"
    prior["pages"]["apl"].extend([
        {"type": note, "text": note + " | Vendor | Model | v1", "vendor": "Vendor", "name": "Model"},
        {"type": "Empty role", "text": "Empty role |  |  | ", "name": "", "vendor": ""},
    ])
    saved = copy.deepcopy(old)
    new = _snapshot(app)
    new["csfc"]["pages"]["apl"].append({"type": "Hardware Full Drive Encryption",
        "text": "Hardware Full Drive Encryption | Vendor | Model | v1", "vendor": "Vendor", "name": "Model"})
    new["csfc"]["selection_links"].update({
        "General Purpose Compute Platform": prior["selection_links"]["File Encryption"],
        "General Purpose Operating System": "https://www.nsa.gov/os.pdf",
        "File Encryption": "https://www.nsa.gov/file.pdf",
    })
    baseline = app.main._diff_baseline_with_recoveries(old, new)
    diff = app.d.diff_csfc(baseline["csfc"], new["csfc"])
    assert old == saved
    assert not diff["pages"] and not diff["selection_links"]
