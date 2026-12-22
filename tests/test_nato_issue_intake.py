"""NATO manual-capture intake: parsing pasted NIAPCL text."""
import importlib.util
import json
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "nato_issue_intake",
    Path(__file__).resolve().parent.parent / "scripts" / "nato_issue_intake.py",
)
intake = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(intake)


def _product(name, categories="VPN (Virtual Private Network)", classification=True):
    lines = [
        name,
        "Manufacturer : \tCisco Systems",
        f"Categories: \t{categories}",
        "Security Mechanism Groups: \tCryptography",
    ]
    if classification:
        lines.append("Classification: \tNATO RESTRICTED")
    lines.append("Country: \tUnited States")
    return "\n".join(lines)


def test_parses_products_and_ignores_page_chrome():
    pasted = "\n".join([
        "NIAPC Search",
        "40 product(s) registered for this manufacturer",
        _product("Cisco ASR 1000 Series (IOS XE 17.15)"),
        _product("AnyConnect 5.1 for RHEL 8.2", classification=False),
        "Previous 1 2 Next",
        "Page 2",
        _product("Cisco Catalyst 8500 Series Edge Routers (IOS-XE 17.15)",
                 categories="Communications Encryption, Network Management"),
        "© NATO",
    ])

    products = intake._parse_product_text(pasted)

    assert [p["name"] for p in products] == [
        "Cisco ASR 1000 Series (IOS XE 17.15)",
        "AnyConnect 5.1 for RHEL 8.2",
        "Cisco Catalyst 8500 Series Edge Routers (IOS-XE 17.15)",
    ]
    assert products[0]["manufacturer"] == "Cisco Systems"
    assert products[2]["category"] == "Communications Encryption, Network Management"


def test_overlapping_pages_do_not_duplicate_products():
    pasted = _product("Cisco ASR 1000") + "\n" + _product("Cisco  ASR 1000")
    assert len(intake._parse_product_text(pasted)) == 1


def test_capture_date_validation():
    assert intake._capture_date("2026-12-04") == "2026-12-04"
    for bad in ("next friday", "", "12/04/2026", "2099-01-01"):
        assert intake._capture_date(bad) is None


def test_issue_form_fields_old_and_new_layouts():
    body = (
        "### Capture date\n\n2026-12-04\n\n"
        "### Product text (all pages)\n\n```text\n" + _product("Cisco ASR 1000") + "\n```\n"
    )
    fields = intake._parse_issue_body(body)
    assert intake._clean(fields["Capture date"]) == "2026-12-04"
    assert len(intake._parse_product_text(intake._clean(fields["Product text (all pages)"]))) == 1


def test_capture_updates_latest_snapshot_without_creating_todays(tmp_path, monkeypatch):
    """A new file dated today would make that day's scheduled run skip itself."""
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    latest = snapshots / "2026-01-02.json"
    stored = intake._parse_product_text(_product("Cisco ASR 1000"))
    latest.write_text(json.dumps({
        "niap": {"kept": True},
        "nato": {"pages": {"cisco_products": stored}, "cisco_products": stored},
    }))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(intake.config, "SNAPSHOT_DIR", str(snapshots))
    monkeypatch.setattr(intake.config, "DRY_RUN", True)
    monkeypatch.setenv("ISSUE_BODY", (
        "### Capture date\n\n2026-01-03\n\n"
        "### Product text (all pages)\n\n```text\n" + _product("Cisco ASR 1000") + "\n```\n"
    ))

    intake.main()

    assert [p.name for p in snapshots.iterdir()] == ["2026-01-02.json"]
    saved = json.loads(latest.read_text())
    assert saved["nato"]["captured_at"] == "2026-01-03"
    assert saved["niap"] == {"kept": True}


_URL = "https://www.ia.nato.int/niapc/Product/Cisco-ASR-1000_722"


def _nato(name, link=None):
    return {"name": name, "manufacturer": "Cisco Systems", "category": "",
            "link": link, "raw_text": name}


def _run(tmp_path, monkeypatch, snapshots, pasted, date="2026-01-03"):
    store = tmp_path / "snapshots"
    store.mkdir()
    for name, products in snapshots.items():
        (store / name).write_text(json.dumps(
            {"nato": {"pages": {"cisco_products": products}, "cisco_products": products}}))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(intake.config, "SNAPSHOT_DIR", str(store))
    monkeypatch.setattr(intake.config, "DRY_RUN", False)
    sent = []
    for sender in ("send_cisco_cert_celebration", "send_cisco_cert_email"):
        monkeypatch.setattr(intake.emailer, sender,
                            lambda items, source: sent.append([p["name"] for p in items]))
    monkeypatch.setenv("ISSUE_BODY", f"### Capture date\n\n{date}\n\n"
                       "### Product text (all pages)\n\n" + pasted)
    intake.main()
    saved = json.loads((store / max(snapshots)).read_text())["nato"]["cisco_products"]
    return saved, sent, (tmp_path / "nato_issue_summary.txt").read_text()


def test_product_urls_are_kept_in_either_form():
    pasted = "\n".join([
        _product(f"[Cisco ASR 1000 (IOS XE 17.15)]({_URL})"),
        _product(f"Cisco APIC\n{_URL}7"),
    ])
    assert [(p["name"], p["link"]) for p in intake._parse_product_text(pasted)] == [
        ("Cisco ASR 1000 (IOS XE 17.15)", _URL), ("Cisco APIC", _URL + "7")]


def test_urls_outside_the_catalogue_are_not_used():
    pasted = _product("[Cisco APIC](https://evil.example/niapc/Product/x)")
    assert intake._parse_product_text(pasted)[0]["link"] is None


def test_capture_without_urls_restores_links_and_warns(tmp_path, monkeypatch):
    saved, sent, summary = _run(tmp_path, monkeypatch, {
        "2026-01-01.json": [_nato("Cisco ASR 1000", _URL)],
        "2026-01-02.json": [_nato("Cisco ASR 1000")],  # an earlier capture lost it
    }, _product("Cisco ASR 1000"))
    assert saved[0]["link"] == _URL
    assert sent == []
    assert "no product URLs. 1 of 1" in summary


def test_rename_is_reported_but_not_announced(tmp_path, monkeypatch):
    old = "The Cisco Catalyst C8000 Series Edge Routers (IOS-XE 17.18)"
    new = "Cisco Catalyst 8000 Series Secure Routers (C8000) running IOS-XE 17.18"
    saved, sent, summary = _run(
        tmp_path, monkeypatch, {"2026-01-02.json": [_nato(old, _URL)]}, _product(new))
    assert sent == []
    assert f"{old} → {new}" in summary
    assert saved[0]["link"] == _URL


def test_bad_capture_date_changes_and_announces_nothing(tmp_path, monkeypatch):
    before = [_nato("Cisco ASR 1000")]
    saved, sent, summary = _run(
        tmp_path, monkeypatch, {"2026-01-02.json": before},
        _product("Cisco ASR 1000") + "\n" + _product("Cisco APIC"), date="Dec 4")
    assert saved == before
    assert sent == []
    assert "baseline was not updated" in summary
