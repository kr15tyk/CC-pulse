"""NATO capture recovery using disposable snapshots and fake delivery providers."""
import importlib
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import nato_links

URL = "https://www.ia.nato.int/niapc/Product/Cisco-Router_42"
DATE = "2026-01-02"
NAMES = [f"Cisco Router {1001 + i}" for i in range(10)]


def _body(names, day=DATE, count=None):
    text = "\n".join(f"{name}\nManufacturer: Cisco Systems\nCategories: VPN" for name in names)
    return (f"### Capture date\n{day}\n### Product text (all pages)\n{text}\n"
            f"### Total product count shown on site\n{len(names) if count is None else count}")


@pytest.fixture
def capture(tmp_path, monkeypatch):
    # Isolate the real configuration from the shared legacy test-suite stubs.
    for key in ("config", "differ", "emailer", "pulse_events", "scripts.nato_issue_intake",
                "scripts.nato_delivery"):
        monkeypatch.delitem(sys.modules, key, raising=False)
    store = tmp_path / "store"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CC_SNAPSHOT_DIR", str(store))
    monkeypatch.setenv("CC_DRY_RUN", "true")
    monkeypatch.setenv("ISSUE_NUMBER", "123")
    monkeypatch.setenv("ISSUE_BODY", _body(NAMES + ["Cisco New Router"]))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issues")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "result"))
    monkeypatch.delenv("NATO_APPROVAL_TOKEN", raising=False)
    intake = importlib.import_module("scripts.nato_issue_intake")
    delivery = importlib.import_module("scripts.nato_delivery")
    monkeypatch.setattr(intake.emailer.smtplib, "SMTP", Mock(side_effect=AssertionError("SMTP called")))
    monkeypatch.setattr(intake.emailer.urllib.request, "urlopen", Mock(side_effect=AssertionError("POST called")))
    products = [{"name": name, "manufacturer": "Cisco Systems", "category": "VPN"} for name in NAMES]
    products[0]["link"] = URL
    latest = store / "2026-01-01.json"
    intake.pe.save(latest, {"nato": {"cisco_products": products, "captured_at": "2026-01-01"}})
    return SimpleNamespace(store=store, latest=latest, file=store / "manual" / f"{DATE}-123.json",
                           prepare=intake.main, deliver=delivery.deliver, save=intake.pe.save,
                           summary=tmp_path / "nato_issue_summary.txt", read=intake.pe.read)


def test_prepare_preserves_outbox_on_retry_and_rejects_edited_capture(capture, monkeypatch):
    c = capture
    c.prepare()
    record = c.read(c.file)
    assert record["delivery"] == {"webex": "pending", "email": "pending"}
    assert [row["name"] for row in record["additions"]] == ["Cisco New Router"]
    assert [row["kind"] for row in record["events"]] == ["new"]
    assert c.read(c.latest)["nato"]["cisco_products"][0]["link"] == URL
    record["delivery"]["email"] = "accepted"
    c.save(c.file, record)
    c.latest.unlink()  # An old delivery may outlive its snapshot.
    c.prepare()
    assert c.read(c.file) == record
    monkeypatch.setenv("ISSUE_BODY", _body(NAMES))
    c.prepare()
    assert "already has a saved capture" in c.summary.read_text()
    assert c.read(c.file) == record
    rows = [{"name": NAMES[0]}, {"name": "Other"}]
    assert nato_links.with_product_links(rows, c.store)[0]["link"] == URL
    assert rows == [{"name": NAMES[0]}, {"name": "Other"}]


@pytest.mark.parametrize("body", [
    _body(NAMES, day="not a date"), _body(NAMES, day="2099-12-31"),
    _body(NAMES, day="2025-12-31"), _body(NAMES, count=11), _body([]),
])
def test_invalid_capture_never_advances(capture, monkeypatch, body):
    original = capture.latest.read_bytes()
    monkeypatch.setenv("ISSUE_BODY", body)
    capture.prepare()
    assert capture.latest.read_bytes() == original
    assert not capture.file.exists()


