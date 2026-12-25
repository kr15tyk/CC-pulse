"""Per-collection NSA request pacing and conditional PDF checks."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import os
from pathlib import Path
import re
import time

log = logging.getLogger(__name__)
DOCUMENT_HOSTS = {"www.nsa.gov", "media.defense.gov"}


def same_url(first, second):
    """HTTP clients uppercase percent escapes. Preserve path case and query values."""
    def normalized(url):
        return re.sub(r"%[0-9a-fA-F]{2}", lambda m: m[0].upper(), url)

    return isinstance(first, str) and isinstance(second, str) and normalized(first) == normalized(second)


def prior_documents(snapshot_dir):
    """Use a snapshot only as metadata for URLs found in the current pages."""
    try:
        supplied = os.getenv("CC_CSFC_PRIOR")
        path = Path(supplied) if supplied else max(
            Path(snapshot_dir).glob("????-??-??.json"), default=None
        )
        if not path or not path.is_file():
            return {}
        source = json.loads(path.read_bytes())["csfc"]
        return {
            doc["url"]: doc
            for field in ("documents", "selection_documents")
            for doc in source.get(field, {}).values()
            if isinstance(doc, dict) and isinstance(doc.get("url"), str)
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        log.warning("[CSfC] Previous document metadata unavailable. Checking full documents.")
        return {}


def _http_date(value):
    try:
        if isinstance(value, str) and re.fullmatch(r"[ -~]{1,80}", value):
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo:
                return parsed
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def validators(prior, url, max_bytes):
    if (not prior or prior.get("url") != url or not same_url(prior.get("final_url", url), url)
            or type(prior.get("size")) is not int or not 0 < prior["size"] <= max_bytes
            or not re.fullmatch(r"[0-9a-f]{64}", str(prior.get("sha256", "")))):
        return {}
    headers = {}
    etag = prior.get("etag")
    if isinstance(etag, str) and re.fullmatch(r'(?:W/)?"[!#-~]{0,512}"', etag):
        headers["If-None-Match"] = etag
    modified = prior.get("last_modified")
    parsed = _http_date(modified)
    if parsed and parsed <= datetime.now(timezone.utc):
        headers["If-Modified-Since"] = modified
    return headers


def retry_after(response):
    header = response.headers.get("Retry-After", "")
    return header.strip() if isinstance(header, str) else ""


class Reads:
    """Single-owner state for one CSfC job. Never delay another collector."""
    def __init__(self):
        self.resource = ""
        self.documents = False
        self.next_read = {}
        # Leave room for the optional metadata read, job setup and artifact upload.
        self.deadline = time.monotonic() + 20 * 60

    def ready(self, host):
        now = time.monotonic()
        earliest = self.next_read.get(host, now)
        # A long Retry-After should not stall other hosts such as CISA.
        if max(now, earliest) >= self.deadline or earliest - now > 60:
            return False
        if earliest > now:
            time.sleep(earliest - now)
        if self.documents:
            self.next_read[host] = time.monotonic() + 2
        return True

    def cool_down(self, host, response):
        delay = 15
        value = retry_after(response)
        if value.isascii() and value.isdigit():
            delay = max(delay, int(value[:10]))
        elif until := _http_date(value):
            delay = max(delay, (until - datetime.now(timezone.utc)).total_seconds())
        self.next_read[host] = time.monotonic() + delay
        return delay
