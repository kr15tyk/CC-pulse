"""Protect independent page baselines and separate operator diagnostics from changes.

Run retain_pages before the domain minimum checks and protect afterwards. A
review token is valid only for the previously held, still-identical candidate.
Only metadata and a few changed identifiers go into health reports.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
from collections import Counter
from urllib.parse import urljoin

import config

log = logging.getLogger(__name__)


def _setting(name, default):
    value = getattr(config, name, default)
    return value if isinstance(value, (int, float)) else default


def _identity(row, key=""):
    """Prefer source keys. Names alone are not unique across CSfC roles."""
    if not isinstance(row, dict):
        return str(row)
    for field in ("product_id", "pp_id", "td_id", "id", "rfi_id", "policy_id", "policy_num",
                  "object_id", "href", "link", "name", "title", "text"):
        value = row.get(field)
        if value not in ("", None):
            if field in ("link", "href") and key.startswith(("cc_portal.", "cc_crypto.")):
                page = key.split(".")[-1]
                folder = {"publications": "cc", "news": "news", "communities": "communities"}.get(page, "")
                try:
                    value = urljoin(f"https://www.commoncriteriaportal.org/{folder}/", str(value))
                except ValueError:
                    return ""
            role = row.get("type") or row.get("section") or ""
            return " ".join(f"{role} {value}".casefold().split())[:240]
    return ""


def _identities(key, rows):
    return Counter(_identity(row, key) for row in rows)


def _content(key, rows):
    """Ignore transient fetch metadata, nested profiles and parser-only fields."""
    if isinstance(rows, dict):
        return Counter(rows.items())
    fields = ("title", "name", "product_name", "text", "status", "status_sort",
              "cert_date", "certified", "archive_date", "sunset_date", "version",
              "object_version", "policy_title", "removed_on", "description", "vendor",
              "certification_date", "pp_short_name", "scheme", "announcement", "issued")
    return Counter(
        (_identity(row, key), *(str(row.get(f) or "") for f in fields))
        for row in rows if isinstance(row, dict)
    )


def _anomaly(key, old, new):
    """Check identities as well as counts, including same-size replacements."""
    baseline = len(old)
    if baseline < _setting("COLLAPSE_MIN_BASELINE", 8):
        return ""
    limit = (_setting("MAX_CSFC_DROP", .20) if key == "csfc.pages.apl"
             else _setting("MAX_COLLECTION_DROP", .30))
    if (baseline - len(new)) / baseline > limit:
        return "large decrease"
    if (len(new) - baseline) / baseline > _setting("MAX_COLLECTION_GROWTH", .50):
        return "large increase"
    # Rotating lab feeds may replace every item. A normal rotation should
    # not lock that feed indefinitely.
    if not key.startswith("cctl_labs."):
        left, right = _identities(key, old), _identities(key, new)
        replacement_limit = _setting("MAX_ID_REPLACEMENT", .40)
        if sum((left - right).values()) / baseline > replacement_limit:
            return "large change in record identities"
        content_changes = _content(key, old) - _content(key, new)
        if sum(content_changes.values()) / baseline > replacement_limit:
            return "large change in record content"
        if key.startswith("csfc.pages.") and all(r.get("content_sha256") for r in old + new):
            hashes_before = Counter(r["content_sha256"] for r in old)
            hashes_after = Counter(r["content_sha256"] for r in new)
            if sum((hashes_before - hashes_after).values()) / baseline > replacement_limit:
                return "large change in page fingerprints"
    return ""


def _examples(key, old, new):
    """A few identifiers for the reviewer. Avoid exposing URL query parameters."""
    labels = sorted({str(item[0]).split("?", 1)[0][:80]
                     for item in (_content(key, old) - _content(key, new))})
    return labels[:3]


def _fingerprint(key, rows):
    # Independent of row order, but sensitive to all content and repeated rows.
    ordered = sorted(json.dumps(row, sort_keys=True, default=str) for row in rows)
    return hashlib.sha256(json.dumps([key, ordered]).encode()).hexdigest()[:16]


def _page_specs(snapshot, prior):
    """Yield domain, container path, field, minimum count, required row key."""
    for domain, fields in {
        "niap": (("pcl", "SANITY_MIN_PCL", "product_id"),
                 ("pps", "SANITY_MIN_PPS", "pp_id"), ("tds", "", "td_id")),
        "cc_portal": (("news", "", ""), ("pps", "SANITY_MIN_CC_PORTAL_PPS", "id"),
                      ("products", "SANITY_MIN_CC_PORTAL_PRODUCTS", "id"),
                      ("pp_rss", "", ""),
                      ("communities", "", ""), ("publications", "", "")),
        "nd_itc": (("nit_rfis", "SANITY_MIN_ND_ITC_RFIS", "rfi_id"),
                   ("nit_rfis_archived", "", "rfi_id")),
    }.items():
        for name, threshold, identifier in fields:
            minimum = _setting(threshold, 1) if threshold else 1
            if name == "nit_rfis_archived":
                minimum = 0
            yield domain, "", name, minimum, identifier

    for name in ("news", "policies"):
        meta = snapshot.get("niap", {}).get("_collection_health", {}).get(name, {})
        if meta.get("success") and meta.get("complete", True):
            yield "niap", "", name, 1, "id" if name == "news" else ""

    thresholds = {
        ("csfc", "apl"): "SANITY_MIN_CSFC_APL",
        ("csfc", "announcements"): "SANITY_MIN_CSFC_ANNOUNCEMENTS",
        ("cc_crypto", "publications"): "SANITY_MIN_CC_CRYPTO_PUBS",
        ("eucc", "certificates"): "SANITY_MIN_EUCC_CERTS",
    }
    for domain in ("csfc", "cc_crypto", "eucc", "cctl_labs"):
        path = "" if domain == "cctl_labs" else "pages"
        names = set()
        for source in (snapshot, prior):
            data = source.get(domain, {})
            names.update(data.get(path, {}) if path else data)
        for name in sorted(names):
            if name.startswith("_"):
                continue
            threshold = thresholds.get((domain, name))
            yield domain, path, name, _setting(threshold, 1) if threshold else 1, ""


def retain_pages(new_snapshot, prior_snapshot, collection_errors=()):
    """Isolate failed pages before domain checks can freeze healthy siblings."""
    prior_snapshot = prior_snapshot or {}
    reports = {}
    for domain, current in new_snapshot.items():
        if isinstance(current, dict) and "_retry_report" in current:
            reports[domain] = {"_retries": current.pop("_retry_report").get("requests", [])}
    for domain, path, name, minimum, identifier in _page_specs(new_snapshot, prior_snapshot):
        if domain in collection_errors or domain not in new_snapshot:
            continue
        previous = prior_snapshot.get(domain, {})
        current = new_snapshot[domain]
        old = previous.get(path, {}) if path else previous
        new = current.get(path, {}) if path else current
        if name not in new and name not in old:
            continue
        # Do not fill a missing whole domain from individual pages.
        if not current or (path and path not in current):
            continue
        rows, before = new.get(name, []), old.get(name, [])
        key = f"{path}.{name}" if path else name
        valid = isinstance(rows, list) and len(rows) >= minimum and all(
            isinstance(row, dict) and (not identifier or row.get(identifier) not in (None, ""))
            for row in rows
        )
        valid = valid and current.get("_page_health", {}).get(name, True)
        if valid and identifier:
            valid = len({str(r[identifier]) for r in rows}) == len(rows)
        if valid and domain == "csfc" and name == "apl" and "apl_structured" in current:
            valid = bool(current["apl_structured"])
        if valid and domain == "eucc" and name == "certificates":
            if previous.get("certificates_all_pages"):
                valid = bool(current.get("certificates_all_pages"))
        if valid and not identifier:
            valid = all(_identity(r) for r in rows)
        if name == "nit_rfis_archived" and before and not rows:
            valid = False
        if domain == "csfc" and name == "home" and not before and not rows and (
            current.get("_page_health", {}).get(name, True)
        ):
            # Historically a navigation-only page. Track zero coverage privately.
            reports.setdefault(domain, {})[key] = {"status": "empty", "observed": 0}
            continue
        observed = len(rows) if isinstance(rows, list) else 0
        report = {"status": "healthy", "observed": observed}
        reports.setdefault(domain, {})[key] = report
        if not valid:
            report.update(status="stale" if before else "failed",
                          reason="empty, invalid, or incomplete response", previous=len(before))
            new[name] = copy.deepcopy(before)
        elif before:
            reason = _anomaly(f"{domain}.{key}", before, rows)
            if reason and not (
                domain == "eucc" and name == "certificates"
                and current.get("certificates_all_pages") and not previous.get("certificates_all_pages")
            ):
                report.update(status="pending", reason=reason, previous=len(before),
                              candidate=rows)
                new[name] = copy.deepcopy(before)
        if report["status"] in ("stale", "pending", "failed"):
            if domain == "eucc" and name == "certificates":
                # Derived Cisco lists and the pagination marker share this baseline.
                for related, empty in (("cisco_certs", []), ("certificates_all_pages", False)):
                    report.setdefault("related", {})[related] = current.get(related, empty)
                    current[related] = copy.deepcopy(previous.get(related, empty))
            elif domain == "csfc" and name == "apl":
                if "apl_structured" in current or "apl_structured" in previous:
                    report["related"] = {"apl_structured": current.get("apl_structured", [])}
                    current["apl_structured"] = copy.deepcopy(previous.get("apl_structured", []))

    niap = new_snapshot.get("niap", {})
    if niap and "niap" not in collection_errors:
        _protect_niap_documents(niap, prior_snapshot.get("niap", {}), reports)

    # ND-iTC publishes separate lists on separate pages. Never compare their
    # combined count: a failed smaller page would pass the aggregate floor.
    current = new_snapshot.get("nd_itc", {})
    previous = prior_snapshot.get("nd_itc", {})
    if current and "nd_itc" not in collection_errors:
        names = {r.get("list") for domain in (current, previous)
                 for r in domain.get("awl_entries", []) if r.get("list")}
        names.update(k for k in current.get("_page_health", {}) if k.startswith("awl_"))
        for name in sorted(names):
            rows = [r for r in current.get("awl_entries", []) if r.get("list") == name]
            before = [r for r in previous.get("awl_entries", []) if r.get("list") == name]
            report = {"status": "healthy", "observed": len(rows)}
            reports.setdefault("nd_itc", {})[name] = report
            if not rows or not all(r.get("object_id") for r in rows) or not current.get("_page_health", {}).get(name, True):
                report.update(status="stale" if before else "failed", previous=len(before),
                              reason="empty or unreadable Allowed-With list")
            elif reason := _anomaly("nd_itc." + name, before, rows):
                report.update(status="pending", reason=reason, previous=len(before), candidate=rows,
                              meta=[r for r in current.get("awl_meta", []) if r.get("list") == name])
            if report["status"] != "healthy":
                _replace_list(current, name, before,
                              [r for r in previous.get("awl_meta", []) if r.get("list") == name])

    csfc = new_snapshot.get("csfc", {})
    prior_csfc = prior_snapshot.get("csfc", {})
    if csfc and "csfc" not in collection_errors:
        before = prior_csfc.get("selection_links", {})
        rows = csfc.get("selection_links", {})
        if before or rows:
            report = {"status": "healthy", "observed": len(rows)}
            reports.setdefault("csfc", {})["selection_links"] = report
            if not rows:
                report.update(status="stale", previous=len(before), reason="missing selection links")
            elif reason := _anomaly("csfc.selection_links", before, rows):
                report.update(status="pending", previous=len(before), reason=reason, candidate=rows)
            if report["status"] != "healthy":
                csfc["selection_links"] = copy.deepcopy(before)

        for name, doc in csfc.get("documents", {}).items():
            if doc.get("sha256"):
                reports.setdefault("csfc", {})["documents." + name] = {"status": "healthy", "observed": 1}
        for name, doc in prior_csfc.get("documents", {}).items():
            if doc.get("sha256") and not csfc.get("documents", {}).get(name, {}).get("sha256"):
                csfc.setdefault("documents", {})[name] = copy.deepcopy(doc)
                reports.setdefault("csfc", {})["documents." + name] = {
                    "status": "stale", "observed": 0, "previous": 1,
                    "reason": "capability document unavailable",
                }

    ietf = new_snapshot.get("ietf_cnsa", {})
    if ietf and "ietf_cnsa" not in collection_errors:
        documents = {r["name"]: r for r in ietf.get("documents", []) if r.get("name")}
        for name, doc in documents.items():
            if doc.get("content_sha256"):
                reports.setdefault("ietf_cnsa", {})[name] = {"status": "healthy", "observed": 1}
        for old_doc in prior_snapshot.get("ietf_cnsa", {}).get("documents", []):
            name = old_doc.get("name")
            if old_doc.get("content_sha256") and not documents.get(name, {}).get("content_sha256"):
                documents[name] = copy.deepcopy(old_doc)
                reports.setdefault("ietf_cnsa", {})[name] = {
                    "status": "stale", "observed": 0, "previous": 1,
                    "reason": "profile unavailable",
                }
        ietf["documents"] = list(documents.values())
    projects = new_snapshot.get("ieee_pqc", {}).get("projects", [])
    previous = {p.get("project"): p for p in prior_snapshot.get("ieee_pqc", {}).get("projects", [])}
    for project in projects:
        old = previous.get(project.get("project"), {})
        if old.get("status_sha256") and not project.get("status_sha256"):
            for field in ("status_text", "status_sha256"):
                project[field] = old.get(field, "")
            reports.setdefault("ieee_pqc", {})["status"] = {
                "status": "stale", "observed": 0, "previous": 1, "reason": "status unavailable",
            }
        elif project.get("status_sha256"):
            reports.setdefault("ieee_pqc", {})["status"] = {"status": "healthy", "observed": 1}
    return reports


def _protect_niap_documents(current, previous, reports):
    """Retain prior fingerprints on fetch failure while letting unrelated edits through."""
    if not current.get("_collection_health"):
        return

    def status(name, missing):
        event = {"status": "healthy", "observed": 1}
        if missing:
            event.update(status="stale", observed=0, previous=1, reason="document unavailable")
        reports.setdefault("niap", {})[name] = event

    prior_profiles = {r["pp_id"]: r for r in previous.get("pps", []) if "pp_id" in r}
    for profile in current.get("pps", []):
        before = prior_profiles.get(profile["pp_id"], {})
        if not before.get("document_file_id"):
            continue
        missing = not profile.get("document_file_id") or (
            before.get("document_sha256") and not profile.get("document_sha256")
            and not str(profile.get("document_filename", "")).lower().endswith(".pdf")
        )
        status("pp_document." + str(profile["pp_id"]), missing)
        if missing:
            for key in list(profile):
                if key.startswith("document_") or key == "cnsa_markers":
                    profile.pop(key)
            profile.update({k: v for k, v in before.items()
                            if k.startswith("document_") or k == "cnsa_markers"})

    def policy_files(data):
        for record in data.get("policies", []):
            yield record
            yield from record.get("addendums") or []

    prior = {r["url"]: r for r in policy_files(previous) if r.get("url") and r.get("document_sha256")}
    for record in policy_files(current):
        url = record.get("url")
        if url in prior:
            name = "policy_document." + str(record.get("filename") or url.rsplit("/", 1)[-1])
            if not record.get("document_sha256"):
                record["document_sha256"] = prior[url]["document_sha256"]
                status(name, True)


def _replace_list(domain, name, rows, meta):
    for field, replacement in (("awl_entries", rows), ("awl_meta", meta)):
        domain[field] = [r for r in domain.get(field, []) if r.get("list") != name]
        domain[field].extend(copy.deepcopy(replacement))


def _accepted(current, key):
    if key.startswith("awl_"):
        return [r for r in current.get("awl_entries", []) if r.get("list") == key]
    if key.startswith("pages."):
        return current.get("pages", {}).get(key.split(".", 1)[1], [])
    return current.get(key, [])


def baseline_recoveries(baseline, old_snapshot, new_snapshot):
    """Suppress only a page's initial backlog when it never had a valid baseline."""
    for domain, health in new_snapshot.get("source_health", {}).items():
        previous = old_snapshot.get("source_health", {}).get(domain, {}).get("pages", {})
        current = new_snapshot.get(domain, {})
        for key, report in health.get("pages", {}).items():
            if report.get("status") != "healthy" or previous.get(key, {}).get("status") != "failed":
                continue
            target = baseline.setdefault(domain, {})
            rows = _accepted(current, key)
            if key.startswith("awl_"):
                meta = [r for r in current.get("awl_meta", []) if r.get("list") == key]
                _replace_list(target, key, rows, meta)
            elif key.startswith("pages."):
                target.setdefault("pages", {})[key.split(".", 1)[1]] = copy.deepcopy(rows)
                if domain == "eucc" and key == "pages.certificates":
                    target["cisco_certs"] = copy.deepcopy(current.get("cisco_certs", []))
            elif key in current:
                target[key] = copy.deepcopy(rows)


