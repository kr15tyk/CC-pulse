"""Offline regressions for collector retries, scoped page holds and lifecycle diffs."""
import copy
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest


def _load(name):
    """Bind real modules locally even when another suite has installed import stubs."""
    file = Path(__file__).resolve().parents[1] / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_page_test_{name}", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pulse(monkeypatch):
    monkeypatch.delenv("CC_APPROVED_SOURCES", raising=False)
    monkeypatch.setitem(sys.modules, "config", _load("config"))
    monkeypatch.setitem(sys.modules, "source_health", _load("source_health"))
    collector = _load("collector")
    collector.time = SimpleNamespace(sleep=Mock())
    return SimpleNamespace(main=_load("main"), differ=_load("differ"), collector=collector)


def _read(pulse, domain, raw, prior=None, day=1):
    pulse.main.DOMAIN_KEYS = (domain,)
    snapshot = {"collected_at": f"2026-12-{day:02d}T06:00:00Z", domain: copy.deepcopy(raw)}
    return pulse.main._apply_source_health(snapshot, prior)


def _components(n):
    rows = [{"href": f"https://example.org/{i}", "type": "FW", "text": f"App {i}"} for i in range(n)]
    return {
        "pages": {"apl": rows, "announcements": [{"text": "Bulletin"}]},
        "apl_structured": rows,
        "documents": {f"doc-{i}": {"sha256": f"hash-{i}"} for i in range(5)},
    }


def test_failed_components_preserve_baseline_and_fresh_bulletin(pulse):
    old = _read(pulse, "csfc", _components(20))
    raw = _components(0)
    raw["pages"]["announcements"].append({"text": "New bulletin"})
    new = _read(pulse, "csfc", raw, old, 2)
    health = new["source_health"]["csfc"]
    assert health["status"] == "stale"
    assert health["pages"]["pages.apl"]["last_success_at"] == old["collected_at"]
    assert new["csfc"]["apl_structured"] == old["csfc"]["apl_structured"]
    diff = pulse.differ.diff_csfc(old["csfc"], new["csfc"])
    assert "apl" not in diff["pages"]
    assert diff["pages"]["announcements"]["added"] == [{"text": "New bulletin"}]


def test_drop_needs_previous_token_and_matching_fresh_rows(pulse, monkeypatch):
    old = _read(pulse, "csfc", _components(20))
    held = _read(pulse, "csfc", _components(15), old, 2)
    pending = held["source_health"]["csfc"]["pending"][0]
    assert (pending["key"], pending["previous"], pending["observed"]) == ("pages.apl", 20, 15)
    assert held["csfc"] == old["csfc"]
    again = _read(pulse, "csfc", _components(15), held, 3)
    assert again["source_health"]["csfc"]["pending"][0]["runs"] == 2
    monkeypatch.setenv("CC_APPROVED_SOURCES", pending["token"])
    assert _read(pulse, "csfc", _components(15), old, 2)["csfc"] == old["csfc"]
    changed = _components(15)
    changed["pages"]["apl"][1]["text"] = "Different proposal"
    other = _read(pulse, "csfc", changed, again, 4)
    assert other["csfc"] == old["csfc"]
    assert other["source_health"]["csfc"]["pending"][0]["token"] != pending["token"]
    assert _read(pulse, "csfc", _components(0), again, 4)["csfc"] == old["csfc"]
    raw = _components(15)
    raw["pages"]["apl"].reverse()
    accepted = _read(pulse, "csfc", raw, again, 4)
    assert accepted["source_health"]["csfc"]["released"] == ["pages.apl"]
    assert accepted["csfc"] == raw
    assert len(pulse.differ.diff_csfc(old["csfc"], accepted["csfc"])["pages"]["apl"]["removed"]) == 5


