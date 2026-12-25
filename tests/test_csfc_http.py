"""Offline CSfC request sequencing, status handling and conditional reads."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import csfc_http
from test_page_protection import _load


BASE = "https://www.nsa.gov"
PDF = BASE + "/example.pdf"
PRIOR = {"url": PDF, "size": 111, "sha256": "b" * 64, "last_modified": "Tue, 16 Jun 2026 13:28:18 GMT"}


class Clock:
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def c(monkeypatch, tmp_path):
    cfg = _load("config")
    cfg.SNAPSHOT_DIR = str(tmp_path)
    monkeypatch.delenv("CC_CSFC_PRIOR", raising=False)
    monkeypatch.setitem(sys.modules, "config", cfg)
    collector = _load("collector")
    collector.time = Clock()
    monkeypatch.setattr(csfc_http, "time", collector.time)
    collector.SESSION = Mock()
    collector.curl_requests = Mock()
    return collector


def response(status, url=PDF, headers=None, payload=b"%PDF-1.7 new content"):
    result = SimpleNamespace(status_code=status, headers=headers or {}, url=url,
                             close=Mock(), iter_content=Mock(return_value=[payload]),
                             raise_for_status=Mock(return_value=None))
    if status >= 400:
        error = OSError("request failed")
        error.response = result
        result.raise_for_status.side_effect = error
    return result


def test_retrieves_pages_and_feeds_before_serial_unique_pdfs(c):
    c.config.CSFC_PAGES = {"apl": "/components", "cap_packages": "/packages"}
    c.config.CSFC_FEEDS = [{"name": "NSA News", "rss": BASE + "/news"}]
    sequence = []
    c.get_html = lambda url: sequence.append(url) or "page"
    c._parse_csfc_apl_structured = lambda _: [{"vendor": "Example"}]
    c._scrape_csfc_selection_links = lambda _: {"A": PDF, "B": PDF}
    c._scrape_csfc_page_from_soup = lambda _: [{"text": "Package"}]
    package = BASE + "/package.pdf"
    c._find_csfc_capability_documents = lambda _: {"X": {"url": package}}
    c._fetch_rss_items = lambda url: sequence.append(url) or [{"title": "News"}]

    def get(url, **kwargs):
        sequence.append((url, c.time.now))
        return response(200, url)

    c.SESSION.get.side_effect = get
    data = c.collect_csfc()
    assert sequence == [BASE + "/components", BASE + "/packages", BASE + "/news",
                        (package, 0), (PDF, 2)]
    assert data["selection_documents"]["A"]["sha256"] == data["selection_documents"]["B"]["sha256"]
    assert c._nsa_reads.get() is None


def test_access_denial_stops_page_retries_and_delays_next_nsa_request(c):
    c.config.CSFC_PAGES = {"announcements": "/announcements"}
    c.config.CSFC_FEEDS = [{"name": "NSA News", "rss": BASE + "/news"}]
    c.SESSION.get.side_effect = [response(403), response(403)]
    c.curl_requests.get.return_value = response(403)
    data = c.collect_csfc()
    records = data["_retry_report"]["requests"]
    assert [r["resource"] for r in records] == ["CSfC announcements", "NSA News"]
    assert all(r["http_status"] == 403 and r["attempts"] == 1 and not r["recovered"] for r in records)
    assert c.time.now == 15
    assert c.SESSION.get.call_count == 2
    assert not data["_feed_health"]["NSA News"]["success"]
    assert not data["documents"]


def test_retry_after_is_local_and_does_not_block_other_sources(c):
    c.config.CSFC_PAGES = {}
    c.config.CSFC_FEEDS = [
        {"name": "NSA News", "rss": BASE + "/news"},
        {"name": "NSA Press Releases", "url": BASE + "/press", "scrape": "nsa_press"},
        {"name": "CISA News", "rss": "https://www.cisa.gov/news.xml"},
    ]
    c.SESSION.get.side_effect = [response(429, headers={"Retry-After": "3600"}), response(200)]
    c._rss_entries = lambda r, **kw: r.raise_for_status() or [{"title": "Example"}]
    result = c.collect_csfc()
    first, deferred = result["_retry_report"]["requests"]
    assert first["http_status"] == 429
    assert deferred["attempts"] == 0 and "deferred" in deferred["reason"]
    assert result["feeds"]["CISA News"] and not result["feeds"]["NSA Press Releases"]
    assert c.time.now == 0
    assert c.SESSION.get.call_count == 2


@pytest.mark.parametrize("status", [403, 503])
def test_explicit_retry_after_is_honored_on_first_response_for_page_and_pdf(c, status):
    c.SESSION.get.side_effect = [response(status, headers={"Retry-After": "38"}),
                                 response(status, headers={"Retry-After": "45"})]
    token = c._nsa_reads.set(csfc_http.Reads())
    try:
        def collect():
            c._nsa_reads.get().resource = "CSfC announcements"
            assert c.get_html(BASE + "/announcements") is None
            return {"docs": c._fingerprint_csfc_documents({"A": {"url": PDF}})}

        records = c._collect_with_report(collect)["_retry_report"]["requests"]
        assert [r["http_status"] for r in records] == [status, status]
        assert c.SESSION.get.call_count == 2
        c.curl_requests.get.assert_not_called()
        assert c.time.now == 38
        assert c._nsa_reads.get().next_read["www.nsa.gov"] == 83
    finally:
        c._nsa_reads.reset(token)


def test_timeout_still_retries_with_resource_name(c):
    c.config.CSFC_PAGES = {}
    c.config.CSFC_FEEDS = [{"name": "NSA News", "rss": BASE + "/news"}]
    c.SESSION.get.side_effect = [TimeoutError(), response(200)]
    c._rss_entries = lambda r, **kw: [{"title": "News"}]
    data = c.collect_csfc()
    assert data["_retry_report"]["requests"] == [
        {"attempts": 2, "recovered": True, "source": "www.nsa.gov",
         "resource": "NSA News", "reason": "TimeoutError"}]
    assert c.time.now == 1


def test_unmodified_document_requires_matching_verified_prior(c, tmp_path, monkeypatch):
    saved = tmp_path / "previous.json"
    saved.write_text(json.dumps({"csfc": {"selection_documents": {"A": PRIOR}}}))
    monkeypatch.setenv("CC_CSFC_PRIOR", str(saved))
    previous = csfc_http.prior_documents(c.config.SNAPSHOT_DIR)
    reply = response(304)
    c.SESSION.get.return_value = reply
    result = c._fingerprint_csfc_documents({"A": {"url": PDF}}, previous)["A"]
    assert result["sha256"] == PRIOR["sha256"] and result["size"] == 111
    assert result["etag"] == ""
    assert c.SESSION.get.call_args.kwargs["headers"]["If-Modified-Since"] == PRIOR["last_modified"]
    reply.iter_content.assert_not_called()
    reply.close.assert_called_once()


def test_changed_document_gets_new_hash(c):
    prior = {**PRIOR, "etag": '"yesterday"'}
    c.SESSION.get.return_value = response(200, headers={"ETag": '"today"'})
    result = c._fingerprint_csfc_documents({"A": {"url": PDF}}, {PDF: prior})["A"]
    assert c.SESSION.get.call_args.kwargs["headers"]["If-None-Match"] == prior["etag"]
    assert result["sha256"] == hashlib.sha256(b"%PDF-1.7 new content").hexdigest()
    assert result["etag"] == '"today"'


def test_304_accepts_percent_case_but_never_changed_paths_or_tokens(c):
    original = PDF + "?ver=xyz%3d"
    cached = {original: {**PRIOR, "url": original}}
    c.SESSION.get.return_value = response(304, PDF + "?ver=xyz%3D")
    result = c._fingerprint_csfc_documents({"X": {"url": original}}, cached)
    assert result["X"]["sha256"] == PRIOR["sha256"]
    assert not csfc_http.same_url(original, PDF + "?ver=XYZ%3D")
    assert not csfc_http.same_url(original, original.replace("example", "Example"))
    assert not csfc_http.same_url(PDF + "%2F", PDF + "/")
    c.SESSION.get.side_effect = [response(304, BASE + "/other.pdf"), response(200, original)]
    changed = c._fingerprint_csfc_documents({"X": {"url": original}}, cached)
    assert changed["X"]["sha256"] != PRIOR["sha256"]
    assert "If-Modified-Since" not in c.SESSION.get.call_args.kwargs["headers"]


@pytest.mark.parametrize("prior", [
    None, {**PRIOR, "url": PDF + "?v=2"}, {**PRIOR, "final_url": BASE + "/other.pdf"},
    {**PRIOR, "sha256": ""}, {**PRIOR, "size": 10**10},
    {**PRIOR, "last_modified": "bad\r\nInjected: yes", "etag": '"abc"\n'},
])
def test_untrusted_or_missing_prior_cannot_validate_304(c, prior):
    c.SESSION.get.return_value = response(304)
    result = c._fingerprint_csfc_documents({"A": {"url": PDF}}, {PDF: prior})["A"]
    assert "sha256" not in result
    assert not any(h.startswith("If-") for h in c.SESSION.get.call_args.kwargs["headers"])


def test_metadata_is_optional_and_latest_local_snapshot_used(c):
    root = Path(c.config.SNAPSHOT_DIR)
    assert csfc_http.prior_documents(root) == {}
    (root / "2026-12-24.json").write_text("broken")
    assert csfc_http.prior_documents(root) == {}
    (root / "2026-12-25.json").write_text(json.dumps({"csfc": {"documents": {"X": PRIOR}}}))
    assert csfc_http.prior_documents(root) == {PDF: PRIOR}