def protect(new_snapshot, prior_snapshot, source_health, approved=None, page_issues=None):
    """Finalize health after domain checks. No response is released on elapsed time.

    Supply a prior pending token (or comma-separated tokens) in approved. Only
    a fresh observation identical to the reviewed candidate can be released.
    Empty, unparseable or incomplete responses always require a successful fetch.
    """
    prior_snapshot = prior_snapshot or {}
    if page_issues is None:
        page_issues = retain_pages(new_snapshot, prior_snapshot)
    tokens = {v.strip() for v in approved.split(",")} if isinstance(approved, str) else set(approved or ())
    now = new_snapshot.get("collected_at", "")
    for domain, health in source_health.items():
        old = prior_snapshot.get("source_health", {}).get(domain, {})
        current = new_snapshot.get(domain, {})
        checks = page_issues.get(domain, {})
        retries = checks.pop("_retries", [])
        recovered = []
        if retries:
            health["retries"] = retries
            recovered.extend(f"{r['source']} on attempt {r['attempts']}" for r in retries if r["recovered"])
        available = health.get("status") == "healthy"
        previous_checks = old.get("pages", {})
        for key, report in checks.items():
            previous = previous_checks.get(key, {})
            candidate = report.pop("candidate", None)
            related = report.pop("related", {})
            meta = report.pop("meta", [])
            if candidate is not None:
                rows = list(candidate.items()) if isinstance(candidate, dict) else candidate
                token = _fingerprint(domain + "." + key, rows + meta)
                prior_pending = next((p for p in old.get("pending", []) if p["token"] == token), {})
                if token in tokens and prior_pending and available:
                    if key.startswith("awl_"):
                        _replace_list(current, key, candidate, meta)
                    elif key.startswith("pages."):
                        current["pages"][key.split(".", 1)[1]] = candidate
                    else:
                        current[key] = candidate
                    current.update(related)
                    report["status"] = "healthy"
                    health.setdefault("released", []).append(key)
                else:
                    accepted = _accepted(current, key)
                    health.setdefault("pending", []).append({
                        "key": key, "token": token, "reason": report["reason"],
                        "previous": report["previous"], "observed": report["observed"],
                        "samples_before": _examples(domain + "." + key, accepted, candidate),
                        "samples_after": _examples(domain + "." + key, candidate, accepted),
                        "first_seen": prior_pending.get("first_seen", now),
                        "runs": prior_pending.get("runs", 0) + 1,
                    })
            if report["status"] == "healthy":
                report["last_success_at"] = now
                report["consecutive_failures"] = 0
                if previous.get("status") in ("failed", "stale", "pending"):
                    recovered.append(key)
                continue
            report["last_success_at"] = (
                previous.get("last_success_at") or old.get("last_success_at")
                or (old.get("checked_at", "") if old.get("status") == "healthy" else "")
            )
            if report["status"] == "empty":
                continue
            report["consecutive_failures"] = previous.get("consecutive_failures", 0) + 1
            if available:
                health["partial"] = True
            detail = f"{key} {report['observed']}/{report['previous']} ({report['reason']})"
            if health.get("status") == "healthy":
                health["status"] = "stale" if report["previous"] else "failed"
                health["consecutive_failures"] = old.get("consecutive_failures", 0) + 1
            if report["previous"]:
                health["using_last_known_good"] = True
            health["detail"] = "; ".join(filter(None, [health.get("detail"), detail]))
            log.warning("[Coverage] %s %s", domain, detail)
        if checks:
            health["pages"] = checks
        for group in ("feeds", "subcollections"):
            for key, status in health.get(group, {}).items():
                before = old.get(group, {}).get(key, {})
                if status["status"] == "healthy" and before.get("status") in ("stale", "failed"):
                    recovered.append(key)
        if health.get("status") == "healthy":
            health["last_success_at"] = health.get("captured_at") or now
            if old.get("status") in ("failed", "stale") and not recovered:
                recovered.append(health.get("label", domain))
        else:
            health["last_success_at"] = old.get("last_success_at") or (
                old.get("checked_at", "") if old.get("status") == "healthy" else ""
            )
        if recovered:
            health["recovered"] = list(dict.fromkeys(recovered))