def test_multiple_page_holds_can_be_approved_individually(pulse, monkeypatch):
    rows = [{"text": f"Doc {i}", "href": f"https://example.org/{i}"} for i in range(20)]
    old = _read(pulse, "cc_crypto", {"pages": {"news": rows[:10], "publications": rows}})
    raw = {"pages": {"news": rows, "publications": [{**r, "text": "Changed"} for r in rows]}}
    held = _read(pulse, "cc_crypto", raw, old, 2)
    holds = {r["key"]: r for r in held["source_health"]["cc_crypto"]["pending"]}
    assert holds["pages.news"]["reason"] == "large increase"
    assert holds["pages.publications"]["reason"] == "large change in record content"
    monkeypatch.setenv("CC_APPROVED_SOURCES", holds["pages.publications"]["token"])
    accepted = _read(pulse, "cc_crypto", raw, held, 3)
    assert accepted["cc_crypto"]["pages"]["news"] == rows[:10]
    assert accepted["cc_crypto"]["pages"]["publications"] == raw["pages"]["publications"]


def _nd(firewall=True, version="1"):
    names = ["awl_ndcpp", "awl_fw"] if firewall else ["awl_ndcpp"]
    return {
        "nit_rfis": [{"rfi_id": str(n)} for n in range(6)],
        "nit_rfis_archived": [],
        "awl_entries": [{"list": name, "object_id": name, "object_version": version} for name in names],
        "awl_meta": [{"list": name, "awl_version": version} for name in names],
        "_page_health": {"awl_ndcpp": True, "awl_fw": firewall, "nit_rfis_archived": True},
    }


def test_failed_firewall_list_retains_only_its_entries_and_metadata(pulse):
    old = _read(pulse, "nd_itc", _nd())
    new = _read(pulse, "nd_itc", _nd(False, "2"), old, 2)
    health = new["source_health"]["nd_itc"]["pages"]
    assert health["awl_fw"]["status"] == "stale"
    assert health["nit_rfis_archived"]["status"] == "healthy"
    diff = pulse.differ.diff_nd_itc(old["nd_itc"], new["nd_itc"])["awl"]
    assert not diff["removed"]
    assert [item["list"] for item in diff["list_updates"]] == ["awl_ndcpp"]
    assert diff["version_changes"][0]["old_values"] == {"object_version": "1"}


def test_first_good_firewall_read_suppresses_only_that_backlog(pulse):
    old = _read(pulse, "nd_itc", _nd(False))
    assert old["source_health"]["nd_itc"]["pages"]["awl_fw"]["status"] == "failed"
    new = _read(pulse, "nd_itc", _nd(True, "2"), old, 2)
    assert "awl_fw" in new["source_health"]["nd_itc"]["recovered"]
    baseline = pulse.main._diff_baseline_with_recoveries(old, new)
    diff = pulse.differ.diff_nd_itc(baseline["nd_itc"], new["nd_itc"])["awl"]
    assert not diff["added"]
    assert [item["list"] for item in diff["version_changes"]] == ["awl_ndcpp"]


def test_empty_pages_retry_then_report_recovery(pulse):
    c = pulse.collector
    read = Mock(side_effect=[[], [], [{"title": "Recovered article"}]])
    result = c._collect_with_report(lambda: {"Lab": c._read_page("Lab", read)})
    assert c.time.sleep.call_args_list == [call(15), call(30)]
    new = _read(pulse, "cctl_labs", result)
    assert new["cctl_labs"] == {"Lab": [{"title": "Recovered article"}]}
    assert new["source_health"]["cctl_labs"]["recovered"] == ["Lab on attempt 3"]


def test_request_failure_does_not_multiply_retry_budget(pulse):
    c = pulse.collector
    fetch = Mock(side_effect=TimeoutError)
    read = lambda: c._fetch_with_retry(fetch, "https://example.org", source_label="Lab")
    result = c._collect_with_report(lambda: {"Lab": c._read_page("Lab", read) or []})
    assert fetch.call_count == 4
    assert c.time.sleep.call_args_list == [call(1), call(2), call(4)]
    assert result["_retry_report"]["requests"] == [{"source": "Lab", "attempts": 4, "recovered": False}]


