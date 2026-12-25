"""
differ.py — Computes diffs between two CC Pulse snapshots.

Compares old and new snapshot dicts, returning a diff dict with
per-source change lists and keyword alerts.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from collections import Counter
from urllib.parse import urljoin
from typing import Any

import config
from priority_terms import matches as match_terms
from source_health import component_link_key, selection_path

log = logging.getLogger(__name__)

# -- Types ---------------------------------------------------------------------
Snapshot = dict[str, Any]
Records = list[dict[str, Any]]

# -- Internal helpers ----------------------------------------------------------

def _add(alerts: list, source: str, kind: str, title: str, *,
         url: str = "", detail: str = "", keywords: list | None = None, tab: str = "us",
         record_id=None) -> None:
    """Append a structured alert entry."""
    alerts.append({
        "source": source,
        "kind": kind,
        "title": title,
        "url": url,
        "detail": detail,
        "matched_keywords": keywords or [],  # fix #22: was "keywords"
        "tab": tab,
    })
    if record_id not in (None, ""):
        alerts[-1]["record_id"] = str(record_id)


def check_schema_compat(old: Snapshot, new: Snapshot) -> None:
    """Warn if snapshot schema versions differ."""
    ov = old.get("schema_version", 1)
    nv = new.get("schema_version", 1)
    if ov != nv:
        log.warning("Schema version mismatch: old=%s new=%s — diff may be incomplete.", ov, nv)

# -- Keyword alert scanner -----------------------------------------------------

def _ids(records: Records, key: str) -> set[str]:
    """Return a set of stringified key values from a list of records."""
    return {str(r[key]) for r in records if key in r}

def byid(records: Records, key: str) -> dict[str, Any]:
    """Index a list of records by a string key field."""
    return {str(r[key]): r for r in records if key in r}


def _record_fingerprint(record: dict) -> str:
    """Return a deterministic representation excluding derived diff fields."""
    clean = {
        key: value
        for key, value in record.items()
        if not key.startswith("_")
    }
    return json.dumps(clean, sort_keys=True, default=str, separators=(",", ":"))


def _revision(old: dict, new: dict, fields=None) -> dict:
    """Keep current fields where existing renderers expect them and include the before values."""
    if fields is None:
        fields = sorted((set(old) | set(new)) - {"old_values", "changed_fields"})
    changes = [
        key for key in fields if not key.startswith("_") and old.get(key) != new.get(key)
    ]
    return {
        **copy.deepcopy(new),
        "changed_fields": changes,
        "old_values": {key: copy.deepcopy(old.get(key)) for key in changes},
    }


def _diff_revision_records(
    old_records: Records,
    new_records: Records,
    identity,
) -> dict[str, list[dict]]:
    """Diff API records by identity and detect content revisions/removals."""
    old_map = {
        str(identity(record)): record
        for record in old_records
        if identity(record) not in (None, "")
    }
    new_map = {
        str(identity(record)): record
        for record in new_records
        if identity(record) not in (None, "")
    }
    old_ids = set(old_map)
    new_ids = set(new_map)
    added = [copy.deepcopy(new_map[key]) for key in new_ids - old_ids]
    removed = [copy.deepcopy(old_map[key]) for key in old_ids - new_ids]
    revised = []
    deactivated = []
    reactivated = []
    for key in old_ids & new_ids:
        old_item = old_map[key]
        new_item = new_map[key]
        old_active = old_item.get("active")
        new_active = new_item.get("active")
        if old_active is True and new_active is False:
            changed = _revision(old_item, new_item)
            changed["_old_active"] = True
            deactivated.append(changed)
        elif old_active is False and new_active is True:
            changed = _revision(old_item, new_item)
            changed["_old_active"] = False
            reactivated.append(changed)
        elif _record_fingerprint(old_item) != _record_fingerprint(new_item):
            changed = _revision(old_item, new_item)
            changed["_old_moddate"] = old_item.get("moddate", "")
            revised.append(changed)
    return {
        "added": added,
        "revised": revised,
        "deactivated": deactivated,
        "reactivated": reactivated,
        "removed": removed,
    }

def categorize_news(title: str) -> str:
    """Map a news/feed item title to a category using NEWS_CATEGORY_KEYWORDS."""
    t = title.lower()
    for cat, keywords in config.NEWS_CATEGORY_KEYWORDS.items():
        if cat == "NEWS":
            continue
        if any(kw in t for kw in keywords):
            return cat
    return "NEWS"

def is_cisco_ndcpp(product: dict[str, Any]) -> bool:
    """Return True if a PCL product is a Cisco NDcPP certification."""
    vendor = (product.get("vendor_id_name") or "").lower()
    if not any(kw in vendor for kw in config.CISCO_VENDOR_KEYWORDS):
        return False
    pps = product.get("protection_profiles") or []
    return any(
        any(kw in (pp.get("pp_short_name") or "") for kw in config.NDCPP_PP_KEYWORDS)
        for pp in pps
    )
def _headers_changed(old_h: dict, new_h: dict) -> bool:
    """Return True if any change-detection field differs between two header dicts.

    Checks in order of reliability:
    1. ETag — most authoritative when present
    2. Last-Modified — widely supported
    3. Content-Length — rough version signal (can change without content change)
    4. partial_hash — MD5 of first 2 KB; populated only when 1-3 are all absent
    """
    for field in ("etag", "last_modified", "content_length", "partial_hash"):
        old_val = old_h.get(field, "")
        new_val = new_h.get(field, "")
        # Only compare if at least one side has a non-empty value
        if old_val or new_val:
            if old_val != new_val:
                return True
    return False


def _niap_text(row: dict, *fields: str) -> str:
    """Read only selected current fields. Ignore HTML attributes and hidden scripts."""
    parts = []
    for field in fields:
        value = row.get(field)
        if not isinstance(value, str) or not value:
            continue
        if "<" in value or "&" in value:
            from bs4 import BeautifulSoup
            value = BeautifulSoup(value, "html.parser").get_text(" ", strip=True)
        parts.append(value)
    return " ".join(parts)


def _niap_search_text(source: str, item: dict) -> str:
    """Include the affected profiles and available prose without scanning file metadata."""
    profile_fields = ("pp_short_name", "pp_name", "pp_common_name")
    fields = ("title", "name", "text", "detail", "description")
    if source == "NIAP TD":
        parts = [_niap_text(item, "title", "identifier", "related_to")]
        for field in ("protection_profile", "sunset_protection_profile"):
            profiles = item.get(field) or []
            if not isinstance(profiles, list):
                profiles = [profiles]
            for profile in profiles:
                if isinstance(profile, dict):
                    parts.append(_niap_text(profile, *profile_fields))
                elif isinstance(profile, str):
                    parts.append(profile)
        return " ".join(parts)
    if source == "NIAP PP":
        return _niap_text(item, *fields, *profile_fields)
    if source == "NIAP Policies":
        # Policy files are fingerprinted separately. Match only the available
        # policy and addendum text, never a filename, URL or hash.
        rows = [item, *(item.get("addendums") or [])]
        return " ".join(
            _niap_text(row, *fields, "policy_title", "policy_text", "summary", "body", "content")
            for row in rows if isinstance(row, dict)
        )
    return _niap_text(item, *fields, "subject", "announcement", "body")


def flag_alerts(diff: Snapshot) -> list[dict]:
    """Scan a diff for keyword matches and return structured alert list."""
    alerts: list[dict] = []

    def _matches(text: str) -> list[str]:
        return match_terms(text, config.WATCH_KEYWORDS)

    def _scan_items(source: str, items: list[dict], url_key: str = "url", tab: str = "us",
                    id_key: str | None = None) -> None:
        for item in items:
            title = (
                item.get("title", "") or item.get("policy_title", "")
                or item.get("name") or item.get("text") or item.get("pp_short_name") or item.get("pp_name") or ""
            )
            detail = item.get("detail") or item.get("description") or ""
            url = (
                item.get(url_key, "")
                or item.get("url", "")
                or item.get("link", "")
                or item.get("href", "")
            )
            scan = _niap_search_text(source, item) if source.startswith("NIAP ") else title + " " + detail
            hits = _matches(scan)
            if hits:
                _add(alerts, source, item.get("kind", "alert"), title,
                     url=url, detail=detail, keywords=hits, tab=tab, record_id=item.get(id_key) if id_key else None)

    def _add_text(source: str, kind: str, text: str,
                  url: str = "", detail: str = "", tab: str = "us",
                  additional_keywords: list[str] | None = None) -> None:
        """Scan a raw scraped text blob (lower-signal) against _matches only."""
        hits = _matches(text)
        for keyword in additional_keywords or []:
            if keyword.lower() in text.lower() and keyword not in hits:
                hits.append(keyword)
        if hits:
            truncated = text[:120].rstrip() + ("…" if len(text) > 120 else "")
            _add(alerts, source, kind, truncated, url=url, detail=detail, keywords=hits, tab=tab)
    # NIAP PCL (Cisco NDcPP certs)
    for item in diff.get("niap", {}).get("cisco_ndcpp", {}).get("added", []):
        title = item.get("product_name", item.get("title", item.get("name", "")))
        hits = _matches(title)
        if hits:
            _add(alerts, "NIAP PCL", "new_cert", title,
                 url=item.get("url", ""), keywords=hits, tab="us", record_id=item.get("product_id"))

    # NIAP Protection Profiles
    _scan_items("NIAP PP", diff.get("niap", {}).get("pps", {}).get("added", []), id_key="pp_id")
    _scan_items("NIAP PP", diff.get("niap", {}).get("pps", {}).get("sunset_changes", []), id_key="pp_id")
    for item in diff.get("niap", {}).get("pps", {}).get("revised", []):
        title = item.get("pp_short_name") or item.get("pp_name") or "Protection Profile"
        _add(
            alerts, "NIAP PP", "updated", title,
            url=item.get("document_url") or config.NIAP_BASE + "/protection-profiles",
            detail="Protection Profile metadata revised: " + ", ".join(item.get("changed_fields", [])),
            keywords=["CNSA/PQC"] if item.get("document_url") else [], tab="us", record_id=item.get("pp_id"),
        )
    for item in diff.get("niap", {}).get("pps", {}).get("content_changes", []):
        title = item.get("pp_short_name") or item.get("pp_name") or "Protection Profile"
        markers = ", ".join(item.get("cnsa_markers") or []) or "no detected CNSA markers"
        _add(
            alerts, "NIAP PP Document", "updated", title,
            url=item.get("document_url") or config.NIAP_BASE + "/protection-profiles",
            detail=(
                ("Published PP document content changed" if item.get("hash_changed")
                 else "Published PP file version changed")
                + f" · markers: {markers}"
            ),
            keywords=["CNSA", "PQC"], tab="us", record_id=item.get("pp_id"),
        )

    # NIAP Technical Decisions
    _TD_BASE = "https://www.niap-ccevs.org/technical-decisions"
    for bucket, kind in (("added", "new"), ("revised", "updated"),
                         ("newly_archived", "archived"), ("removed", "removed")):
        for td in diff.get("niap", {}).get("tds", {}).get(bucket, []):
            title = td.get("title") or td.get("identifier") or ""
            detail = td.get("identifier") or ""
            url = f"{_TD_BASE}/{detail}" if detail else _TD_BASE
            hits = _matches(_niap_search_text("NIAP TD", td))
            if hits:
                _add(alerts, "NIAP TD", kind, title,
                     url=url, detail=detail, keywords=hits, tab="us", record_id=detail)

    # NIAP announcements and policy letters
    for kind in ("added", "revised", "reactivated"):
        _scan_items(
            "NIAP News",
            diff.get("niap", {}).get("news", {}).get(kind, []),
            id_key="id",
        )
        _scan_items(
            "NIAP Events",
            diff.get("niap", {}).get("events", {}).get(kind, []),
            id_key="id",
        )
        _scan_items(
            "NIAP Policies",
            diff.get("niap", {}).get("policies", {}).get(kind, []),
            id_key="policy_num",
        )

    # CC Portal and CC Crypto both read the portal news page. Avoid a second
    # alert when both parsers picked up the same news paragraph.
    crypto_news = diff.get("cc_crypto", {}).get("pages", {}).get("news", {}).get("added", [])
    crypto_texts = {re.sub(r"\s+", "", item.get("text") or "").casefold() for item in crypto_news}
    for key in ("news", "pps", "products"):
        page = diff.get("cc_portal", {}).get(key, {})
        for bucket in ("added", "updated"):
            rows = page.get(bucket, [])
            if key == "news" and bucket == "added":
                rows = [row for row in rows
                        if re.sub(r"\s+", "", row.get("text") or "").casefold() not in crypto_texts]
            _scan_items("CC Portal", rows, tab="intl")

    # CCTL Labs -- fix #22: diff_cctl_labs returns {lab_name: [items]}, not {"added": [...]}
    for lab_items in diff.get("cctl_labs", {}).values():
        _scan_items("CCTL Labs", lab_items, tab="intl")
    # CSfC Component Selections -- href/ver token change means NSA updated the document
    for sel_name, change in diff.get("csfc", {}).get("selection_links", {}).items():
        if change.get("changed"):
            old_href = change.get("old_href", "")
            new_href = change.get("new_href", "")
            detail = (
                "NSA added a new component selection document for this role"
                if not old_href
                else "NSA removed the component selection document for this role"
                if not new_href
                else "NSA updated the component selection document for this role"
            )
            pdf_href = new_href or old_href
            _add(
                alerts,
                "CSfC Component Selections",
                "updated",
                sel_name,
                url=pdf_href or config.CSFC_PRODUCT_LIST_URL,
                detail=detail,
                keywords=["CSfC"],
                tab="us",
            )

    for kind in ("added", "removed", "updated"):
        for item in diff.get("csfc", {}).get("documents", {}).get(kind, []):
            _add(
                alerts,
                "CSfC Capability Package",
                kind,
                item.get("label") or item.get("key") or "Capability package",
                url=item.get("url") or item.get("old_url") or (
                    config.CSFC_BASE + config.CSFC_PAGES["cap_packages"]
                ),
                detail="Tracked CSfC capability-package document changed",
                keywords=["CSfC", "CNSA", "PQC"],
                tab="us",
            )

    # Keep a reference to the exact component row until reports.prioritize
    # connects the alert with its event. Several roles can share a product URL,
    # and the display text is deliberately truncated.
    for page_key, page_diff in diff.get("csfc", {}).get("pages", {}).items():
        component = page_key == "apl"
        path = getattr(config, "CSFC_PAGES", {}).get(page_key, "")
        fallback = config.CSFC_PRODUCT_LIST_URL if component or not path else config.CSFC_BASE + path
        for bucket, kind in (("added", "new"), ("removed", "removed"), ("updated", "updated")):
            for index, item in enumerate(page_diff.get(bucket, [])):
                before = len(alerts)
                _add_text(
                    "CSfC Components List" if component else f"CSfC: {page_key}",
                    "new_cert" if component and kind == "new" else kind,
                    item.get("text") or item.get("name") or "",
                    url=item.get("href") or item.get("link") or fallback,
                    detail=f"{kind.capitalize()} item on CSfC {page_key.replace('_', ' ')} page",
                    additional_keywords=config.CISCO_VENDOR_KEYWORDS if component else [],
                )
                if component and len(alerts) > before:
                    alerts[-1]["component_ref"] = [bucket, index]
                elif len(alerts) > before:
                    # The displayed title may be shortened and multiple entries can share a URL.
                    alerts[-1]["page_ref"] = [page_key, bucket, index]

    # Government press releases and news (NSA, CISA) -- the collector tags
    # each item with cc_relevant from its article body; only those alert.
    for feed_name, items in diff.get("csfc", {}).get("feeds", {}).items():
        for item in items:
            if not item.get("cc_relevant"):
                continue
            keywords = list(item.get("cc_keywords", []))
            _add(alerts, feed_name, "advisory", item.get("title", ""),
                 url=item.get("link", ""),
                 detail="CC-relevant: " + ", ".join(keywords),
                 keywords=keywords, tab="us")

    # CC Crypto Catalog page changes — fire unconditionally for publications (fix #27)
    # The publications page is curated CC crypto content; all new items are relevant.
    _cc_crypto_urls = {
        "publications": "https://www.commoncriteriaportal.org/cc/index.cfm",
        "news": "https://www.commoncriteriaportal.org/news/index.cfm",
        "communities": "https://www.commoncriteriaportal.org/communities/index.cfm",
    }
    _cc_crypto_unconditional = {"publications", "news"}
    for page_key, page_diff in diff.get("cc_crypto", {}).get("pages", {}).items():
        for item in page_diff.get("added", []):
            page_url = item.get("href") or _cc_crypto_urls.get(page_key, "https://www.commoncriteriaportal.org/cc/index.cfm")
            detail = f"New item on CC Crypto {page_key} page"
            if page_key in _cc_crypto_unconditional:
                title = item.get("text", "")[:120]
                _add(alerts, f"CC Crypto: {page_key}", "publication", title,
                     url=page_url, detail=detail, tab="us")
            else:
                _add_text(f"CC Crypto: {page_key}", "publication",
                          item.get("text", ""),
                          url=page_url, detail=detail, tab="us")
    # NATO NIAPCL — Cisco additions are alert-worthy by construction (the
    # list is already Cisco-filtered), so they use unconditional _add with an
    # explicit "cisco" keyword rather than the keyword-gated _add_text. The
    # old _add_text gating silently dropped every one of these: "cisco" was
    # only in the never-referenced BODY_WATCH_KEYWORDS list, so the scan
    # found no hits and the alert never fired.
    nato = diff.get("nato", {})
    nato_baseline = nato.get("baseline_reset", False)
    nato_cisco_urls = {
        (item.get("link") or "").strip()
        for item in nato.get("cisco_added", [])
    } - {""}
    if not nato_baseline:
        for item in nato.get("cisco_added", []):
            _add(alerts, "NATO NIAPCL", "new_cert",
                 item.get("name", "") or item.get("raw_text", "")[:80],
                 url=item.get("link") or config.NATO_NIAPCL_URL,
                 detail=f"New Cisco product on NATO NIAPCL · {item.get('manufacturer', '')}",
                 keywords=["cisco"], tab="intl")

    # NATO NIAPCL page changes (skip items already alerted as Cisco adds —
    # the monitored NIAPCL pages are Cisco-filtered searches, so page items
    # and cisco_added overlap)
    for page_key, page_diff in nato.get("pages", {}).items():
        for item in page_diff.get("added", []):
            if (item.get("link") or "").strip() in nato_cisco_urls:
                continue
            _add_text(f"NATO NIAPCL: {page_key}", "new",
                      item.get("text", "") or item.get("raw_text", ""),
                      url=item.get("link") or config.NATO_NIAPCL_URL,
                      detail=f"New item on NATO NIAPCL {page_key} page",
                      tab="intl")

    # EUCC requirements page changes
    eucc = diff.get("eucc", {})
    eucc_baseline = eucc.get("baseline_reset", False)
    for item in eucc.get("pages", {}).get("requirements", {}).get("added", []):
        _add_text("EUCC Requirements", "updated",
                  item.get("text", ""),
                  url=item.get("href") or config.EUCC_REQUIREMENTS_URL,
                  detail="New item on EUCC requirements / scheme page",
                  tab="eu")

    # EUCC Cisco-specific certificates — unconditional, same reasoning as
    # NATO above. Suppressed on baseline resets (source format change makes
    # old certificates re-detect as new; see diff_eucc).
    eucc_cisco_urls = {
        (item.get("href") or "").strip()
        for item in eucc.get("cisco_added", [])
    } - {""}
    if not eucc_baseline:
        for item in eucc.get("cisco_added", []):
            _add(alerts, "EUCC Certificates", "new_cert",
                 item.get("name", "") or item.get("text", "")[:80],
                 url=item.get("href") or config.EUCC_CERTIFICATES_URL,
                 detail="New Cisco EUCC certified product",
                 keywords=["cisco", "EUCC"], tab="eu")

        # EUCC certificate additions (general, keyword-gated; skip Cisco
        # items already alerted above)
        for item in eucc.get("pages", {}).get("certificates", {}).get("added", []):
            if (item.get("href") or "").strip() in eucc_cisco_urls:
                continue
            _add_text("EUCC Certificates", "new_cert",
                      item.get("text", "") or item.get("name", ""),
                      url=item.get("href") or config.EUCC_CERTIFICATES_URL,
                      detail="New EUCC certified product",
                      tab="eu")

    # ND-iTC — NIT RFIs and Allowed-With lists. Every change alerts.
    nd = diff.get("nd_itc", {})
    if not nd.get("baseline_reset") and not nd.get("collection_failure"):
        rfis = nd.get("nit_rfis", {})
        for item in rfis.get("added", []):
            _add(alerts, "ND-iTC NIT RFI", "new",
                 f"{item.get('rfi_id', '')}: {item.get('title', '')}".strip(": "),
                 url=item.get("href") or config.ND_ITC_TD_URL,
                 detail=(f"New NIT RFI · Impact: {item.get('impact') or 'N/A'}"
                         f" · Status: {item.get('status', '')}"),
                 keywords=["NDcPP"], tab="intl")
        for item in rfis.get("status_changes", []):
            _add(alerts, "ND-iTC NIT RFI", "updated",
                 f"{item.get('rfi_id', '')}: {item.get('title', '')}".strip(": "),
                 url=item.get("href") or config.ND_ITC_TD_URL,
                 detail=(f"NIT RFI status: {item.get('old_status', '?')}"
                         f" → {item.get('new_status', '?')}"),
                 keywords=["NDcPP"], tab="intl")
        for item in rfis.get("revised", []):
            _add(alerts, "ND-iTC NIT RFI", "updated",
                 f"{item.get('rfi_id', '')}: {item.get('title', '')}".strip(": "),
                 url=item.get("href") or config.ND_ITC_TD_URL,
                 detail="NIT RFI revised (title, reference, impact, or PDF changed)",
                 keywords=["NDcPP"], tab="intl")
        for item in rfis.get("newly_archived", []):
            _add(alerts, "ND-iTC NIT RFI", "archived",
                 f"{item.get('rfi_id', '')}: {item.get('title', '')}".strip(": "),
                 url=item.get("href") or config.ND_ITC_TD_URL,
                 detail="NIT RFI moved to the archived Technical Decisions list",
                 keywords=["NDcPP"], tab="intl")

        awl = nd.get("awl", {})

        def _awl_url(item: dict) -> str:
            return config.ND_ITC_AWL_URLS.get(item.get("list", ""), config.ND_ITC_BASE)

        for item in awl.get("added", []):
            _add(alerts, "ND-iTC Allowed-With", "new", item.get("object_id", ""),
                 url=_awl_url(item),
                 detail=(f"Added to the {item.get('section', '')} allowed-with "
                         f"list · version {item.get('object_version', '')}"),
                 keywords=["NDcPP"], tab="intl")
        for item in awl.get("removed", []):
            _add(alerts, "ND-iTC Allowed-With", "removed", item.get("object_id", ""),
                 url=_awl_url(item),
                 detail=f"Removed from the {item.get('section', '')} allowed-with list",
                 keywords=["NDcPP"], tab="intl")
        for item in awl.get("version_changes", []):
            _add(alerts, "ND-iTC Allowed-With", "updated", item.get("object_id", ""),
                 url=_awl_url(item),
                 detail=(f"{item.get('section', '')} allowed-with entry version: "
                         f"{item.get('old_version', '?')} → {item.get('new_version', '?')}"),
                 keywords=["NDcPP"], tab="intl")
        for item in awl.get("list_updates", []):
            _add(alerts, "ND-iTC Allowed-With", "updated",
                 f"Allowed-with list document updated ({item.get('list', '')})",
                 url=_awl_url(item),
                 detail=(f"List version: {item.get('old_awl_version', '?')}"
                         f" → {item.get('awl_version', '?')}"
                         f" ({item.get('awl_date', '')})"),
                 keywords=["NDcPP"], tab="intl")

    # IETF CNSA profiles and the RFC 8446 -> RFC 9846 transition are direct,
    # high-value standards signals and do not depend on keyword matching.
    ietf = diff.get("ietf_cnsa", {})
    for kind in ("added", "removed", "updated"):
        for item in ietf.get(kind, []):
            detail = "IETF CNSA profile metadata or full text changed"
            if item.get("changed_fields"):
                detail += ": " + ", ".join(item["changed_fields"])
            _add(alerts, "IETF CNSA", kind,
                 item.get("title") or item.get("name") or "CNSA profile",
                 url=item.get("document_url") or config.IETF_DATATRACKER_BASE,
                 detail=detail, keywords=["CNSA", "PQC"], tab="us")
    for item in ietf.get("rfc9846_adoption", []):
        detail = (
            "TLS CNSA profile replaced RFC 8446 with RFC 9846"
            if item.get("replaced_rfc8446")
            else "TLS CNSA profile now references RFC 9846"
        )
        _add(alerts, "IETF CNSA TLS", "rfc_transition",
             "RFC 9846 adopted by the CNSA 2.0 TLS profile",
             url=item.get("document_url") or config.IETF_DATATRACKER_BASE,
             detail=detail, keywords=["CNSA", "RFC 9846", "TLS"], tab="us")

    ieee = diff.get("ieee_pqc", {})
    for kind in ("added", "removed", "updated"):
        for item in ieee.get(kind, []):
            draft_change = ""
            if item.get("old_draft") != item.get("draft"):
                draft_change = f" · draft {item.get('old_draft') or '?'} → {item.get('draft') or '?'}"
            _add(alerts, "IEEE 802.11bt", kind,
                 f"{item.get('project', 'P802.11bt')} {item.get('title', 'Post-Quantum Cryptography')}",
                 url=item.get("timeline_url") or config.IEEE_80211_TIMELINE_URL,
                 detail="IEEE 802.11bt milestone/status changed" + draft_change,
                 keywords=["PQC", "802.11bt"], tab="us")

    if alerts:
        log.warning("[Alerts] %d keyword match(es) found!", len(alerts))
    return alerts
# -- NIAP diffs ----------------------------------------------------------------
def diff_niap_pps(old_pps: Records, new_pps: Records) -> dict[str, Any]:
    old_map = byid(old_pps, "pp_id")
    new_map = byid(new_pps, "pp_id")
    old_ids = set(old_map)
    new_ids = set(new_map)

    added = [new_map[i] for i in new_ids - old_ids]
    removed = [old_map[i] for i in old_ids - new_ids]

    sunset_changes = []
    for pid in old_ids & new_ids:
        old_s = old_map[pid].get("sunset_date")
        new_s = new_map[pid].get("sunset_date")
        if (old_s or "") != (new_s or ""):
            sunset_changes.append({
                **_revision(old_map[pid], new_map[pid], ("sunset_date",)),
                "old_sunset": old_s, "new_sunset": new_s or "",
            })

    status_changes = []
    for pid in old_ids & new_ids:
        old_st = old_map[pid].get("status")
        new_st = new_map[pid].get("status")
        if old_st != new_st:
            status_changes.append({
                **_revision(old_map[pid], new_map[pid], ("status",)),
                "old_status": old_st, "new_status": new_st,
            })

    metadata_fields = (
        "pp_short_name", "pp_name", "pp_date", "pp_transition",
        "cc_version", "tech_type", "pp_sponsor_id",
    )
    revised = []
    content_changes = []
    for pid in old_ids & new_ids:
        old_item = old_map[pid]
        new_item = new_map[pid]
        changed_fields = [
            field for field in metadata_fields
            if old_item.get(field) != new_item.get(field)
        ]
        if changed_fields:
            revised.append({
                **new_item,
                "changed_fields": changed_fields,
                "old_values": {field: old_item.get(field) for field in changed_fields},
            })

        old_hash = old_item.get("document_sha256") or ""
        new_hash = new_item.get("document_sha256") or ""
        hash_changed = bool(old_hash and new_hash and old_hash != new_hash)
        markers_comparable = "cnsa_markers" in old_item and "cnsa_markers" in new_item
        markers_changed = (
            markers_comparable
            and sorted(old_item.get("cnsa_markers") or [])
            != sorted(new_item.get("cnsa_markers") or [])
        )
        old_file_id = old_item.get("document_file_id")
        new_file_id = new_item.get("document_file_id")
        old_filename = old_item.get("document_filename") or ""
        new_filename = new_item.get("document_filename") or ""
        file_changed = bool(
            old_file_id not in (None, "") and new_file_id not in (None, "")
            and str(old_file_id) != str(new_file_id)
        ) or bool(old_filename and new_filename and old_filename != new_filename)
        if hash_changed or markers_changed or file_changed:
            content_changes.append({
                **_revision(old_item, new_item, (
                    "document_sha256", "cnsa_markers", "document_file_id", "document_filename",
                )),
                "old_document_sha256": old_hash,
                "old_cnsa_markers": old_item.get("cnsa_markers") or [],
                "hash_changed": hash_changed,
                "markers_changed": markers_changed,
                "file_changed": file_changed,
                "old_document_file_id": old_file_id,
                "old_document_filename": old_filename,
            })

    return {
        "added": added,
        "removed": removed,
        "sunset_changes": sunset_changes,
        "status_changes": status_changes,
        "revised": revised,
        "content_changes": content_changes,
    }

def diff_niap_tds(old_tds: Records, new_tds: Records) -> dict[str, Any]:
    """NIAP can archive a TD without setting removed_on."""
    old_map = byid(old_tds, "td_id")
    new_map = byid(new_tds, "td_id")
    result = {
        "added": [row for key, row in new_map.items() if key not in old_map],
        "removed": [row for key, row in old_map.items() if key not in new_map],
        "newly_archived": [],
        "revised": [],
    }
    for tid in sorted(old_map.keys() & new_map.keys()):
        old, new = old_map[tid], new_map[tid]
        # Nested profile records contain unrelated PP edits and large HTML fields.
        fields = ("identifier", "title", "related_to", "publication_date", "removed_on", "status")
        if all(old.get(f) == new.get(f) for f in fields):
            continue
        change = _revision(old, new, fields)
        change.update(old_status=old.get("status", ""), new_status=new.get("status", ""))
        if not old.get("removed_on") and new.get("removed_on"):
            result["removed"].append(change)
        elif old.get("status") != "Archived" and new.get("status") == "Archived":
            result["newly_archived"].append(change)
        else:
            result["revised"].append(change)
    return result


_PRODUCT_FIELDS = (
    "product_name", "vendor_id_name", "assigned_lab_name", "status_sort",
    "certification_date", "sunset_date", "kicked_off_date", "active_maintenances",
    "submitting_country_id_code", "v_id",
)


def _product_transition(old, new):
    return {
        **_revision(old, new, _PRODUCT_FIELDS),
        "old_status": old.get("status_sort", ""),
        "new_status": new.get("status_sort", ""),
    }


def diff_niap_pcl_cisco(old_pcl: Records, new_pcl: Records) -> dict[str, Any]:
    old_cisco = {str(p["product_id"]): p for p in old_pcl if is_cisco_ndcpp(p)}
    new_cisco = {str(p["product_id"]): p for p in new_pcl if is_cisco_ndcpp(p)}
    # Newly added to PCL already certified
    brand_new = [new_cisco[i] for i in set(new_cisco) - set(old_cisco)
                 if new_cisco[i].get("status_sort") == "Certified"]
    # Was In Progress, now Certified (the most common transition)
    newly_certified = [
        _product_transition(old_cisco[pid], new_cisco[pid]) for pid in set(old_cisco) & set(new_cisco)
        if (old_cisco[pid].get("status_sort") in ("In Progress", "In Review")
            and new_cisco[pid].get("status_sort") == "Certified")
    ]
    added = brand_new + newly_certified
    removed = [old_cisco[i] for i in set(old_cisco) - set(new_cisco)]
    newly_archived = [
        _product_transition(old_cisco[pid], new_cisco[pid]) for pid in set(old_cisco) & set(new_cisco)
        if (old_cisco[pid].get("status_sort") == "Certified"
            and new_cisco[pid].get("status_sort") == "Archived")
    ]
    return {"added": added, "removed": removed, "newly_archived": newly_archived}

def diff_niap_pcl_all(old_pcl: Records, new_pcl: Records) -> dict[str, Any]:
    """Diff the full NIAP PCL across all tech types — certifications only.

    A PCL listing is not a certification. Products appearing with status
    "In Progress"/"In Review" belong to the in_evaluation diff and were
    previously double-reported here as "New Certifications" on the
    dashboard. "added" therefore means newly certified: brand-new to the
    list with status Certified, or an existing listing (typically
    in-evaluation) transitioning to Certified. "removed" likewise excludes
    in-evaluation listings leaving the list — those are reported as
    "Left Evaluation" by diff_niap_in_evaluation.
    """
    old_all = {str(p["product_id"]): p for p in old_pcl}
    new_all = {str(p["product_id"]): p for p in new_pcl}
    brand_new = [
        new_all[i] for i in set(new_all) - set(old_all)
        if new_all[i].get("status_sort") == "Certified"
    ]
    newly_certified = [
        _product_transition(old_all[pid], new_all[pid]) for pid in set(old_all) & set(new_all)
        if (old_all[pid].get("status_sort") != "Certified"
            and new_all[pid].get("status_sort") == "Certified")
    ]
    added = brand_new + newly_certified
    removed = [
        old_all[i] for i in set(old_all) - set(new_all)
        if old_all[i].get("status_sort") not in ("In Progress", "In Review")
    ]
    newly_archived = [
        _product_transition(old_all[pid], new_all[pid])
        for pid in set(old_all) & set(new_all)
        if (old_all[pid].get("status_sort") == "Certified"
            and new_all[pid].get("status_sort") == "Archived")
    ]
    transitioned = {str(p["product_id"]) for p in newly_certified + newly_archived}
    updated = [
        _product_transition(old_all[pid], new_all[pid])
        for pid in sorted((old_all.keys() & new_all.keys()) - transitioned)
        if any(old_all[pid].get(f) != new_all[pid].get(f) for f in _PRODUCT_FIELDS)
    ]
    return {"added": added, "removed": removed,
            "newly_archived": newly_archived, "updated": updated}


def diff_niap_in_evaluation(old_pcl: Records, new_pcl: Records) -> dict[str, Any]:
    """Track entry and exit, including the destination status when known."""
    old_map, new_map = byid(old_pcl, "product_id"), byid(new_pcl, "product_id")
    def evaluating(rows):
        return {k for k, row in rows.items() if row.get("status_sort") in ("In Progress", "In Review")}

    old_ie, new_ie = evaluating(old_map), evaluating(new_map)
    added = [
        _product_transition(old_map[k], new_map[k]) if k in old_map else new_map[k]
        for k in sorted(new_ie - old_ie)
    ]
    removed = [
        _product_transition(old_map[k], new_map[k]) if k in new_map else old_map[k]
        for k in sorted(old_ie - new_ie)
    ]
    return {"added": added, "removed": removed, "current_count": len(new_ie)}


def diff_niap_news(old_news: Records, new_news: Records) -> dict[str, Any]:
    result = _diff_revision_records(old_news, new_news, lambda item: item.get("id"))
    for kind in ("added", "revised", "deactivated", "reactivated", "removed"):
        for item in result[kind]:
            item["_category"] = categorize_news(item.get("title", ""))
            item["_change_kind"] = kind
    return result

def diff_niap_events(old_events: Records, new_events: Records) -> dict[str, Any]:
    result = _diff_revision_records(old_events, new_events, lambda item: item.get("id"))
    for kind, items in result.items():
        for item in items:
            item["_change_kind"] = kind
    return result


def _policy_identity(item: dict) -> str | int | None:
    policy_number = item.get("policy_id") or item.get("policy_num")
    if policy_number in (None, ""):
        return None
    return f"{policy_number}|{'archived' if item.get('archived') else 'active'}"


def diff_niap_policies(old_policies: Records, new_policies: Records) -> dict[str, Any]:
    """Detect new, revised, archived, reactivated, and removed policies."""
    result = _diff_revision_records(old_policies, new_policies, _policy_identity)
    revised = list(result.pop("revised"))
    archived = list(result.pop("deactivated"))
    reactivated = list(result.pop("reactivated"))

    # Public policy records have no stable ID and active/archived versions can
    # share a policy number. Pair status-qualified additions/removals so a move
    # between the two lists is reported as a transition, not two unrelated
    # changes.
    def policy_num(item: dict) -> str:
        return str(item.get("policy_id") or item.get("policy_num") or "")

    removed_active = {
        policy_num(item): item for item in result["removed"]
        if not item.get("archived")
    }
    added_archived = {
        policy_num(item): item for item in result["added"]
        if item.get("archived")
    }
    for number in set(removed_active) & set(added_archived):
        archived.append(_revision(removed_active[number], added_archived[number]))
        result["removed"].remove(removed_active[number])
        result["added"].remove(added_archived[number])

    # If an older archived version already existed, the archived row is a
    # revision rather than an addition. Pair that with the disappearing active
    # row as the same archive transition.
    removed_active = {
        policy_num(item): item for item in result["removed"]
        if not item.get("archived")
    }
    revised_archived = {
        policy_num(item): item for item in revised
        if item.get("archived")
    }
    for number in set(removed_active) & set(revised_archived):
        archived.append(_revision(removed_active[number], revised_archived[number]))
        result["removed"].remove(removed_active[number])
        revised.remove(revised_archived[number])

    removed_archived = {
        policy_num(item): item for item in result["removed"]
        if item.get("archived")
    }
    added_active = {
        policy_num(item): item for item in result["added"]
        if not item.get("archived")
    }
    for number in set(removed_archived) & set(added_active):
        reactivated.append(_revision(removed_archived[number], added_active[number]))
        result["removed"].remove(removed_archived[number])
        result["added"].remove(added_active[number])

    removed_archived = {
        policy_num(item): item for item in result["removed"]
        if item.get("archived")
    }
    revised_active = {
        policy_num(item): item for item in revised
        if not item.get("archived")
    }
    for number in set(removed_archived) & set(revised_active):
        reactivated.append(_revision(removed_archived[number], revised_active[number]))
        result["removed"].remove(removed_archived[number])
        revised.remove(revised_active[number])
    for kind, items in {
        "added": result["added"],
        "revised": revised,
        "archived": archived,
        "reactivated": reactivated,
        "removed": result["removed"],
    }.items():
        for item in items:
            item["_change_kind"] = kind
    return {
        "added": result["added"],
        "revised": revised,
        "archived": archived,
        "reactivated": reactivated,
        "removed": result["removed"],
    }
# -- CC Portal diffs -----------------------------------------------------------
def diff_cc_news(old_items: Records, new_items: Records) -> dict[str, Any]:
    changes = _diff_pages_with_updates({"news": old_items}, {"news": new_items}).get("news", {})
    # News archives rotate. Leaving the visible window is not a withdrawal.
    return {"added": changes.get("added", []), "updated": changes.get("updated", [])}

def _diff_cc_portal_records(label: str, old_rows: Records, new_rows: Records) -> dict[str, Any]:
    """Track additions, revisions and removals by certificate ID.

    Rows come from the portal's embedded ppList/productList and carry a
    stable certificate "id". Snapshots taken before that parser (an empty
    list, or header-only rows from the old HTML-table scrape) have no IDs;
    the first comparison against one is a baseline, not hundreds of
    "new" records.
    """
    old_ids = {str(r.get("id")) for r in old_rows if isinstance(r, dict) and r.get("id")}
    if not old_ids:
        if any(isinstance(r, dict) and r.get("id") for r in new_rows):
            log.info("[CC Portal] %s: no prior IDs; baselining %d records without alerts.",
                     label, len(new_rows))
        return {"added": []}
    old_map, new_map = byid(old_rows, "id"), byid(new_rows, "id")
    result = {"added": [row for k, row in new_map.items() if k not in old_map]}
    removed = [row for k, row in old_map.items() if k not in new_map]
    updated = []
    for key in sorted(old_map.keys() & new_map.keys()):
        old, new = old_map[key], new_map[key]
        if old != new:
            change = _revision(old, new)
            if change["changed_fields"]:
                updated.append(change)
    if removed:
        result["removed"] = removed
    if updated:
        result["updated"] = updated
    return result


def diff_cc_pps(old_pps: Records, new_pps: Records) -> dict[str, Any]:
    return _diff_cc_portal_records("PPs", old_pps, new_pps)


def diff_cc_products(old_products: Records, new_products: Records) -> dict[str, Any]:
    return _diff_cc_portal_records("products", old_products, new_products)

# -- CCTL lab diffs ------------------------------------------------------------
def diff_cctl_labs(
    old_labs: dict[str, Records],
    new_labs: dict[str, Records],
) -> dict[str, Records]:
    result: dict[str, Records] = {}
    for lab in sorted(set(old_labs) | set(new_labs)):
        if lab.startswith("_"):
            continue
        old_ids = {i.get("id", i.get("title", "")) for i in old_labs.get(lab, [])}
        added = [
            i for i in new_labs.get(lab, [])
            if i.get("id", i.get("title", "")) not in old_ids
        ]
        if added:
            result[lab] = added
    return result
# -- Generic header diff helper ------------------------------------------------
def _diff_doc_headers(old_docs: dict, new_docs: dict) -> dict:
    """Diff two {name: header_dict} mappings using _headers_changed()."""
    result = {}
    for doc_name in set(old_docs) | set(new_docs):
        old_h = old_docs.get(doc_name, {})
        new_h = new_docs.get(doc_name, {})
        if _headers_changed(old_h, new_h):
            result[doc_name] = {
                "changed": True,
                "old_last_modified": old_h.get("last_modified", ""),
                "new_last_modified": new_h.get("last_modified", ""),
                "old_etag": old_h.get("etag", ""),
                "new_etag": new_h.get("etag", ""),
                "old_content_length":old_h.get("content_length", ""),
                "new_content_length":new_h.get("content_length", ""),
                "old_partial_hash": old_h.get("partial_hash", ""),
                "new_partial_hash": new_h.get("partial_hash", ""),
                "url": new_h.get("url", old_h.get("url", "")),
            }
    return result

def _diff_selection_links(old_links: dict, new_links: dict, old_docs=None, new_docs=None) -> dict:
    """Diff two {category_heading: full_href} dicts.

    Compare verified content when available. Ignore cache-token rotation
    for identical PDFs and retain the URL comparison for legacy snapshots.
    """
    result: dict = {}
    all_headings = set(old_links) | set(new_links)
    for heading in all_headings:
        old_href = old_links.get(heading, "")
        new_href = new_links.get(heading, "")
        old_doc = (old_docs or {}).get(heading, {})
        new_doc = (new_docs or {}).get(heading, {})
        old_hash = old_doc.get("sha256") if old_doc.get("url", old_href) == old_href else None
        new_hash = new_doc.get("sha256") if new_doc.get("url", new_href) == new_href else None
        if old_hash and new_hash:
            changed = old_hash != new_hash
        elif new_hash:
            # First content check. A replacement file is meaningful even when
            # no prior hash exists, but a rotated cache token alone isn't.
            changed = selection_path(old_href) != selection_path(new_href)
        else:
            changed = old_href != new_href
        if changed:
            result[heading] = {
                "changed": True,
                "old_href": old_href,
                "new_href": new_href,
            }
            if old_hash and new_hash:
                result[heading]["hash_changed"] = True
    return result


# -- Generic page text diff helper ---------------------------------------------
def _page_url(item, page_key):
    """Resolve legacy relative CC Portal links before matching a new absolute URL."""
    href = item.get("href") or item.get("link") or ""
    if not href or href.startswith("#"):
        return ""
    path = {"news": "news/", "communities": "communities/", "publications": "cc/"}.get(page_key, "")
    return urljoin("https://www.commoncriteriaportal.org/" + path, href)


def _diff_pages_with_updates(old_pages: dict, new_pages: dict, *, match_url=True) -> dict:
    """Match a unique link, then unchanged text, then a unique text prefix.

    Many navigation links repeat. A shared URL must never collapse unrelated
    items, and only hashes present in both snapshots are comparable.
    """
    result = {}
    for page_key in sorted(set(old_pages) | set(new_pages)):
        old = {i: r for i, r in enumerate(old_pages.get(page_key, [])) if r.get("text")}
        new = {i: r for i, r in enumerate(new_pages.get(page_key, [])) if r.get("text")}
        updated = []
        def page_url(record):
            return _page_url(record, page_key)

        identities = [lambda r: r["text"], lambda r: r["text"][:120]]
        if match_url:
            identities.insert(0, page_url)
        for identity in identities:
            old_ids = Counter(identity(item) for item in old.values())
            new_ids = Counter(identity(item) for item in new.values())
            unique = {identity(item): i for i, item in old.items() if old_ids[identity(item)] == 1}
            for i, item in list(new.items()):
                key = identity(item)
                if not key or key not in unique or new_ids[key] != 1:
                    continue
                before = old.pop(unique[key])
                new.pop(i)
                old_hash = before.get("content_sha256") or ""
                new_hash = item.get("content_sha256") or ""
                if (before["text"] != item["text"] or page_url(before) != page_url(item)
                        or (old_hash and new_hash and old_hash != new_hash)):
                    changed = _revision(before, item)
                    changed["_old_text"] = before["text"]
                    changed["_old_content_sha256"] = old_hash
                    updated.append(changed)
        # Cancel identical repeats one for one instead of dropping them all.
        repeats = {}
        for i, item in old.items():
            repeats.setdefault((page_url(item), item["text"]), []).append(i)
        for i, item in list(new.items()):
            matches = repeats.get((page_url(item), item["text"]))
            if matches:
                old.pop(matches.pop())
                new.pop(i)
        if old or new or updated:
            result[page_key] = {"added": list(new.values()), "removed": list(old.values())}
            if updated:
                result[page_key]["updated"] = updated
    return result


def _diff_pages(old_pages: dict, new_pages: dict) -> dict:
    """Also support consumers of the original page-diff helper."""
    return _diff_pages_with_updates(old_pages, new_pages)


def _diff_named_documents(old_docs: dict, new_docs: dict) -> dict:
    """Diff stable-name document mappings with rollout-safe hash comparison."""
    old_keys = set(old_docs)
    new_keys = set(new_docs)
    added = [{"key": key, **new_docs[key]} for key in new_keys - old_keys]
    removed = [{"key": key, **old_docs[key]} for key in old_keys - new_keys]
    updated = []
    for key in old_keys & new_keys:
        old_item = old_docs[key]
        new_item = new_docs[key]
        old_hash = old_item.get("sha256") or ""
        new_hash = new_item.get("sha256") or ""
        hash_changed = bool(old_hash and new_hash and old_hash != new_hash)
        url_changed = bool(
            old_item.get("url") and new_item.get("url")
            and old_item.get("url") != new_item.get("url")
        )
        if hash_changed or (url_changed and not (old_hash and new_hash)):
            updated.append({
                "key": key,
                **_revision(old_item, new_item, ("url", "sha256")),
                "old_url": old_item.get("url", ""),
                "old_sha256": old_hash,
                "hash_changed": hash_changed,
                "url_changed": url_changed,
            })
    return {"added": added, "removed": removed, "updated": updated}


# -- CSfC Components List diff helper (keyed by stable link, not text prefix) ------------
def _csfc_apl_groups(items: list) -> dict:
    """Group by NIAP product and role, retaining all models in each group."""
    groups = {}
    for item in items:
        link = component_link_key(item)
        role = " ".join((item.get("type") or "").split()).casefold()
        key = (link or "text:" + (item.get("text") or "")[:80], role)
        groups.setdefault(key, []).append(item)
    return groups


def _component_model(item: dict) -> str:
    # NSA sometimes adds or removes this explanatory suffix on an existing model.
    name = " ".join((item.get("name") or "").split()).casefold()
    return re.sub(r",? as detailed in vid [0-9]+(?:\.[0-9]+)?\.?$", "", name)


def _component_revision(old, current):
    # A route change alone is neither a removal nor a substantive edit.
    fields = sorted((old.keys() | current.keys()) - {"href", "link", "changed_fields", "old_values"})
    changed = _revision(old, current, fields)
    changed["_old_text"] = old.get("text") or ""
    return changed


def _diff_csfc_apl(old_items: list, new_items: list) -> dict:
    """Pair exact rows first so that sorting and removing a sibling cannot
    change the identity of a model sharing the same NIAP product and role."""
    old_groups = _csfc_apl_groups(old_items)
    new_groups = _csfc_apl_groups(new_items)
    added, removed, updated = [], [], []
    for key in sorted(set(old_groups) | set(new_groups)):
        before, after = old_groups.get(key, []), new_groups.get(key, [])
        for fields in (("text",), ("name", "version"), ("name",), ()):
            for old in before[:]:
                if not after:
                    break
                if fields == ("text",) and not old.get("text"):
                    continue
                if not fields:
                    if len(before) != 1 or len(after) != 1:
                        break
                    # The last two unmatched siblings may be different models
                    # covered by a shared certificate. Do not invent a rename.
                    if (old.get("name") and after[0].get("name")
                            and _component_model(old) != _component_model(after[0])):
                        continue
                targets = [row for row in after if all(row.get(f) == old.get(f) for f in fields)]
                if not targets:
                    continue
                if fields and fields != ("text",):
                    if not old.get("name") or len(targets) != 1:
                        continue
                    if sum(all(row.get(f) == old.get(f) for f in fields) for row in before) != 1:
                        continue
                current = targets[0]
                before.remove(old)
                after.remove(current)
                # Older rows lack some derived fields even for identical text.
                if old.get("text") != current.get("text") or any(
                    f in old and f in current and old[f] != current[f] for f in ("name", "version", "vendor")
                ):
                    updated.append(_component_revision(old, current))
        added.extend(after)
        removed.extend(before)

    # A renamed role heading (NSA changed "Certification Authority" to
    # "Certificate Authority" on 2026-11-11) changes the key of every row
    # under it. Only consider vanished and newly introduced headings here.
    # Moving a model between two existing roles changes both listings.
    old_roles = {item.get("type") for item in old_items}
    new_roles = {item.get("type") for item in new_items}

    def _identity(item: dict) -> tuple:
        return (component_link_key(item), _component_model(item), item.get("version") or "")

    unmatched_added = list(added)
    still_removed = []
    for old_item in removed:
        identity = _identity(old_item)
        match = None
        if identity[0] and identity[1] and old_item.get("type") not in new_roles:
            match = next((a for a in unmatched_added
                          if a.get("type") not in old_roles and _identity(a) == identity), None)
        if match is None:
            still_removed.append(old_item)
            continue
        unmatched_added.remove(match)
        updated.append(_component_revision(old_item, match))

    return {"added": unmatched_added, "removed": still_removed, "updated": updated}

# -- Generic feed diff helper ---------------------------------------------------
def _diff_feeds(old_feeds: dict, new_feeds: dict, categorize: bool = False) -> dict:
    """Diff two {feed_name: [items]} dicts by id/title/link key."""
    result = {}
    for feed_name in set(old_feeds) | set(new_feeds):
        old_items = old_feeds.get(feed_name, [])
        new_items = new_feeds.get(feed_name, [])
        old_ids = {
            i.get("id", i.get("title", i.get("link", "")))
            for i in old_items
        }
        added = [
            i for i in new_items
            if i.get("id", i.get("title", i.get("link", ""))) not in old_ids
        ]
        if categorize:
            for item in added:
                item.setdefault("_category", categorize_news(item.get("title", "")))
        if added:
            result[feed_name] = added
    return result
def _nato_key(record: dict) -> str:
  """Identify a NATO NIAPCL product by its normalized name.

  The automated scrape (until July 2026) stored a product link; manual
  captures pasted from the search results have only the name. Keying on
  the link first made the same product look different depending on which
  path recorded it, so 30 stored listings would have re-announced as new
  Cisco listings on the next manual capture. Names on NIAPCL include the
  software version, so a new name is a new listing.
  """
  name = " ".join(str(record.get("name") or "").split()).casefold()
  if name:
    return name
  return _record_key(record, url_field="link", text_field="raw_text")


def _match_nato_products(old_items: list, new_items: list) -> tuple[list, list]:
  """Return (added, removed): products match on link or on normalized name.

  Link matching keeps a reworded row with an unchanged link from looking
  new; name matching lets a pasted capture (no links) recognize products
  the old scrape recorded with links.
  """
  def link(p: dict) -> str:
    return str(p.get("link") or "").strip().casefold()

  old_links = {link(p) for p in old_items if link(p)}
  new_links = {link(p) for p in new_items if link(p)}
  old_names = {_nato_key(p) for p in old_items}
  new_names = {_nato_key(p) for p in new_items}
  added = [p for p in new_items
           if not (link(p) and link(p) in old_links) and _nato_key(p) not in old_names]
  removed = [p for p in old_items
             if not (link(p) and link(p) in new_links) and _nato_key(p) not in new_names]
  return added, removed


_NATO_MODEL_RE = re.compile(r"[a-z]*\d{3,}[a-z]*")
_NATO_VERSION_RE = re.compile(r"\d+(?:\.\d+)+[a-z]?\b")


def _nato_models_and_versions(product: dict) -> tuple[frozenset, frozenset]:
  """Return the model numbers and software versions in a listing name."""
  name = _nato_key(product)
  versions = frozenset(_NATO_VERSION_RE.findall(name))
  # "C8000" and "8000" are the same model; NIAPCL uses both spellings.
  models = frozenset(
      re.sub(r"^c(?=\d)", "", model)
      for model in _NATO_MODEL_RE.findall(_NATO_VERSION_RE.sub(" ", name))
  )
  return models, versions


def _split_nato_renames(added: list, removed: list) -> tuple[list, list, list]:
  """Pull likely renames out of (added, removed).

  Without links, a reworded listing shows up as one removal plus one
  addition. Pair them when the model numbers are the same and the new name
  still carries every software version of the old one. A listing whose
  version changed outright stays new. Ambiguous pairings are left alone.

  Returns (added, removed, renamed), renamed being {"old", "new"} dicts.
  """
  def is_rename(old: dict, new: dict) -> bool:
    old_models, old_versions = _nato_models_and_versions(old)
    new_models, new_versions = _nato_models_and_versions(new)
    return bool(old_models and old_versions
                and old_models == new_models and old_versions <= new_versions)

  pairs = [(o, n) for o, old in enumerate(removed)
           for n, new in enumerate(added) if is_rename(old, new)]
  pairs = [(o, n) for o, n in pairs
           if sum(p[0] == o for p in pairs) == 1 and sum(p[1] == n for p in pairs) == 1]
  old_used = {o for o, _ in pairs}
  new_used = {n for _, n in pairs}
  return (
      [p for n, p in enumerate(added) if n not in new_used],
      [p for o, p in enumerate(removed) if o not in old_used],
      [{"old": removed[o], "new": added[n]} for o, n in pairs],
  )


def _diff_nato_pages(old_pages: dict, new_pages: dict) -> dict:
  """Diff two NATO {page_key: [product_records]} dicts.

  NATO product records use link/raw_text (not the generic 'text' field
  _diff_pages() expects), so keying on 'text' matches nothing and every
  retained product re-appears as "new" every run regardless of real
  change. Key the same way the Cisco-specific diff below already does.
  """
  result = {}
  for page_key in set(old_pages) | set(new_pages):
    old_items = old_pages.get(page_key, [])
    new_items = new_pages.get(page_key, [])
    added, removed, _ = _split_nato_renames(
        *_match_nato_products(old_items, new_items))
    if added or removed:
      result[page_key] = {"added": added, "removed": removed}
  return result

# -- NATO NIAPCL diff ---------------------------------------------------------
def diff_nato(old_nato: Snapshot, new_nato: Snapshot) -> Snapshot:
    """Diff two NATO NIAPCL snapshots."""
    old_pages = old_nato.get("pages", {})
    new_pages = new_nato.get("pages", {})

    pages = _diff_nato_pages(old_pages, new_pages)

    # Diff Cisco products specifically: link or normalized name (see
    # _match_nato_products).
    old_list = old_nato.get("cisco_products", [])
    new_list = new_nato.get("cisco_products", [])
    cisco_added, cisco_removed = _match_nato_products(old_list, new_list)

    # Counted before renames are split out, so a mass reword still registers.
    baseline_reset = _is_baseline_reset(
        len(old_list), len(cisco_added), len(new_list),
    )
    cisco_added, cisco_removed, cisco_renamed = _split_nato_renames(
        cisco_added, cisco_removed)
    previous_links = {p["link"].strip().casefold(): p for p in old_list if p.get("link")}
    for current in new_list:
        prior = previous_links.get((current.get("link") or "").strip().casefold())
        if prior and _nato_key(prior) != _nato_key(current):
            cisco_renamed.append({"old": prior, "new": current})
    # A name can retain an older version and add another release. Show
    # this as an update, including changes to products with a stable link.
    cisco_updated, renamed = [], []
    for pair in cisco_renamed:
        old, new = pair["old"], pair["new"]
        old_versions = _nato_models_and_versions(old)[1]
        new_versions = _nato_models_and_versions(new)[1]
        if old_versions != new_versions:
            cisco_updated.append(_revision(old, new, ("name",)))
        else:
            renamed.append(pair)
    cisco_renamed = renamed
    if baseline_reset:
        log.warning(
            "[NATO Diff] %d of %d Cisco products re-detected as new — "
            "treating as baseline reset; notifications suppressed.",
            len(cisco_added), len(new_list),
        )

    page_changes = sum(len(v.get("added", [])) for v in pages.values())
    log.info("[NATO Diff] page-items-added:%d cisco-added:%d cisco-removed:%d "
             "cisco-renamed:%d cisco-updated:%d baseline-reset:%s",
             page_changes, len(cisco_added), len(cisco_removed),
             len(cisco_renamed), len(cisco_updated), baseline_reset)
    return {
        "pages": pages,
        "cisco_added": cisco_added,
        "cisco_removed": cisco_removed,
        "cisco_renamed": cisco_renamed,
        "cisco_updated": cisco_updated,
        "baseline_reset": baseline_reset,
    }

# -- EUCC / ENISA diff --------------------------------------------------------
def _record_key(record: dict, *, url_field: str, text_field: str) -> str:
    """Stable identity for a scraped record: URL when present, else text prefix.

    Display text embeds dates and descriptions, so keying on it re-detects the
    entire list whenever the source reformats (ENISA's card-title change on
    2026-07-09 made 45 old certificates look 'new'). The record's own URL is
    stable across cosmetic changes; text is kept only as a fallback for
    records the parser couldn't find a link for.
    """
    return (record.get(url_field) or "").strip() or record.get(text_field, "")[:80]


def _eucc_metadata_key(record: dict) -> str | None:
    """Return metadata identity for an EUCC certificate when available.

    ENISA has migrated certificate detail URLs while retaining the same
    product metadata and certification date.  A URL-only key turns that
    migration into a false removal/addition pair and can fire a duplicate
    Cisco celebration.  Product name + certificate date identifies the
    certificate across that URL churn. Records without both fields return
    ``None`` and are reconciled by URL/text identity instead.
    """
    product_name = re.sub(r"\s+", " ", str(record.get("name") or "").strip()).casefold()
    cert_date = re.sub(r"\s+", " ", str(record.get("cert_date") or "").strip()).casefold()
    if product_name and cert_date:
        return f"metadata:{product_name}|{cert_date}"
    return None


def _diff_eucc_certificates(
    old_records: Records,
    new_records: Records,
    updates: list | None = None,
) -> tuple[list[dict], list[dict]]:
    """Return EUCC additions/removals with URL and metadata reconciliation.

    Exact URLs are matched first to preserve the existing revision behavior.
    Only records left unmatched are paired by product name + certificate date,
    which handles detail-URL migrations without hiding genuine new dates.
    """
    unmatched_old = set(range(len(old_records)))
    unmatched_new = set(range(len(new_records)))
    new_by_url: dict[str, list[int]] = {}
    for index, record in enumerate(new_records):
        url = (record.get("href") or record.get("text") or "").strip()
        if url:
            new_by_url.setdefault(url, []).append(index)

    # Preserve URL identity wherever it still exists.
    for old_index, record in enumerate(old_records):
        url = (record.get("href") or record.get("text") or "").strip()
        if not url:
            continue
        for new_index in new_by_url.get(url, []):
            if new_index in unmatched_new:
                unmatched_old.discard(old_index)
                unmatched_new.discard(new_index)
                if updates is not None:
                    updated = _revision(record, new_records[new_index],
                                        ("name", "cert_date", "description", "text"))
                    if updated["changed_fields"]:
                        updates.append(updated)
                break

    old_by_metadata: dict[str, list[int]] = {}
    new_by_metadata: dict[str, list[int]] = {}
    for index in unmatched_old:
        key = _eucc_metadata_key(old_records[index])
        if key:
            old_by_metadata.setdefault(key, []).append(index)
    for index in unmatched_new:
        key = _eucc_metadata_key(new_records[index])
        if key:
            new_by_metadata.setdefault(key, []).append(index)

    # Reconcile only unmatched records so an exact URL match always wins.
    for key in old_by_metadata.keys() & new_by_metadata.keys():
        for old_index, new_index in zip(old_by_metadata[key], new_by_metadata[key]):
            unmatched_old.discard(old_index)
            unmatched_new.discard(new_index)

    added = [copy.deepcopy(new_records[index]) for index in sorted(unmatched_new)]
    removed = [copy.deepcopy(old_records[index]) for index in sorted(unmatched_old)]
    return added, removed


def _is_baseline_reset(old_count: int, added_count: int, new_count: int,
                       min_items: int = 5, frac: float = 0.8) -> bool:
    """True when a diff looks like a re-keying/format change, not real news.

    Heuristic: a previously non-trivial list where most of today's items
    register as 'new' means the source (or our keying) changed shape — a new
    baseline. Callers keep the diff data for the dashboard but suppress
    notifications.
    """
    return (
        old_count >= min_items
        and added_count >= min_items
        and new_count > 0
        and added_count >= frac * new_count
    )


def diff_eucc(old_eucc: Snapshot, new_eucc: Snapshot) -> Snapshot:
    """Diff two EUCC / ENISA snapshots."""
    old_pages = old_eucc.get("pages", {})
    new_pages = new_eucc.get("pages", {})

    pages = _diff_pages(
        {k: v for k, v in old_pages.items() if k != "certificates"},
        {k: v for k, v in new_pages.items() if k != "certificates"},
    )
    updates = []
    added, removed = _diff_eucc_certificates(
        old_pages.get("certificates", []), new_pages.get("certificates", []), updates,
    )
    if added or removed or updates:
        pages["certificates"] = {"added": added, "removed": removed, "updated": updates}

    # Diff Cisco-specific certificates by URL first, then product metadata/date
    # so ENISA URL migrations do not look like new certifications.
    cisco_added, cisco_removed = _diff_eucc_certificates(
        old_eucc.get("cisco_certs", []),
        new_eucc.get("cisco_certs", []),
    )

    # Baseline detection: if most of the certificates page re-registered as
    # new, this is a format change / re-key, not a wave of certifications.
    old_cert_page = old_pages.get("certificates", [])
    new_cert_page = new_pages.get("certificates", [])
    cert_page_added = len(pages.get("certificates", {}).get("added", []))
    baseline_reset = _is_baseline_reset(
        len(old_cert_page), cert_page_added, len(new_cert_page),
    )
    if baseline_reset:
        log.warning(
            "[EUCC Diff] %d of %d certificate-page items re-detected as new — "
            "treating as baseline reset; notifications suppressed.",
            cert_page_added, len(new_cert_page),
        )

    # Rollout of full pagination: older snapshots hold only page 1 (the
    # newest 50 certificates), so the first full read would report ~90 old
    # certificates, including Cisco's, as new. Treat it as a baseline.
    if new_eucc.get("certificates_all_pages") and not old_eucc.get("certificates_all_pages"):
        log.warning(
            "[EUCC Diff] First full multi-page certificate read (%d certificates) — "
            "baselining; no certificate changes reported.", len(new_cert_page),
        )
        pages.pop("certificates", None)
        cisco_added, cisco_removed = [], []
        baseline_reset = True
        cert_page_added = 0

    req_changes = len(pages.get("requirements", {}).get("added", []))
    log.info("[EUCC Diff] req-changes:%d cert-additions:%d cisco-added:%d baseline-reset:%s",
             req_changes, cert_page_added, len(cisco_added), baseline_reset)
    return {
        "pages": pages,
        "cisco_added": cisco_added,
        "cisco_removed": cisco_removed,
        "baseline_reset": baseline_reset,
    }
# -- ND-iTC diff ---------------------------------------------------------------
_EMPTY_ND_ITC_DIFF: dict = {
    "nit_rfis": {"added": [], "status_changes": [], "revised": [],
                 "newly_archived": []},
    "awl": {"added": [], "removed": [], "version_changes": [],
            "list_updates": []},
    "baseline_reset": False,
    "collection_failure": False,
}


def diff_nd_itc(old_nd: Snapshot, new_nd: Snapshot) -> Snapshot:
    """Diff two ND-iTC snapshots: NIT RFIs and Allowed-With lists.

    The ND-iTC's Technical Decisions are called NIT RFIs throughout to
    distinguish them from NIAP TDs. First sight of the source (no prior
    nd_itc data in the old snapshot) establishes a baseline silently —
    30 existing RFIs must not fire 30 "new RFI" notifications.
    """
    import copy as _copy
    empty = _copy.deepcopy(_EMPTY_ND_ITC_DIFF)

    old_has_data = bool(old_nd.get("nit_rfis") or old_nd.get("awl_entries"))
    new_has_data = bool(new_nd.get("nit_rfis") or new_nd.get("awl_entries"))
    if not old_has_data:
        if new_has_data:
            log.info("[ND-iTC Diff] No prior ND-iTC data — baseline established, "
                     "no changes reported.")
        return empty
    if not new_has_data:
        # Fetch/parse failure — do not report the whole list as removed.
        log.warning("[ND-iTC Diff] Collection returned no data but prior data "
                    "exists — treating as collection failure.")
        empty["collection_failure"] = True
        return empty

    old_rfis = byid(old_nd.get("nit_rfis", []), "rfi_id")
    new_rfis = byid(new_nd.get("nit_rfis", []), "rfi_id")
    rfis_added = [new_rfis[k] for k in set(new_rfis) - set(old_rfis)]
    status_changes = []
    revised = []
    for rid in set(old_rfis) & set(new_rfis):
        o, n = old_rfis[rid], new_rfis[rid]
        if (o.get("status") or "") != (n.get("status") or ""):
            status_changes.append({
                **_revision(o, n),
                "old_status": o.get("status", ""),
                "new_status": n.get("status", ""),
            })
        elif any((o.get(f) or "") != (n.get(f) or "")
                 for f in ("title", "href", "reference", "impact",
                           "publication_date")):
            revised.append(_revision(o, n))

    # Active → archived transitions
    old_arch_ids = set(byid(old_nd.get("nit_rfis_archived", []), "rfi_id"))
    new_arch = byid(new_nd.get("nit_rfis_archived", []), "rfi_id")
    newly_archived = [
        _revision(old_rfis[k], new_arch[k]) for k in set(new_arch) - old_arch_ids if k in old_rfis
    ]

    # Allowed-With entries keyed by list|section|object id; the tracked
    # value is the object version.
    def _awl_key(e: dict) -> str:
        return f"{e.get('list', '')}|{e.get('section', '')}|{e.get('object_id', '')}"

    old_awl = {_awl_key(e): e for e in old_nd.get("awl_entries", [])}
    new_awl = {_awl_key(e): e for e in new_nd.get("awl_entries", [])}
    awl_added = [new_awl[k] for k in set(new_awl) - set(old_awl)]
    awl_removed = [old_awl[k] for k in set(old_awl) - set(new_awl)]
    awl_version_changes = [
        {**_revision(old_awl[k], new_awl[k]),
         "old_version": old_awl[k].get("object_version", ""),
         "new_version": new_awl[k].get("object_version", "")}
        for k in set(old_awl) & set(new_awl)
        if (old_awl[k].get("object_version") or "")
        != (new_awl[k].get("object_version") or "")
    ]

    # Allowed-With list document version bumps (e.g. 4.0r1 → 4.0r2)
    old_meta = {m.get("list"): m for m in old_nd.get("awl_meta", [])}
    awl_list_updates = [
        {**_revision(old_meta[m["list"]], m), "old_awl_version": old_meta[m["list"]].get("awl_version", "")}
        for m in new_nd.get("awl_meta", [])
        if m.get("list") in old_meta
        and (m.get("awl_version") or "")
        != (old_meta[m["list"]].get("awl_version") or "")
    ]

    baseline_reset = (
        _is_baseline_reset(len(old_rfis), len(rfis_added), len(new_rfis))
        or _is_baseline_reset(len(old_awl), len(awl_added), len(new_awl))
    )
    if baseline_reset:
        log.warning("[ND-iTC Diff] Mass re-detection — treating as baseline "
                    "reset; notifications suppressed.")

    log.info("[ND-iTC Diff] rfis-added:%d status-changes:%d revised:%d "
             "archived:%d awl-added:%d awl-removed:%d awl-version-changes:%d "
             "awl-list-updates:%d baseline-reset:%s",
             len(rfis_added), len(status_changes), len(revised),
             len(newly_archived), len(awl_added), len(awl_removed),
             len(awl_version_changes), len(awl_list_updates), baseline_reset)
    return {
        "nit_rfis": {
            "added": rfis_added,
            "status_changes": status_changes,
            "revised": revised,
            "newly_archived": newly_archived,
        },
        "awl": {
            "added": awl_added,
            "removed": awl_removed,
            "version_changes": awl_version_changes,
            "list_updates": awl_list_updates,
        },
        "baseline_reset": baseline_reset,
        "collection_failure": False,
    }


# -- IETF CNSA and IEEE PQC diffs ---------------------------------------------
def diff_ietf_cnsa(old_ietf: Snapshot, new_ietf: Snapshot) -> Snapshot:
    old_map = byid(old_ietf.get("documents", []), "name")
    new_map = byid(new_ietf.get("documents", []), "name")
    old_names = set(old_map)
    new_names = set(new_map)
    added = [copy.deepcopy(new_map[name]) for name in new_names - old_names]
    removed = [copy.deepcopy(old_map[name]) for name in old_names - new_names]
    updated = []
    rfc9846_adoption = []
    metadata_fields = (
        "revision", "expires", "rfc_number",
        "workflow_state", "states", "relations", "cnsa_markers",
    )
    for name in old_names & new_names:
        old_item = old_map[name]
        new_item = new_map[name]
        changed_fields = [
            field for field in metadata_fields
            if old_item.get(field) != new_item.get(field)
        ]
        old_hash = old_item.get("content_sha256") or ""
        new_hash = new_item.get("content_sha256") or ""
        if old_hash and new_hash and old_hash != new_hash:
            changed_fields.append("content_sha256")
        for field in ("references_rfc8446", "references_rfc9846"):
            if field in old_item and field in new_item and old_item[field] != new_item[field]:
                changed_fields.append(field)
        if changed_fields:
            updated.append({
                **_revision(old_item, new_item, changed_fields),
                "old_revision": old_item.get("revision", ""),
                "old_workflow_state": old_item.get("workflow_state", ""),
                "old_expires": old_item.get("expires", ""),
                "old_content_sha256": old_hash,
            })
        if (
            name == "draft-becker-cnsa2-tls-profile"
            and old_item.get("references_rfc9846") is False
            and new_item.get("references_rfc9846") is True
        ):
            rfc9846_adoption.append({
                **copy.deepcopy(new_item),
                "replaced_rfc8446": (
                    old_item.get("references_rfc8446") is True
                    and new_item.get("references_rfc8446") is False
                ),
            })
    return {
        "added": added,
        "removed": removed,
        "updated": updated,
        "rfc9846_adoption": rfc9846_adoption,
    }


def diff_ieee_pqc(old_ieee: Snapshot, new_ieee: Snapshot) -> Snapshot:
    old_map = byid(old_ieee.get("projects", []), "project")
    new_map = byid(new_ieee.get("projects", []), "project")
    old_names = set(old_map)
    new_names = set(new_map)
    added = [copy.deepcopy(new_map[name]) for name in new_names - old_names]
    removed = [copy.deepcopy(old_map[name]) for name in old_names - new_names]
    updated = []
    for name in old_names & new_names:
        old_item = old_map[name]
        new_item = new_map[name]
        changed_fields = []
        for field in ("draft", "dates", "status_text"):
            if old_item.get(field) != new_item.get(field):
                changed_fields.append(field)
        for field in ("timeline_sha256", "status_sha256"):
            old_hash = old_item.get(field) or ""
            new_hash = new_item.get(field) or ""
            if old_hash and new_hash and old_hash != new_hash and field not in changed_fields:
                changed_fields.append(field)
        if changed_fields:
            updated.append({
                **_revision(old_item, new_item, changed_fields),
                "old_draft": old_item.get("draft", ""),
                "old_status_text": old_item.get("status_text", ""),
            })
    return {"added": added, "removed": removed, "updated": updated}


# -- Master diff ---------------------------------------------------------------
def compute_diff(old_snapshot: Snapshot, new_snapshot: Snapshot) -> Snapshot:
    """Compare two full snapshots, scan for keyword alerts, return diff."""
    check_schema_compat(old_snapshot, new_snapshot)

    old_n = old_snapshot.get("niap", {})
    new_n = new_snapshot.get("niap", {})
    old_c = old_snapshot.get("cc_portal", {})
    new_c = new_snapshot.get("cc_portal", {})
    old_l = old_snapshot.get("cctl_labs", {})
    new_l = new_snapshot.get("cctl_labs", {})
    old_cs = old_snapshot.get("csfc", {})
    new_cs = new_snapshot.get("csfc", {})
    old_cc = old_snapshot.get("cc_crypto", {})
    new_cc = new_snapshot.get("cc_crypto", {})
    old_na = old_snapshot.get("nato", {})
    new_na = new_snapshot.get("nato", {})
    old_eu = old_snapshot.get("eucc", {})
    new_eu = new_snapshot.get("eucc", {})

    diff: Snapshot = {
        "period_start": old_snapshot.get("collected_at", ""),
        "period_end": new_snapshot.get("collected_at", ""),
        "niap": {
            "pps": diff_niap_pps(old_n.get("pps", []), new_n.get("pps", [])),
            "tds": diff_niap_tds(old_n.get("tds", []), new_n.get("tds", [])),
            "cisco_ndcpp": diff_niap_pcl_cisco(old_n.get("pcl", []), new_n.get("pcl", [])),
            "pcl_all": diff_niap_pcl_all(old_n.get("pcl", []), new_n.get("pcl", [])),
            "in_evaluation": diff_niap_in_evaluation(old_n.get("pcl", []), new_n.get("pcl", [])),
            "news": diff_niap_news(old_n.get("news", []), new_n.get("news", [])),
            "events": diff_niap_events(old_n.get("events", []), new_n.get("events", [])),
            "policies": diff_niap_policies(old_n.get("policies", []), new_n.get("policies", [])),
        },
        "cc_portal": {
            "news": diff_cc_news(old_c.get("news", []), new_c.get("news", [])),
            "pps": diff_cc_pps(old_c.get("pps", []), new_c.get("pps", [])),
            "products": diff_cc_products(old_c.get("products", []), new_c.get("products", [])),
        },
        "cctl_labs": diff_cctl_labs(old_l, new_l),
        "csfc": diff_csfc(old_cs, new_cs),
        "cc_crypto": diff_cc_crypto(old_cc, new_cc),
        "nato": diff_nato(old_na, new_na),
        "eucc": diff_eucc(old_eu, new_eu),
        "nd_itc": diff_nd_itc(old_snapshot.get("nd_itc", {}),
                              new_snapshot.get("nd_itc", {})),
        "ietf_cnsa": diff_ietf_cnsa(
            old_snapshot.get("ietf_cnsa", {}), new_snapshot.get("ietf_cnsa", {})
        ),
        "ieee_pqc": diff_ieee_pqc(
            old_snapshot.get("ieee_pqc", {}), new_snapshot.get("ieee_pqc", {})
        ),
        "source_health": new_snapshot.get("source_health", {}),
    }

    diff["alerts"] = flag_alerts(diff)

    td_new = len(diff["niap"]["tds"]["added"])
    pp_new = len(diff["niap"]["pps"]["added"])
    alerts = len(diff["alerts"])
    log.info("[Diff] PPs new:%d TDs new:%d alerts:%d", pp_new, td_new, alerts)
    return diff
# -- Weekly merge --------------------------------------------------------------
def merge_weekly_diffs(diffs: list[Snapshot]) -> Snapshot:
    """Merge every change bucket, including keys introduced partway through a week.

    Event arrays preserve distinct revisions. Health and counts reflect the latest
    observed value. Baseline resets must not become weekly notifications.
    """
    if not diffs:
        return {}

    weekly = {}
    # Ensure all top-level domain keys exist on weekly -- fix #23: added nato, eucc
    for domain_key, default in [
        ("niap", {"pps": {"added":[], "removed":[], "sunset_changes":[], "status_changes":[],
                            "revised":[], "content_changes":[]},
                  "tds": {"added": [], "removed": [], "revised": [], "newly_archived": []},
                  "pcl_all": {"added": [], "removed": [], "newly_archived": [], "updated": []},
                  "in_evaluation": {"added": [], "removed": []},
                  "cisco_ndcpp": {"added":[], "removed":[], "newly_archived":[]},
                  "news": {"added":[], "revised":[], "deactivated":[], "reactivated":[], "removed":[]},
                  "events": {"added":[], "revised":[], "deactivated":[], "reactivated":[], "removed":[]},
                  "policies": {"added":[], "revised":[], "archived":[], "reactivated":[], "removed":[]}}),
        ("cc_portal", {"news": {"added":[]}, "pps": {"added":[]}, "products": {"added":[]}}),
        ("cctl_labs", {}),
        ("csfc", {"feeds": {}, "pages": {}, "selection_links": {},
                  "documents": {"added": [], "removed": [], "updated": []}}),
        ("cc_crypto", {"pages": {}}),
        ("nato", {"pages": {}, "cisco_added": [], "cisco_removed": []}),  # fix #23
        ("eucc", {"pages": {}, "cisco_added": [], "cisco_removed": []}),  # fix #23
        ("nd_itc", copy.deepcopy(_EMPTY_ND_ITC_DIFF)),
        ("ietf_cnsa", {"added": [], "removed": [], "updated": [], "rfc9846_adoption": []}),
        ("ieee_pqc", {"added": [], "removed": [], "updated": []}),
        ("alerts", []),
    ]:
        if domain_key not in weekly:
            weekly[domain_key] = default
    seen = {}

    def merge(target, incoming, path=()):
        for key, value in incoming.items():
            field = path + (key,)
            if key == "period_start" and key in target:
                continue
            if key == "source_health":
                target[key] = copy.deepcopy(value)
            elif path == ("csfc", "selection_links"):
                first = target.get(key, {}).get("old_href", value.get("old_href", ""))
                target[key] = {**copy.deepcopy(value), "old_href": first}
            elif isinstance(value, list):
                records = target.setdefault(key, [])
                fingerprints = seen.setdefault(field, set())
                for record in value:
                    identity = record
                    if key == "alerts" and isinstance(record, dict):
                        identity = {**record, "matched_keywords": sorted(record.get("matched_keywords") or [])}
                    fingerprint = json.dumps(identity, sort_keys=True, default=str, separators=(",", ":"))
                    if fingerprint not in fingerprints:
                        records.append(copy.deepcopy(record))
                        fingerprints.add(fingerprint)
            elif isinstance(value, dict):
                if field in (("nato",), ("nd_itc",), ("eucc",)) and (
                    value.get("baseline_reset") or value.get("collection_failure")
                ):
                    # Certificate baseline resets do not affect EUCC requirements.
                    if key == "eucc":
                        pages = {k: v for k, v in value.get("pages", {}).items() if k != "certificates"}
                        merge(target[key], {"pages": pages}, field)
                    continue
                merge(target.setdefault(key, {}), value, field)
            else:
                target[key] = value

    for daily in diffs:
        merge(weekly, daily)
    return weekly
# -- CSfC diff -----------------------------------------------------------------
def diff_csfc(old_csfc: Snapshot, new_csfc: Snapshot) -> Snapshot:
    """Diff two CSfC snapshots."""
    old_pages = old_csfc.get("pages", {})
    new_pages = new_csfc.get("pages", {})
    non_apl_old = {k: v for k, v in old_pages.items() if k not in ("apl", "schedule")}
    non_apl_new = {k: v for k, v in new_pages.items() if k not in ("apl", "schedule")}
    # Multiple dated bulletins can point at one guidance page. On CSfC only
    # component listings have stable product links that identify a record.
    pages = _diff_pages_with_updates(non_apl_old, non_apl_new, match_url=False)
    if "schedule" in old_pages and "schedule" in new_pages:
        # All planned milestones link to a single page. Match by project.
        before = {r["name"]: r for r in old_pages["schedule"] if r.get("name")}
        after = {r["name"]: r for r in new_pages["schedule"] if r.get("name")}
        revisions = [_revision(before[k], after[k], ("version", "phase", "projected_release", "highlights"))
                     for k in sorted(before.keys() & after.keys())]
        schedule = {
            "added": [after[k] for k in sorted(after.keys() - before.keys())],
            "removed": [before[k] for k in sorted(before.keys() - after.keys())],
            "updated": [r for r in revisions if r["changed_fields"]],
        }
        if any(schedule.values()):
            pages["schedule"] = schedule
    apl_diff = _diff_csfc_apl(old_pages.get("apl", []), new_pages.get("apl", []))
    if apl_diff["added"] or apl_diff["removed"] or apl_diff["updated"]:
        pages["apl"] = apl_diff
    selection_links = _diff_selection_links(
        old_csfc.get("selection_links", {}),
        new_csfc.get("selection_links", {}),
        old_csfc.get("selection_documents"),
        new_csfc.get("selection_documents"),
    )
    feeds = _diff_feeds(
        old_csfc.get("feeds", {}),
        new_csfc.get("feeds", {}),
        categorize=True,
    )
    # Roll out a newly introduced document monitor as its own baseline instead
    # of baselining the entire, already-healthy CSfC domain. Once the key exists
    # (including as an explicit empty mapping), additions and revisions are
    # diffed normally.
    documents = (
        _diff_named_documents(
            old_csfc.get("documents", {}), new_csfc.get("documents", {})
        )
        if "documents" in old_csfc
        else {"added": [], "removed": [], "updated": []}
    )
    # The expanded document inventory is first collected together with
    # selection hashes. Do not announce newly monitored existing PDFs.
    if old_csfc.get("component_schema") != 2 and new_csfc.get("component_schema") == 2:
        original = getattr(config, "CSFC_PQC_DOCUMENT_LABELS", {})
        documents["added"] = [d for d in documents["added"] if d["key"] in original]
    page_changes = sum(len(v.get("added", [])) for v in pages.values())
    sel_changes = len(selection_links)
    feed_new = sum(len(v) for v in feeds.values())
    apl_updated = len(apl_diff["updated"])
    log.info(
        "[CSfC Diff] page-items-added:%d apl-updated:%d selection-link-changes:%d feed-new:%d",
        page_changes, apl_updated, sel_changes, feed_new,
    )
    return {
        "pages": pages,
        "selection_links": selection_links,
        "documents": documents,
        "feeds": feeds,
    }

# -- CC Crypto Catalog diff ----------------------------------------------------
def diff_cc_crypto(old_cc: Snapshot, new_cc: Snapshot) -> Snapshot:
    """Diff two CC Crypto Catalog snapshots.

    Doc header polling removed (fix #27): unreliable CDN headers replaced
    by structured page-text diffing. Publication changes on the CC Portal
    crypto pages are now surfaced directly as notifications.
    """
    pages = _diff_pages(old_cc.get("pages", {}), new_cc.get("pages", {}))

    page_changes = sum(len(v.get("added", [])) for v in pages.values())
    log.info("[CC Crypto Diff] page-items-added:%d", page_changes)
    return {"pages": pages}
