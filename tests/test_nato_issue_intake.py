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
    assert len(intake._capture_date("next friday")) == 10  # falls back to today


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
