"""get_rss uses a timeout and treats an empty lab feed as a failure."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import collector


@pytest.fixture
def feed(monkeypatch):
    def install(entry_counts):
        response = SimpleNamespace(status_code=202, content=b"x", raise_for_status=lambda: None,
                                   headers={"Content-Type": "text/html"})
        get = MagicMock(return_value=response)
        results = []
        for count in entry_counts:
            parsed = MagicMock(entries=[{"title": "t", "link": "l"}] * count)
            parsed.get.side_effect = lambda key, default=None: default
            results.append(parsed)
        monkeypatch.setattr(collector, "requests", SimpleNamespace(get=get))
        monkeypatch.setattr(collector, "feedparser", SimpleNamespace(
            USER_AGENT="feedparser", parse=MagicMock(side_effect=results)))
        monkeypatch.setattr(collector.config, "RETRY_ATTEMPTS", 2, raising=False)
        monkeypatch.setattr(collector.config, "RETRY_BACKOFF_BASE", 2, raising=False)
        monkeypatch.setattr(collector.time, "sleep", lambda _: None)
        return get
    return install


def test_empty_lab_feed_is_retried(feed):
    get = feed([0, 10])
    assert len(collector.get_rss("https://lab.example/feed", require_items=True)) == 10
    assert get.call_count == 2
    assert get.call_args.kwargs["timeout"] == 30


def test_persistently_empty_feed_logs_the_response(feed, caplog):
    feed([0, 0])
    assert collector.get_rss("https://lab.example/feed", require_items=True) == []
    assert "no feed entries (HTTP 202, text/html, 1 bytes)" in caplog.text


def test_empty_feed_is_allowed_by_default(feed):
    get = feed([0])
    assert collector.get_rss("https://portal.example/feed") == []
    assert get.call_count == 1