@pytest.mark.parametrize("names", [NAMES[:8], [f"Replacement {i}" for i in range(10)]])
def test_large_drop_and_reset_require_matching_manual_approval(capture, monkeypatch, names):
    c = capture
    original = c.latest.read_bytes()
    monkeypatch.setenv("ISSUE_BODY", _body(names))
    c.prepare()
    token = re.search(r"approval_token .([a-f0-9]{24})", c.summary.read_text())[1]
    monkeypatch.setenv("NATO_APPROVAL_TOKEN", token)
    c.prepare()
    assert c.latest.read_bytes() == original and not c.file.exists()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("ISSUE_BODY", _body(names[:-1]))
    c.prepare()
    assert c.latest.read_bytes() == original and not c.file.exists()
    monkeypatch.setenv("ISSUE_BODY", _body(names))
    c.prepare()
    assert c.read(c.file)["delivery"] == {}
    assert c.read(c.latest)["nato"]["reported_total"] == len(names)


def test_partial_failure_retries_only_rejected_channel(capture):
    c = capture
    c.prepare()
    calls = []

    def sender(channel, record):
        assert c.read(c.file)["delivery"][channel] == "started"
        calls.append(channel)
        return channel == "webex" or len(calls) > 2

    assert c.deliver(c.file, checkpoint=c.save, send=sender) == {"webex": "accepted", "email": "failed"}
    for _ in range(2):
        assert set(c.deliver(c.file, checkpoint=c.save, send=sender).values()) == {"accepted"}
    assert calls == ["webex", "email", "email"]


def test_version_expansion_keeps_the_product_link_without_a_new_listing(capture, monkeypatch):
    c = capture
    prior = "Cisco Catalyst 9200/9200L Series Switches (IOS-XE17.15)"
    current = "Cisco Catalyst 9200/9200L Series Switches (IOS-XE17.15/ 17.18)"
    saved = c.read(c.latest)
    saved["nato"]["cisco_products"][0]["name"] = prior
    c.save(c.latest, saved)
    monkeypatch.setenv("ISSUE_BODY", _body([current, *NAMES[1:]]))
    c.prepare()
    record = c.read(c.file)
    assert record["delivery"] == {}
    assert record["events"][0]["kind"] == "updated"
    assert record["events"][0]["url"] == URL
    assert c.read(c.latest)["nato"]["cisco_products"][0]["link"] == URL
    assert prior + " → " + current in c.summary.read_text()


@pytest.mark.parametrize("decision", ["confirmed", "missing"])
def test_ambiguous_send_needs_explicit_review(capture, decision):
    c = capture
    c.prepare()
    calls = []

    def sender(channel, record):
        calls.append(channel)
        if len(calls) == 1:
            raise TimeoutError()
        return True

    for _ in range(2):
        assert c.deliver(c.file, checkpoint=c.save, send=sender) == {"webex": "unconfirmed", "email": "accepted"}
    assert calls == ["webex", "email"]
    states = c.deliver(c.file, checkpoint=c.save, send=sender, review="webex-" + decision)
    assert set(states.values()) == {"accepted"}
    assert calls.count("webex") == (2 if decision == "missing" else 1)


def test_checkpoint_failure_blocks_send_and_interrupted_delivery_does_not_duplicate(capture):
    c = capture
    c.prepare()
    send = Mock(return_value=True)
    with pytest.raises(OSError):
        c.deliver(c.file, checkpoint=Mock(side_effect=OSError()), send=send)
    send.assert_not_called()

    def interrupt(path, record):
        if record["delivery"]["webex"] == "accepted":
            raise OSError()
        c.save(path, record)

    with pytest.raises(OSError):
        c.deliver(c.file, checkpoint=interrupt, send=send)
    assert c.deliver(c.file, checkpoint=c.save, send=send) == {"webex": "started", "email": "accepted"}
    assert [call.args[0] for call in send.call_args_list] == ["webex", "email"]


def test_workflow_requires_baseline_commit_before_sending_and_publication_before_close():
    yaml = pytest.importorskip("yaml")
    path = Path(__file__).resolve().parents[1] / ".github/workflows/nato_issue_intake.yml"
    steps = yaml.safe_load(path.read_text())["jobs"]["process"]["steps"]
    ids = [step.get("id") for step in steps]
    assert ids.index("run") < ids.index("baseline") < ids.index("delivery") < ids.index("dashboard")
    assert "secrets." not in str(steps[ids.index("run")])
    assert steps[ids.index("delivery")]["if"] == "steps.baseline.outcome == 'success'"
    assert "github.run_attempt == 1" in steps[ids.index("delivery")]["env"]["NATO_DELIVERY_REVIEW"]
    close = next(step for step in steps if "gh issue close" in step.get("run", ""))
    assert "steps.dashboard.outcome == 'success'" in close["if"]
    assert "steps.delivery.outputs.delivered == 'true'" in close["if"]