def test_empty_required_rss_retries_with_feed_reader_user_agent(pulse):
    c = pulse.collector
    c.requests = SimpleNamespace(get=Mock(return_value=Mock(content=b"<rss/>", headers={})))
    empty = SimpleNamespace(entries=[])
    full = SimpleNamespace(entries=[{"title": "Item", "id": "123"}])
    c.feedparser = SimpleNamespace(USER_AGENT="reader", parse=Mock(side_effect=[empty, full]))
    result = c._collect_with_report(lambda: {"Lab": c.get_rss("https://example.org", True, "Lab")})
    assert result["Lab"][0]["id"] == "123"
    assert c.requests.get.call_args.kwargs == {"timeout": 30, "headers": {"User-Agent": "reader"}}
    assert result["_retry_report"]["requests"] == [{"source": "Lab", "attempts": 2, "recovered": True}]


def test_td_archive_without_removal_date_and_same_id_revision(pulse):
    old = [{"td_id": i, "title": "Decision", "status": "Published"} for i in (1059, 1060)]
    new = [{**old[0], "status": "Archived"}, {**old[1], "title": "Amended"}]
    diff = pulse.differ.diff_niap_tds(old, new)
    assert not diff["added"] and not diff["removed"]
    assert diff["newly_archived"][0]["old_values"] == {"status": "Published"}
    assert diff["revised"][0]["old_values"] == {"title": "Decision"}


def test_review_to_certification_preserves_both_statuses(pulse):
    old = [{"product_id": "123", "status_sort": "In Review"}]
    new = [{"product_id": "123", "status_sort": "Certified"}]
    cert = pulse.differ.diff_niap_pcl_all(old, new)
    exit_row = pulse.differ.diff_niap_in_evaluation(old, new)["removed"][0]
    assert cert["added"] == [exit_row]
    assert (exit_row["old_status"], exit_row["new_status"]) == ("In Review", "Certified")
    assert cert["updated"] == []


def test_portal_and_eucc_updates_survive_mixed_version_week(pulse):
    d = pulse.differ
    products = d.diff_cc_products([{"id": "A", "name": "Old"}, {"id": "B"}],
                                  [{"id": "A", "name": "New"}])
    old = {"name": "Product", "cert_date": "2026-11-01", "href": "https://example.org/1"}
    new = {**old, "cert_date": "2026-12-01"}
    eucc = d.diff_eucc({"pages": {"certificates": [old]}}, {"pages": {"certificates": [new]}})
    latest = {"period_end": "last", "eucc": eucc, "cc_portal": {"products": products}}
    weekly = d.merge_weekly_diffs([{"period_start": "first"}, latest, latest])
    assert weekly["period_start"] == "first" and weekly["period_end"] == "last"
    assert weekly["cc_portal"]["products"]["removed"] == [{"id": "B"}]
    assert weekly["cc_portal"]["products"]["updated"][0]["old_values"] == {"name": "Old"}
    updates = weekly["eucc"]["pages"]["certificates"]["updated"]
    assert [u["old_values"] for u in updates] == [{"cert_date": "2026-11-01"}]


def test_policy_workbook_uses_workbook_validation_without_extracting(pulse, monkeypatch):
    """NIAP Policy 32 Addendum 1 is an XLSX, while the other letters are PDFs."""
    import hashlib
    from io import BytesIO
    from zipfile import ZipFile

    buffer = BytesIO()
    with ZipFile(buffer, "w") as book:
        book.writestr("[Content_Types].xml", "<Types/>")
        book.writestr("xl/workbook.xml", "<workbook/>")
    res = Mock(status_code=200, content=buffer.getvalue())
    monkeypatch.setattr(pulse.collector.curl_requests, "get", Mock(return_value=res))
    url = "https://example.org/Policy/Policy%2032%20Addendum%201.xlsx"
    assert pulse.collector._hash_policy_document(url) == hashlib.sha256(res.content).hexdigest()
    res.content = b"<html>Access denied</html>"
    assert not pulse.collector._hash_policy_document(url)
    assert not pulse.collector._hash_policy_document("https://example.org/Policy/letter.pdf")
    res.content = b"%PDF-1.7\nExample"
    assert pulse.collector._hash_policy_document("https://example.org/Policy/letter.pdf")
