"""Operator coverage notes for partial NSA collections. No dispatch or network calls."""
from copy import deepcopy
from datetime import date
import importlib
import json
import sys

import pytest


@pytest.fixture
def reports(monkeypatch):
    # Other suites install stub modules during discovery.
    for name in ("config", "pulse_events", "reports"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    return importlib.import_module("reports")


@pytest.fixture
def outage():
    return {"csfc": {
        "label": "CSfC", "status": "stale", "partial": True,
        "last_success_at": "2026-12-24T13:04:17Z", "detail": "raw diagnostics",
        "pages": {
            "pages.apl": {"status": "healthy", "observed": 103},
            "pages.home": {"status": "empty"},
            "pages.announcements": {"status": "stale", "previous": 8},
            "pages.cap_packages": {"status": "stale", "previous": 34},
            "documents.mobile": {"status": "stale", "previous": 1},
            "documents.wids": {"status": "failed", "previous": 0},
            "selection_documents.TLS": {"status": "healthy"},
            "selection_documents.VoIP": {"status": "failed", "previous": 0},
        },
        "feeds": {"NSA News": {"status": "stale"}, "NSA Press Releases": {"status": "stale"}},
        "retries": [
            {"source": "www.nsa.gov", "resource": resource, "recovered": False,
             "attempts": 1, "http_status": 403, "reason": "denied"}
            for resource in ("CSfC announcements", "NSA News", "Selection PDF · VoIP")
        ],
        "recovered": ["www.nsa.gov on attempt 4"],
    }}


def test_program_and_feeds_share_one_warning_without_modifying_health(reports, outage, monkeypatch):
    saved = deepcopy(outage)
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    title, body = reports.daily({"source_health": outage}, "2026-12-25")
    notes = body.split("Collection and recovery")[1].split("Recorded changes")[0]
    assert "1 source(s) degraded" in title
    assert notes.count("<li>") == notes.count("HTTP 403") == 1
    assert "raw diagnostics" not in notes and "www.nsa.gov on attempt" not in notes
    assert "CSfC — partial coverage" in notes and "103 current product listings" in notes
    assert "Announcements — previous data retained" in notes
    assert "Capability Packages index — previous data retained" in notes
    assert "Capability documents · 0/2 verified, 1 prior result retained, 1 awaiting first verification" in notes
    assert "Selection PDFs · 1/2 verified, 1 awaiting first verification" in notes
    assert "NSA News — stale" in notes and "NSA Press Releases — stale" in notes
    assert "2026-12-24" in notes and "Home" not in notes
    assert "https://github.com/kr15tyk/CC-pulse/actions/runs/123" in body
    assert "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Overview/" in body
    assert "No changes were recorded in the available data" in body
    assert outage == saved


def test_held_role_is_not_reported_as_fully_current(reports, outage):
    h = outage["csfc"]
    h["pages"]["component_role.Firewall"] = {"status": "pending", "previous": 5}
    h["pending"] = [{"key": "component_role.Firewall", "previous": 5, "observed": 0,
                     "token": "review-me", "first_seen": "2026-12-25", "reason": "missing role"}]
    _, body = reports.daily({"source_health": outage}, "2026-12-25")
    assert "103 current product listings" not in body
    assert "Component role · Firewall" in body and "review-me" in body


def test_missing_first_check_has_no_success_date_or_inferred_http_error(reports):
    health = {"csfc": {"status": "failed", "partial": True, "pages": {
        "pages.apl": {"status": "failed", "previous": 0},
        "selection_documents.VoIP": {"status": "failed", "previous": 0,
                                     "last_success_at": "2026-12-24T12:00:00Z"},
    }, "retries": [{"source": "CSfC Components", "attempts": 3, "recovered": False},
                   {"source": "www.nsa.gov", "attempts": 2, "recovered": True, "http_status": 403}]}}
    _, body = reports.daily({"source_health": health}, "2026-12-25")
    assert "Components List — unavailable" in body and "1 awaiting first verification" in body
    assert "2026-12-24" not in body and "HTTP 403" not in body
    assert "retained" not in body and "still unavailable after" not in body


def test_legacy_partial_detail_stays_escaped_and_available(reports):
    health = {"csfc": {"status": "failed", "partial": True,
                       "detail": "Capability document unavailable · A & B <draft>"}}
    _, body = reports.daily({"source_health": health}, "2026-12-25")
    assert "CSfC — partial coverage" in body and "A &amp; B &lt;draft&gt;" in body


def test_feed_only_gap_preserves_other_sources_and_legacy_metadata(reports):
    health = {
        "csfc": {"label": "CSfC", "status": "healthy", "feeds": {
            "NSA News": {"status": "stale"}, "NSA Press Releases": {"status": "failed"},
            "CISA News": {"label": "CISA News", "status": "stale", "detail": "no articles"},
        }, "retries": [{"source": "www.nsa.gov", "attempts": 4, "recovered": False}] * 3},
        "niap": {"label": "NIAP", "status": "failed", "detail": "incomplete response"},
    }
    title, body = reports.daily({"source_health": health}, "2026-12-25")
    assert "3 source(s) degraded" in title
    assert "NSA News — stale" in body and "NSA Press Releases — failed" in body
    assert "CISA News — stale · no articles" in body and "NIAP — failed · incomplete response" in body
    assert "www.nsa.gov" not in body and "HTTP 403" not in body
    assert "current product listings" not in body and "View run" not in body


def test_recovered_document_backlog_is_one_note(reports):
    health = {"csfc": {"label": "CSfC", "status": "healthy", "recovered": [
        "selection_documents.VoIP", "documents.mobile", "documents.wids", "CISA Alerts"]}}
    title, body = reports.daily({"source_health": health}, "2026-12-26")
    assert "degraded" not in title and "www.nsa.gov" not in body
    assert "CSfC recovered · 3 document checks" in body and "CSfC recovered · CISA Alerts" in body
    assert "documents." not in body


def test_weekly_retains_date_and_comparison_count_without_adding_webex_warnings(reports, outage, tmp_path, monkeypatch):
    monkeypatch.setattr(reports.config, "DIFF_DIR", str(tmp_path))
    (tmp_path / "2026-12-25_diff.json").write_text(json.dumps({"source_health": outage}))
    monkeypatch.setattr(reports.pe, "view", lambda *a, **kw: {
        "history_start": "2026-12-21", "events": [], "gaps": [], "milestones": [],
    })
    title, body, webex = reports.weekly(date(2026, 12, 28), {})
    assert "2026-12-21 to 2026-12-27" in title and "7 of 7 daily comparisons" in body
    assert "2026-12-25 · CSfC — partial coverage" in body and body.count("HTTP 403") == 1
    assert "NSA" not in webex and "HTTP 403" not in webex
