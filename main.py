"""
main.py — Entry point for CC Pulse.

Features:
- Structured logging (respects config.LOG_LEVEL)
- Daily diff JSON saved to the configured diff directory (decouples weekly from re-diffing)
- Weekly recap uses the previous Monday through Sunday and lists coverage gaps
- Delivery receipts allow recovery of failed stages without replaying accepted sends
- Graceful handling of SanityError (rejects bad snapshot, does not overwrite)
- Snapshot rotation: keeps last 30 daily snapshots + diffs (fix #4)
- Guard against double-run overwriting today's snapshot (fix #7)
- Matrix merge mode: assemble full snapshot from per-domain partial JSONs (issue #20)
- Per-domain health metadata with last-known-good fallback and escalation

Usage:
  python main.py --preview        # Local preview without delivery
  python main.py --staging        # Re-render saved data in preview/staging/
  python main.py                  # Daily pulse check
  python main.py --weekly         # Send weekly email from stored daily diffs
  python main.py --bootstrap      # Collect initial snapshot (no diff)
  python main.py --merge          # Assemble snapshot from snapshots/partial/*.json then diff/alert
"""

import argparse
import copy
import glob
import json
import logging
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import config
import source_health as health_guard

# ── Logging setup ─────────────────────────────────────────────────────────────────────────────
def _setup_logging() -> None:
    level = getattr(logging, config.LOG_LEVEL.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
    for noisy in ("urllib3", "requests", "feedparser"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

log = logging.getLogger("cc_pulse.main")

# ── Lazy imports (after logging is configured) ────────────────────────────────────────────
def _imports():
    import collector
    import differ
    import dashboard
    import emailer
    return collector, differ, dashboard, emailer

# ── Path helpers ───────────────────────────────────────────────────────────────────────────────
def snapshot_path(dt=None) -> str:
    if dt is None:
        dt = datetime.now(timezone.utc)
    os.makedirs(config.SNAPSHOT_DIR, exist_ok=True)
    return os.path.join(config.SNAPSHOT_DIR, dt.strftime("%Y-%m-%d") + ".json")

def diff_path(dt=None) -> str:
    if dt is None:
        dt = datetime.now(timezone.utc)
    os.makedirs(config.DIFF_DIR, exist_ok=True)
    return os.path.join(config.DIFF_DIR, dt.strftime("%Y-%m-%d") + "_diff.json")

def _load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def _save_json(obj: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, default=str)
    log.info("Saved: %s", path)

def _latest_prior_snapshot() -> str | None:
    """Return the most recent snapshot file that is NOT today's."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pattern = os.path.join(config.SNAPSHOT_DIR, "*.json")
    files = sorted(glob.glob(pattern), reverse=True)
    for f in files:
        if today not in os.path.basename(f):
            return f
    return None

# ── Snapshot rotation (fix #4) ──────────────────────────────────────────────────────────────────────
KEEP_SNAPSHOTS = 30  # days

DOMAIN_KEYS = (
    "niap", "cc_portal", "cctl_labs", "csfc",
    "cc_crypto", "nato", "eucc", "nd_itc", "ietf_cnsa", "ieee_pqc",
)

DOMAIN_LABELS = {
    "niap": "NIAP",
    "cc_portal": "CC Portal",
    "cctl_labs": "CCTL Labs",
    "csfc": "CSfC",
    "cc_crypto": "CC Crypto",
    "nato": "NATO NIAPCL",
    "eucc": "EUCC / ENISA",
    "nd_itc": "ND-iTC",
    "ietf_cnsa": "IETF CNSA 2.0",
    "ieee_pqc": "IEEE 802.11bt",
}

NIAP_SUBCOLLECTION_LABELS = {
    "news": "News announcements",
    "events": "Events",
    "policies": "Policy letters",
}


def _config_minimum(name: str, default: int) -> int:
    value = getattr(config, name, default)
    return value if isinstance(value, int) else default


def _apply_niap_subcollection_health(
    new_snapshot: dict,
    prior_snapshot: dict,
) -> dict[str, dict]:
    """Validate and selectively retain NIAP announcements and policies.

    NIAP's products, announcements, events, and policies are separate API
    calls.  Treating them as one all-or-nothing domain either accepts an empty
    feed or freezes healthy product data.  This helper applies last-known-good
    fallback only to a failed subcollection.
    """
    new_niap = new_snapshot.setdefault("niap", {})
    prior_niap = prior_snapshot.get("niap", {})
    metadata = new_niap.get("_collection_health")
    if not isinstance(metadata, dict):
        # Legacy/manual snapshots have no request outcome metadata. Preserve
        # backward compatibility rather than guessing whether an empty list is
        # a successful response.
        return {}

    prior_metadata = prior_niap.get("_collection_health", {})
    prior_subhealth = (
        prior_snapshot.get("source_health", {})
        .get("niap", {})
        .get("subcollections", {})
    )
    minimums = {
        "news": _config_minimum("SANITY_MIN_NIAP_NEWS", 1),
        "events": 0,  # a successful events query can legitimately be empty
        "policies": _config_minimum("SANITY_MIN_NIAP_POLICIES", 1),
    }
    result: dict[str, dict] = {}

    for key, label in NIAP_SUBCOLLECTION_LABELS.items():
        current_items = new_niap.get(key, [])
        prior_items = prior_niap.get(key, [])
        meta = metadata.get(key, {}) if isinstance(metadata.get(key), dict) else {}
        prior_meta = (
            prior_metadata.get(key, {})
            if isinstance(prior_metadata.get(key), dict) else {}
        )
        observed = len(current_items) if isinstance(current_items, list) else 0
        prior_count = len(prior_items) if isinstance(prior_items, list) else 0
        minimum = minimums[key]

        successful = meta.get("success") is True and meta.get("complete", True) is True
        enough = observed >= minimum
        suspicious_drop = (
            key in ("news", "policies")
            and prior_count >= 10
            and observed < max(minimum, prior_count // 2)
        )
        current_ok = successful and enough and not suspicious_drop

        if current_ok:
            result[key] = {
                "label": label,
                "status": "healthy",
                "observed": observed,
                "consecutive_failures": 0,
                "using_last_known_good": False,
            }
            continue

        previous = prior_subhealth.get(key, {})
        previous_failures = (
            previous.get("consecutive_failures", 0)
            if previous.get("status") in ("stale", "failed") else 0
        )
        prior_was_successful = (
            previous.get("status") == "healthy"
            or prior_meta.get("success") is True
            or prior_count >= max(1, minimum)
        )
        # Events can be a valid empty collection, but only when a previous run
        # explicitly recorded that successful state.
        if key == "events" and prior_count == 0:
            prior_was_successful = (
                previous.get("status") == "healthy"
                or prior_meta.get("success") is True
            )
        if prior_was_successful:
            new_niap[key] = copy.deepcopy(prior_items)

        reasons = []
        if not successful:
            reasons.append(meta.get("detail") or "request failed or was incomplete")
        if not enough:
            reasons.append(f"returned {observed}; minimum expected {minimum}")
        if suspicious_drop:
            reasons.append(f"suspicious drop from {prior_count} to {observed}")
        result[key] = {
            "label": label,
            "status": "stale" if prior_was_successful else "failed",
            "observed": observed,
            "consecutive_failures": previous_failures + 1,
            "using_last_known_good": prior_was_successful,
            "detail": "; ".join(reasons),
        }
        log.warning(
            "[Health] NIAP %s is %s (failure #%d): %s",
            key,
            result[key]["status"],
            result[key]["consecutive_failures"],
            result[key]["detail"],
        )

    return result


def _apply_csfc_feed_health(
    new_snapshot: dict,
    prior_snapshot: dict,
) -> dict[str, dict]:
    """Report health per CSfC news feed and retain last-known-good items.

    The feeds (NSA News, NSA Press Releases, CISA News, CISA Alerts) are
    independent sources. A failing feed keeps its prior items so it can't
    produce a spurious diff, but it does not change the CSfC domain's status:
    one broken feed must not stop APL and selection-document diffs.
    """
    new_csfc = new_snapshot.setdefault("csfc", {})
    metadata = new_csfc.get("_feed_health")
    if not isinstance(metadata, dict):
        return {}  # legacy snapshot without per-feed fetch outcomes

    feeds = new_csfc.setdefault("feeds", {})
    prior_csfc = prior_snapshot.get("csfc", {})
    prior_feeds = prior_csfc.get("feeds", {})
    prior_metadata = prior_csfc.get("_feed_health", {})
    prior_feed_health = (
        prior_snapshot.get("source_health", {}).get("csfc", {}).get("feeds", {})
    )
    minimum = _config_minimum("SANITY_MIN_CSFC_FEED_ITEMS", 1)
    result: dict[str, dict] = {}

    for name, meta in metadata.items():
        meta = meta if isinstance(meta, dict) else {}
        current_items = feeds.get(name, [])
        prior_items = prior_feeds.get(name, [])
        observed = len(current_items) if isinstance(current_items, list) else 0
        prior_count = len(prior_items) if isinstance(prior_items, list) else 0
        successful = meta.get("success") is True
        enough = observed >= minimum
        suspicious_drop = prior_count >= 10 and observed < prior_count // 2
        if successful and enough and not suspicious_drop:
            result[name] = {
                "label": name,
                "status": "healthy",
                "observed": observed,
                "consecutive_failures": 0,
                "using_last_known_good": False,
            }
            continue

        previous = prior_feed_health.get(name, {})
        previous_failures = (
            previous.get("consecutive_failures", 0)
            if previous.get("status") in ("stale", "failed") else 0
        )
        prior_meta = prior_metadata.get(name, {}) if isinstance(prior_metadata, dict) else {}
        prior_was_successful = prior_count >= minimum and (
            previous.get("status") == "healthy"
            or previous.get("using_last_known_good") is True
            or (not previous and prior_meta.get("success", True) is not False)
        )
        if prior_was_successful:
            feeds[name] = copy.deepcopy(prior_items)

        reasons = []
        if not successful:
            reasons.append(meta.get("detail") or "fetch failed")
        if not enough:
            reasons.append(f"returned {observed} items; minimum expected {minimum}")
        if suspicious_drop:
            reasons.append(f"suspicious drop from {prior_count} to {observed}")
        result[name] = {
            "label": name,
            "status": "stale" if prior_was_successful else "failed",
            "observed": observed,
            "consecutive_failures": previous_failures + 1,
            "using_last_known_good": prior_was_successful,
            "detail": "; ".join(reasons),
        }
        log.warning(
            "[Health] CSfC feed %s is %s (failure #%d): %s",
            name,
            result[name]["status"],
            result[name]["consecutive_failures"],
            result[name]["detail"],
        )

    return result


def _source_health_checks(snapshot: dict) -> dict[str, list[dict]]:
    """Return the minimum viable collection checks for every source domain.

    These checks deliberately measure stable, representative collections rather
    than every page/feed. A failed check marks the domain unusable for diffing;
    callers can then retain the last-known-good domain data instead of treating
    a fetch failure as a real mass removal.
    """
    niap = snapshot.get("niap", {})
    cc_portal = snapshot.get("cc_portal", {})
    cctl_labs = snapshot.get("cctl_labs", {})
    csfc = snapshot.get("csfc", {})
    cc_crypto = snapshot.get("cc_crypto", {})
    eucc = snapshot.get("eucc", {})
    ietf_cnsa = snapshot.get("ietf_cnsa", {})
    ieee_pqc = snapshot.get("ieee_pqc", {})

    return {
        "niap": [
            {"name": "PCL products", "observed": len(niap.get("pcl", [])),
             "minimum": config.SANITY_MIN_PCL},
            {"name": "Protection Profiles", "observed": len(niap.get("pps", [])),
             "minimum": config.SANITY_MIN_PPS},
            {"name": "PQC PP file-version records", "observed": sum(
                item.get("document_file_id") not in (None, "")
                for item in niap.get("pps", []) if isinstance(item, dict)
            ), "minimum": _config_minimum("SANITY_MIN_NIAP_PQC_PP_FILES", 1),
             "required_for_diff_baseline": False},
            {"name": "PQC PP full-content hashes", "observed": sum(
                bool(item.get("document_sha256"))
                for item in niap.get("pps", []) if isinstance(item, dict)
            ), "minimum": _config_minimum("SANITY_MIN_NIAP_PQC_PP_HASHES", 1),
             "required_for_diff_baseline": False},
        ],
        # Separate checks: news alone used to keep this domain "healthy" while
        # the PP and product parsers returned nothing for months.
        "cc_portal": [
            {"name": "news items", "observed": len(cc_portal.get("news", [])),
             "minimum": 1},
            {"name": "Protection Profiles", "observed": sum(
                1 for row in cc_portal.get("pps", [])
                if isinstance(row, dict) and row.get("id")
            ), "minimum": _config_minimum("SANITY_MIN_CC_PORTAL_PPS", 100)},
            {"name": "certified products", "observed": sum(
                1 for row in cc_portal.get("products", [])
                if isinstance(row, dict) and row.get("id")
            ), "minimum": _config_minimum("SANITY_MIN_CC_PORTAL_PRODUCTS", 500)},
        ],
        "cctl_labs": [
            {"name": "lab feed items", "observed": sum(
                len(items) for items in cctl_labs.values() if isinstance(items, list)
            ), "minimum": 1},
        ],
        "csfc": [
            {"name": "APL items", "observed": len(csfc.get("pages", {}).get("apl", [])),
             "minimum": config.SANITY_MIN_CSFC_APL},
            {"name": "announcements", "observed": len(
                csfc.get("pages", {}).get("announcements", [])
            ), "minimum": config.SANITY_MIN_CSFC_ANNOUNCEMENTS},
            {"name": "tracked capability packages", "observed": len(
                csfc.get("documents", {})
            ), "minimum": _config_minimum("SANITY_MIN_CSFC_PQC_DOCUMENTS", 5),
             "required_for_diff_baseline": False},
            {"name": "capability-package hashes", "observed": sum(
                bool(item.get("sha256"))
                for item in csfc.get("documents", {}).values()
                if isinstance(item, dict)
            ), "minimum": _config_minimum("SANITY_MIN_CSFC_PQC_DOCUMENTS", 5),
             "required_for_diff_baseline": False},
        ],
        "cc_crypto": [
            {"name": "publications", "observed": len(
                cc_crypto.get("pages", {}).get("publications", [])
            ), "minimum": config.SANITY_MIN_CC_CRYPTO_PUBS},
        ],
        # "nato" is deliberately absent: manual-only domain
        # (config.MANUAL_DOMAINS) — no fetch-based health check applies.
        "eucc": [
            {"name": "certificates", "observed": len(
                eucc.get("pages", {}).get("certificates", [])
            ), "minimum": config.SANITY_MIN_EUCC_CERTS},
        ],
        "nd_itc": [
            {"name": "NIT RFIs", "observed": len(
                snapshot.get("nd_itc", {}).get("nit_rfis", [])
            ), "minimum": config.SANITY_MIN_ND_ITC_RFIS},
            {"name": "Allowed-With entries", "observed": len(
                snapshot.get("nd_itc", {}).get("awl_entries", [])
            ), "minimum": 1},
        ],
        "ietf_cnsa": [
            {"name": "CNSA profile/RFC records", "observed": len(
                ietf_cnsa.get("documents", [])
            ), "minimum": _config_minimum("SANITY_MIN_IETF_CNSA_DOCUMENTS", 5)},
            {"name": "CNSA full-text hashes", "observed": sum(
                bool(item.get("content_sha256"))
                for item in ietf_cnsa.get("documents", [])
                if isinstance(item, dict)
            ), "minimum": _config_minimum("SANITY_MIN_IETF_CNSA_DOCUMENTS", 5)},
        ],
        "ieee_pqc": [
            {"name": "P802.11bt project records", "observed": len(
                ieee_pqc.get("projects", [])
            ), "minimum": _config_minimum("SANITY_MIN_IEEE_PQC_RECORDS", 1)},
            {"name": "P802.11bt timeline hashes", "observed": sum(
                bool(item.get("timeline_sha256"))
                for item in ieee_pqc.get("projects", [])
                if isinstance(item, dict)
            ), "minimum": _config_minimum("SANITY_MIN_IEEE_PQC_RECORDS", 1)},
        ],
    }


def _checks_pass(checks: list[dict]) -> bool:
    return bool(checks) and all(
        check.get("observed", 0) >= check.get("minimum", 1)
        for check in checks
    )


def _has_trustworthy_diff_baseline(
    snapshot: dict,
    domain: str,
    checks: list[dict],
) -> bool:
    """Return whether a prior domain is safe to use as a diff baseline.

    Recorded health takes precedence because a snapshot that was healthy when
    written must not become retroactively unhealthy when later releases add
    more health checks. For snapshots predating health metadata, evaluate only
    the stable core checks; rollout-only enrichment checks are intentionally
    excluded. Their individual diff functions already suppress missing-to-set
    metadata transitions while continuing to detect later real revisions.
    """
    health = snapshot.get("source_health", {}).get(domain, {})
    if isinstance(health, dict) and health.get("status"):
        return health.get("status") == "healthy" or bool(
            health.get("using_last_known_good") or health.get("partial")
        )

    baseline_checks = [
        check for check in checks
        if check.get("required_for_diff_baseline", True)
    ]
    return _checks_pass(baseline_checks)


def _collection_iter(domain_data: dict):
    """Yield (path, list) for every diffable list collection in a domain:
    top-level lists plus lists nested one level under `pages` / `feeds`.
    Dict-of-dict structures (doc_headers, component_selection_hashes) are
    hash-compared elsewhere, not item-diffed, so they're skipped here."""
    if not isinstance(domain_data, dict):
        return
    for key, val in domain_data.items():
        if isinstance(val, list):
            yield (key, val)
        elif key in ("pages", "feeds") and isinstance(val, dict):
            for subkey, subval in val.items():
                if isinstance(subval, list):
                    yield (f"{key}.{subkey}", subval)


def _apply_collection_collapse_guard(
    new_snapshot: dict,
    prior_snapshot: dict,
    source_health: dict[str, dict],
) -> None:
    """Retain last-known-good for secondary collections that partially
    collapsed while their domain still passed its representative check.

    Without this, a domain marked 'healthy' can still emit false mass-removal
    diffs when one of its pages/feeds silently drops to near-zero. Runs only on
    healthy domains (stale/failed domains already reverted wholesale). NIAP
    news/events/policies are excluded — the sub-collection health check owns
    those with more precise per-request metadata.
    """
    if not isinstance(prior_snapshot, dict):
        return
    baseline = _config_minimum("COLLAPSE_MIN_BASELINE", 8)
    niap_owned = {"news", "events", "policies"}

    for domain in DOMAIN_KEYS:
        if domain in config.MANUAL_DOMAINS:
            # Manual baselines are carried forward verbatim; a shrink there
            # is a deliberate human update, never a scrape collapse.
            continue
        health = source_health.get(domain, {})
        if health.get("status") != "healthy":
            continue
        new_data = new_snapshot.get(domain, {})
        prior_data = prior_snapshot.get(domain, {})
        if not isinstance(new_data, dict) or not isinstance(prior_data, dict):
            continue

        prior_counts = {
            path: len(lst) for path, lst in _collection_iter(prior_data)
        }
        collapses = []
        for path, lst in _collection_iter(new_data):
            if domain == "niap" and path in niap_owned:
                continue
            if ((domain == "nd_itc" and path in ("awl_entries", "awl_meta"))
                    or (domain == "csfc" and path in ("pages.apl", "apl_structured"))):
                continue  # Page-level guard retains related rows and supports reviewed releases.
            prior_count = prior_counts.get(path, 0)
            observed = len(lst)
            if prior_count >= baseline and observed < prior_count // 2:
                # Retain the prior collection in place of the collapsed one.
                if "." in path:
                    parent, child = path.split(".", 1)
                    new_data.setdefault(parent, {})[child] = copy.deepcopy(
                        prior_data.get(parent, {}).get(child, [])
                    )
                else:
                    new_data[path] = copy.deepcopy(prior_data.get(path, []))
                collapses.append(f"{path} {observed}/{prior_count}")

        if not collapses:
            continue

        prior_health = prior_snapshot.get("source_health", {}).get(domain, {})
        previous_failures = (
            prior_health.get("consecutive_failures", 0)
            if prior_health.get("status") in ("stale", "failed") else 0
        )
        detail = "collection collapse (retained last-known-good): " + "; ".join(collapses)
        existing_detail = health.get("detail")
        health.update({
            "status": "stale",
            "consecutive_failures": previous_failures + 1,
            "using_last_known_good": True,
            "detail": f"{existing_detail}; {detail}" if existing_detail else detail,
        })
        log.warning(
            "[Health] %s degraded to stale (failure #%d): %s",
            domain, health["consecutive_failures"], detail,
        )


def _apply_source_health(
    new_snapshot: dict,
    prior_snapshot: dict | None = None,
    collection_errors: set[str] | None = None,
) -> dict:
    """Attach health metadata and retain last-known-good failed domains.

    Status meanings:
      healthy -- current collection passed its minimum checks
      stale   -- current collection failed; prior healthy data was retained
      failed  -- current collection failed and no usable prior data exists
    """
    collection_errors = collection_errors or set()
    prior_snapshot = prior_snapshot or {}
    page_issues = health_guard.retain_pages(new_snapshot, prior_snapshot, collection_errors)
    niap_subcollections = _apply_niap_subcollection_health(
        new_snapshot, prior_snapshot
    )
    csfc_feed_health = _apply_csfc_feed_health(new_snapshot, prior_snapshot)
    current_checks = _source_health_checks(new_snapshot)
    prior_checks = _source_health_checks(prior_snapshot)
    prior_health = prior_snapshot.get("source_health", {})
    checked_at = new_snapshot.get("collected_at", datetime.now(timezone.utc).isoformat())
    source_health: dict[str, dict] = {}

    for domain in DOMAIN_KEYS:
        if domain in config.MANUAL_DOMAINS:
            # Manual-only domain (e.g. NATO NIAPCL): never collected
            # automatically, so fetch-based health checks don't apply.
            # GitHub issue intake updates the stored baseline between runs.
            # Retain it even when its freshness cannot be verified.
            prior_data = prior_snapshot.get(domain)
            if prior_data:
                new_snapshot[domain] = copy.deepcopy(prior_data)
            baseline = new_snapshot.get(domain) or {}
            baseline_count = len(baseline.get("cisco_products", []))
            # A manual source is only as current as its last capture. Report
            # it stale once the capture is older than the allowed age (or has
            # no recorded date), so the status and escalation emails show a
            # lapsed capture instead of a permanent "healthy".
            max_age = _config_minimum("MANUAL_CAPTURE_MAX_AGE_DAYS", 14)
            captured_at = str(baseline.get("captured_at") or "")
            try:
                age_days = (
                    datetime.fromisoformat(checked_at[:10])
                    - datetime.fromisoformat(captured_at[:10])
                ).days
            except ValueError:
                age_days = None
            fresh = age_days is not None and 0 <= age_days <= max_age
            previous = prior_health.get(domain, {})
            previous_failures = (
                previous.get("consecutive_failures", 0)
                if previous.get("status") in ("stale", "failed") else 0
            )
            if age_days is None:
                capture_note = "invalid manual capture date" if captured_at else "no manual capture date recorded"
            elif age_days < 0:
                capture_note = "manual capture date is in the future"
            else:
                capture_note = f"last manual capture {captured_at} ({age_days} day(s) ago)"
            if not fresh:
                reason = (f"older than {max_age} days" if age_days is not None and age_days > max_age
                          else "capture age unknown")
                capture_note += f"; {reason}, submit a new capture via the NATO Cisco Baseline Update issue form"
            source_health[domain] = {
                "label": DOMAIN_LABELS[domain],
                "status": "healthy" if fresh else "stale",
                "mode": "manual",
                "checks": [],
                "captured_at": captured_at,
                "capture_overdue": age_days is None or age_days > 7 or age_days < 0,
                "consecutive_failures": 0 if fresh else previous_failures + 1,
                "using_last_known_good": not fresh,
                "detail": f"manual baseline ({baseline_count} Cisco product(s)); {capture_note}",
                "checked_at": checked_at,
            }
            continue
        checks = current_checks[domain]
        current_ok = domain not in collection_errors and _checks_pass(checks)
        partial_failures = {
            key: health
            for key, health in niap_subcollections.items()
            if health.get("status") != "healthy"
        } if domain == "niap" else {}
        if current_ok and partial_failures:
            previous = prior_health.get(domain, {})
            previous_failures = (
                previous.get("consecutive_failures", 0)
                if previous.get("status") in ("stale", "failed") else 0
            )
            all_have_fallback = all(
                health.get("using_last_known_good")
                for health in partial_failures.values()
            )
            source_health[domain] = {
                "label": DOMAIN_LABELS[domain],
                "status": "stale" if all_have_fallback else "failed",
                "checks": checks,
                "subcollections": niap_subcollections,
                "consecutive_failures": previous_failures + 1,
                "using_last_known_good": any(
                    health.get("using_last_known_good")
                    for health in partial_failures.values()
                ),
                "detail": "; ".join(
                    f"{health['label']}: {health.get('detail', health['status'])}"
                    for health in partial_failures.values()
                ),
                "checked_at": checked_at,
            }
            continue
        if current_ok:
            source_health[domain] = {
                "label": DOMAIN_LABELS[domain],
                "status": "healthy",
                "checks": checks,
                "consecutive_failures": 0,
                "using_last_known_good": False,
                "checked_at": checked_at,
            }
            if domain == "niap" and niap_subcollections:
                source_health[domain]["subcollections"] = niap_subcollections
            continue

        previous = prior_health.get(domain, {})
        previous_failures = (
            previous.get("consecutive_failures", 0)
            if previous.get("status") in ("stale", "failed") else 0
        )
        has_last_known_good = (
            domain in prior_snapshot
            and _has_trustworthy_diff_baseline(
                prior_snapshot,
                domain,
                prior_checks.get(domain, []),
            )
        )
        if has_last_known_good:
            new_snapshot[domain] = copy.deepcopy(prior_snapshot[domain])

        failed_checks = [
            f"{check['name']} {check['observed']}/{check['minimum']}"
            for check in checks
            if check.get("observed", 0) < check.get("minimum", 1)
        ]
        if domain in collection_errors:
            failed_checks.insert(0, "collector output missing or unreadable")

        source_health[domain] = {
            "label": DOMAIN_LABELS[domain],
            "status": "stale" if has_last_known_good else "failed",
            "checks": checks,
            "consecutive_failures": previous_failures + 1,
            "using_last_known_good": has_last_known_good,
            "detail": "; ".join(failed_checks) or "collector failed",
            "checked_at": checked_at,
        }
        if domain == "niap" and niap_subcollections:
            source_health[domain]["subcollections"] = niap_subcollections
        log.warning(
            "[Health] %s is %s (failure #%d): %s",
            domain,
            source_health[domain]["status"],
            source_health[domain]["consecutive_failures"],
            source_health[domain]["detail"],
        )

    if csfc_feed_health and "csfc" in source_health:
        source_health["csfc"]["feeds"] = csfc_feed_health
    _apply_collection_collapse_guard(new_snapshot, prior_snapshot, source_health)
    health_guard.protect(new_snapshot, prior_snapshot, source_health,
                         approved=os.getenv("CC_APPROVED_SOURCES", ""), page_issues=page_issues)
    new_snapshot["source_health"] = source_health
    return new_snapshot


def _diff_baseline_with_recoveries(old_snapshot: dict, new_snapshot: dict) -> dict:
    """Baseline a source's first healthy collection instead of alerting it all.

    If the prior snapshot did not meet a domain's minimum checks, there is no
    trustworthy prior dataset to diff against. Treat the newly healthy data as
    that domain's baseline; subsequent runs will report real changes normally.
    """
    old_checks = _source_health_checks(old_snapshot)
    new_checks = _source_health_checks(new_snapshot)
    recovered = {
        domain for domain in DOMAIN_KEYS
        # Manual domains (no fetch-based checks) never "recover".
        if domain not in config.MANUAL_DOMAINS
        and not _has_trustworthy_diff_baseline(
            old_snapshot,
            domain,
            old_checks[domain],
        )
        and _checks_pass(new_checks[domain])
    }
    baseline = copy.deepcopy(old_snapshot)
    for domain in recovered:
        baseline[domain] = copy.deepcopy(new_snapshot[domain])
        if domain == "csfc":
            # A first healthy CSfC collection can follow several days of empty
            # WAF-blocked snapshots. Baseline the recovered bulk page data to
            # prevent a flood, but preserve recently dated Selection-document
            # URLs so genuine updates published during the outage are diffed.
            recent_selection_updates = _recent_dated_csfc_selection_links(new_snapshot)
            prior_links = old_snapshot.get("csfc", {}).get("selection_links", {})
            baseline_links = baseline[domain].get("selection_links", {})
            for heading in recent_selection_updates:
                if heading in prior_links:
                    baseline_links[heading] = prior_links[heading]
                else:
                    baseline_links.pop(heading, None)
                log.info(
                    "[Health] Preserving recent CSfC Selection update during "
                    "recovery: %s",
                    heading,
                )
        log.info(
            "[Health] %s produced its first healthy collection; baselining without alerts.",
            domain,
        )

    # Baseline a newly introduced NIAP subcollection once. A recovery that
    # already has retained last-known-good data is intentionally *not*
    # baselined, so changes that happened during the outage are still detected.
    old_niap = old_snapshot.get("niap", {})
    new_niap = new_snapshot.get("niap", {})
    old_subhealth = (
        old_snapshot.get("source_health", {}).get("niap", {}).get("subcollections", {})
    )
    old_collection_metadata = old_niap.get("_collection_health", {})
    new_subhealth = (
        new_snapshot.get("source_health", {}).get("niap", {}).get("subcollections", {})
    )
    for key in NIAP_SUBCOLLECTION_LABELS:
        new_ok = new_subhealth.get(key, {}).get("status") == "healthy"
        old_health = old_subhealth.get(key, {})
        old_meta = (
            old_collection_metadata.get(key, {})
            if isinstance(old_collection_metadata.get(key), dict) else {}
        )
        no_trustworthy_baseline = (
            key not in old_niap
            or (
                old_health.get("status") == "failed"
                and not old_health.get("using_last_known_good")
            )
            or (
                old_meta.get("success") is False
                and not old_health.get("using_last_known_good")
            )
        )
        if new_ok and no_trustworthy_baseline:
            baseline.setdefault("niap", {})[key] = copy.deepcopy(new_niap.get(key, []))
            log.info(
                "[Health] NIAP %s produced its first healthy collection; "
                "baselining without alerts.",
                key,
            )

    # Baseline a CSfC feed's first healthy collection after a failure with no
    # last-known-good data (e.g. a feed that was broken from the start), so its
    # whole backlog isn't reported as new.
    old_feed_health = (
        old_snapshot.get("source_health", {}).get("csfc", {}).get("feeds", {})
    )
    new_feed_health = (
        new_snapshot.get("source_health", {}).get("csfc", {}).get("feeds", {})
    )
    for name, health in new_feed_health.items():
        old_health = old_feed_health.get(name, {})
        if (
            health.get("status") == "healthy"
            and old_health.get("status") == "failed"
            and not old_health.get("using_last_known_good")
        ):
            baseline.setdefault("csfc", {}).setdefault("feeds", {})[name] = copy.deepcopy(
                new_snapshot.get("csfc", {}).get("feeds", {}).get(name, [])
            )
            log.info(
                "[Health] CSfC feed %s produced its first healthy collection; "
                "baselining without alerts.",
                name,
            )

    health_guard.baseline_recoveries(baseline, old_snapshot, new_snapshot)
    return baseline if recovered or baseline != old_snapshot else old_snapshot


CSFC_RECOVERY_LOOKBACK_DAYS = 14
_CSFC_DOCUMENT_DATE = re.compile(r"(?<!\d)(20\d{2})[-_](\d{2})[-_](\d{2})(?!\d)")


def _recent_dated_csfc_selection_links(snapshot: dict) -> set[str]:
    """Return CSfC Selection headings whose URL is recently date-stamped.

    NSA includes publication dates in newly issued Selection filenames. This
    gives recovery runs a narrow way to retain real changes without treating
    every link from the first healthy scrape as newly added.
    """
    collected_at = snapshot.get("collected_at", "")
    try:
        collected = datetime.fromisoformat(collected_at.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return set()

    cutoff = collected.date() - timedelta(days=CSFC_RECOVERY_LOOKBACK_DAYS)
    recent: set[str] = set()
    links = snapshot.get("csfc", {}).get("selection_links", {})
    for heading, href in links.items():
        match = _CSFC_DOCUMENT_DATE.search(unquote(href or ""))
        if not match:
            continue
        try:
            document_date = datetime(
                int(match.group(1)), int(match.group(2)), int(match.group(3))
            ).date()
        except ValueError:
            continue
        if cutoff <= document_date <= collected.date():
            recent.add(heading)
    return recent

def _rotate_old_files() -> None:
    """Delete snapshot and diff files older than KEEP_SNAPSHOTS days."""
    for pattern in (
        os.path.join(config.SNAPSHOT_DIR, "*.json"),
        os.path.join(config.DIFF_DIR, "*_diff.json"),
    ):
        files = sorted(glob.glob(pattern))
        to_delete = files[:-KEEP_SNAPSHOTS] if len(files) > KEEP_SNAPSHOTS else []
        for f in to_delete:
            try:
                os.remove(f)
                log.info("[Rotate] Deleted old file: %s", f)
            except OSError as exc:
                log.warning("[Rotate] Could not delete %s: %s", f, exc)

# ── Empty baseline snapshot (fix #2) ──────────────────────────────────────────────────────────────────
def _empty_snapshot() -> dict:
    """Return a structurally complete empty snapshot for first-run diffing."""
    return {
        "schema_version": config.SNAPSHOT_SCHEMA_VERSION,
        "collected_at": "",
        "niap": {"pcl": [], "pps": [], "tds": [], "events": [], "news": [], "policies": []},  # fix #26: removed dead "cctls" key
        "cc_portal": {"news": [], "pps": [], "products": [], "communities": [], "publications": [], "pp_rss": []},
        "cctl_labs": {},
        "csfc":      {"pages": {}, "capability_package_headers": {}, "feeds": {}},
        "cc_crypto": {"pages": {}},
        "nato":      {"pages": {}, "cisco_added": [], "cisco_removed": []},
        "eucc":      {"pages": {}, "cisco_added": [], "cisco_removed": []},
        "nd_itc":    {"nit_rfis": [], "nit_rfis_archived": [],
                      "awl_entries": [], "awl_meta": []},
        "ietf_cnsa": {"documents": []},
        "ieee_pqc":  {"projects": []},
        "source_health": {},
    }

# ── Shared alert-firing logic ──────────────────────────────────────────────────────────────────────────
def _fire_alerts(diff: dict, emailer, delivery=None) -> None:
    """Send all notifications derived from a completed diff.

    Shared between run_daily() and run_merge() to avoid duplication.
    """
    if config.DRY_RUN and (delivery is None or not delivery.preview):
        return

    def send(name, *args, **kwargs):
        if delivery is None:
            return getattr(emailer, "send_" + name)(*args, **kwargs)
        if name == "cisco_cert_email":
            kwargs["day"] = delivery.data["date"]
        message = getattr(emailer, "build_" + name)(*args, **kwargs)
        stage = name
        if "source" in kwargs:
            stage = kwargs["source"] + "_" + name
        channel = "email" if name.endswith("_email") else "webex"
        if name == "source_health_email":
            channel = "operator"
        if name == "webhook_alert":
            channel = "webhook"
        if name == "cisco_cert_celebration":
            stage += "_webex"
        delivery.send(stage, message, channel)

    source_health = diff.get("source_health", {})
    def reached_threshold(health: dict) -> bool:
        failures = health.get("consecutive_failures", 0)
        return (
            health.get("status") in ("stale", "failed")
            and (
                failures == 3
                or (failures >= 7 and failures % 7 == 0)
            )
        )

    health_escalations = {}
    for domain, health in source_health.items():
        subcollections = health.get("subcollections", {})
        failed_subcollections = {
            key: subhealth for key, subhealth in subcollections.items()
            if subhealth.get("status") in ("stale", "failed")
        }
        if failed_subcollections:
            for key, subhealth in failed_subcollections.items():
                if reached_threshold(subhealth):
                    health_escalations[f"{domain}.{key}"] = {
                        **subhealth,
                        "label": f"{health.get('label', domain)} — {subhealth.get('label', key)}",
                    }
        elif reached_threshold(health):
            health_escalations[domain] = health
        # Per-feed health is reported separately from the domain status.
        for name, feed_health in health.get("feeds", {}).items():
            if reached_threshold(feed_health):
                health_escalations[f"{domain}.feed.{name}"] = {
                    **feed_health,
                    "label": feed_health.get("label") or f"{health.get('label', domain)} feed: {name}",
                }
    if health_escalations:
        log.warning(
            "%d source-health issue(s) reached a notification threshold.",
            len(health_escalations),
        )
        send("source_health_email", health_escalations)

    alerts = diff.get("alerts", [])
    niap = diff.get("niap", {})
    certs = {"niap": [item for item in niap.get("cisco_ndcpp", {}).get("added", [])
                      if item.get("status_sort", "Certified") == "Certified"]}
    certs["csfc"] = [a for a in alerts
                     if a.get("source") in ("CSfC Components List", "CSfC APL") and a.get("kind") in ("new", "new_cert")
                     and any(k in (a.get("vendor") or a.get("title") or "").lower()
                             for k in config.CISCO_VENDOR_KEYWORDS)]
    for source in ("nato", "eucc"):
        group = diff.get(source, {})
        if not group.get("baseline_reset"):
            certs[source] = group.get("cisco_added", [])
    # CSfC celebrations use the same records as the alerts. Exclude only
    # those rows so that another role with the same name can still alert.
    celebrated = {item.get("product_name") or item.get("title") or item.get("name")
                  for source, rows in certs.items() if source != "csfc" for item in rows}
    dedicated = {row.get("title") or row.get("policy_title") or row.get("pp_short_name")
                 for section in ("tds", "pps", "news", "events", "policies")
                 for kind, rows in niap.get(section, {}).items()
                 if kind == "added" or (section == "pps" and kind == "sunset_changes")
                 or (section in ("news", "events", "policies") and isinstance(rows, list))
                 for row in rows}
    generic = [a for a in alerts
               if (a not in certs["csfc"] if a.get("source") in ("CSfC Components List", "CSfC APL")
                   else a["title"] not in celebrated)]
    webex = [a for a in generic if a["title"] not in dedicated]
    if webex:
        send("webex_alert", webex)
    if alerts:
        send("webhook_alert", alerts)
    if generic:
        send("alert_email", generic)
    new_tds = niap.get("tds", {}).get("added", [])
    if new_tds:
        send("new_tds_webex", new_tds)
    for source, rows in certs.items():
        if rows:
            send("cisco_cert_celebration", rows, source=source)
            send("cisco_cert_email", rows, source=source)

    # -- NIAP PP changes (new PPs, sunset changes) --------------------------------
    new_pps = diff.get("niap", {}).get("pps", {}).get("added", [])
    pp_sunsets = diff.get("niap", {}).get("pps", {}).get("sunset_changes", [])
    if new_pps or pp_sunsets:
        log.info(
            "%d new PP(s), %d PP sunset change(s) — sending Webex notification...",
            len(new_pps), len(pp_sunsets),
        )
        send("new_pps_webex", new_pps, pp_sunsets)

    # -- NIAP announcement and policy content changes --------------------------
    # These are genuine source-content updates, not operational health warnings.
    # Collector failures remain internal-only via send_source_health_email().
    niap_content_changes = []
    niap_diff = diff.get("niap", {})
    for section, kinds in (
        ("news", ("added", "revised", "deactivated", "reactivated", "removed")),
        ("events", ("added", "revised", "deactivated", "reactivated", "removed")),
        ("policies", ("added", "revised", "archived", "reactivated", "removed")),
    ):
        for kind in kinds:
            for original in niap_diff.get(section, {}).get(kind, []):
                item = copy.deepcopy(original)
                item.setdefault("_change_kind", kind)
                item["_content_type"] = section
                niap_content_changes.append(item)
    if niap_content_changes:
        log.info(
            "%d NIAP announcement/policy content change(s) selected for Webex.",
            len(niap_content_changes),
        )
        send("niap_news_webex", niap_content_changes)

    # The daily status also covers changes that had no alert.
    if delivery is None:
        emailer.send_daily_status_email(diff)
    else:
        import reports
        status = reports.daily(diff, delivery.data["date"], delivery.stages, delivery.data.get("warnings", ()))
        delivery.send("daily_status_email", status, "operator")
        delivery.finish()

# ── Run modes ─────────────────────────────────────────────────────────────────────────────────────
def _prior(day):
    return max((p for p in Path(config.SNAPSHOT_DIR).glob("????-??-??.json")
                if p.stem < str(day)), default=None)


def _prepare_diff(old, snapshot, day):
    import differ
    import pulse_events as pe
    import reports
    baseline = _diff_baseline_with_recoveries(old, snapshot) if old else snapshot
    # The issue intake owns manual notifications and writes a separate event
    # record. Its in-place snapshot edit must not trigger a second celebration
    # when a daily comparison is rebuilt from saved snapshots.
    if old and snapshot.get("nato", {}).get("captured_at") and "nato" in config.MANUAL_DOMAINS:
        baseline = {**baseline, "nato": snapshot["nato"]}
    diff = differ.compute_diff(baseline, snapshot)
    if not old:
        # Baseline every domain, including manually maintained data.
        def without_changes(obj):
            if isinstance(obj, list):
                return []
            if isinstance(obj, dict):
                return {k: without_changes(v) for k, v in obj.items()}
            return obj
        for key in DOMAIN_KEYS:
            diff[key] = without_changes(diff.get(key, {}))
        diff["alerts"] = []
    reports.prioritize(diff, pe.events(diff, str(day)))
    return diff


def _render(diff, dest):
    import dashboard
    import pulse_events as pe
    Path(dest).mkdir(parents=True, exist_ok=True)
    warnings = dashboard.render_dashboard(diff, output_dir=str(dest))
    pe.write_feeds(diff["_view"], dest)
    return warnings


def _publish_daily(day, snapshot, diff, receipt, output_dir=None):
    import emailer
    import pulse_events as pe
    latest = _prior(date.max)
    dest = output_dir or config.DASHBOARD_DIR
    redraw_latest = latest is not None and latest.stem > str(day)
    diff["_view"] = pe.view(snapshot, str(day), diff, persist=True,
                            include_catalog=not redraw_latest and receipt.stages.get("render") != "complete")
    _rotate_old_files()

    def render():
        # A past notification must never rewind the dashboard. Save warnings
        # with the render result so an email retry describes that same page.
        warnings = run_redash(dest) if redraw_latest else _render(diff, dest)
        if warnings:
            receipt.data["warnings"] = list(warnings)

    receipt.step("render", render, local=True)
    _fire_alerts(diff, emailer, receipt)


def _finish_collection(snapshot, today_path, missing=(), output_dir=None):
    import collector
    import pulse_events as pe
    from delivery import Delivery
    day = date.fromisoformat(Path(today_path).stem)
    previous = _prior(day)
    old = pe.read(previous) if previous else None
    _apply_source_health(snapshot, old, collection_errors=set(missing))
    collector.validate_snapshot(snapshot)
    diff = _prepare_diff(old, snapshot, day)
    receipt = Delivery(day, "daily")
    receipt.step("snapshot", lambda: pe.save(today_path, snapshot), local=True)
    receipt.step("comparison", lambda: pe.save(diff_path(day), diff), local=True)
    _publish_daily(day, snapshot, diff, receipt, output_dir)


def run_daily(output_dir: str = None) -> None:
    """Collect all domains, including manual nato and eucc, with a shared first-run baseline."""
    _setup_logging()
    if config.DRY_RUN:
        return run_preview(None, output_dir or "preview")
    import collector
    path = snapshot_path()
    if Path(path).exists():
        if os.getenv("CC_APPROVED_SOURCES"):
            raise SystemExit("Already collected today. Submit approvals before the next UTC day's scheduled collection.")
        log.info("Daily snapshot already exists. Use resume for incomplete stages.")
        return
    _finish_collection(collector.collect_all(validate=False), path, output_dir=output_dir)


def run_merge(partial_dir: str = "snapshots/partial", output_dir: str = None) -> None:
    """Assemble a full snapshot from per-domain partial JSONs, then diff and alert.

    This is the merge step for the GitHub Actions matrix workflow (issue #20).
    Each matrix job runs `python collector.py --domain <name>` which writes
    `snapshots/partial/<name>.json`.  Once all matrix jobs complete, the
    downstream merge-and-notify job calls `python main.py --merge` to:

    1. Read every <partial_dir>/<domain>.json file.
    2. Assemble them into a full snapshot (same structure as collect_all()).
    3. Validate with collector.validate_snapshot().
    4. Save YYYY-MM-DD.json in the configured snapshot directory.
    5. Diff, render dashboard, fire alerts.

    Missing or suspiciously empty domains use last-known-good data when it is
    available, so a single slow/failed collector does not create false removal
    events. Source health metadata keeps that degraded state visible.
    """
    _setup_logging()
    if config.DRY_RUN:
        return run_preview(None, output_dir or "preview")
    import collector

    log.info("=" * 55)
    log.info("CC Pulse merge run — %s", datetime.now(timezone.utc).isoformat())
    log.info("=" * 55)

    today_path = snapshot_path()
    if os.path.exists(today_path):
        if os.getenv("CC_APPROVED_SOURCES"):
            raise SystemExit("Already collected today. Submit approvals before the next UTC day's scheduled collection.")
        log.warning(
            "Today's snapshot already exists at %s — skipping merge "
            "to avoid duplicate diff.",
            today_path,
        )
        sys.exit(0)

    domains = list(collector.DOMAIN_COLLECTORS.keys())
    domain_data: dict = {}
    missing: list = []
    for domain in domains:
        path = os.path.join(partial_dir, f"{domain}.json")
        if os.path.exists(path):
            try:
                domain_data[domain] = _load_json(path)
                log.info("[Merge] Loaded partial: %s (%d bytes)", path, os.path.getsize(path))
            except Exception as exc:
                log.error("[Merge] Failed to load %s: %s — using empty fallback.", path, exc)
                domain_data[domain] = {}
                missing.append(domain)
        else:
            log.warning("[Merge] Partial file not found: %s — using empty fallback.", path)
            domain_data[domain] = {}
            missing.append(domain)

    if missing:
        log.warning("[Merge] %d domain(s) missing/failed: %s", len(missing), missing)

    new_snap = {
        "schema_version": config.SNAPSHOT_SCHEMA_VERSION,
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "niap":      domain_data.get("niap", {}),
        "cc_portal": domain_data.get("cc_portal", {}),
        "cctl_labs": domain_data.get("cctl_labs", {}),
        "csfc":      domain_data.get("csfc", {}),
        "cc_crypto": domain_data.get("cc_crypto", {}),
        # Manual-only domain: no partial file exists; _apply_source_health
        # carries the stored baseline forward from the prior snapshot.
        "nato":      domain_data.get("nato", {}),
        "eucc":      domain_data.get("eucc", {}),
        "nd_itc":    domain_data.get("nd_itc", {}),
        "ietf_cnsa": domain_data.get("ietf_cnsa", {}),
        "ieee_pqc":  domain_data.get("ieee_pqc", {}),
    }

    _finish_collection(new_snap, today_path, missing, output_dir)


def _weekly_messages(day, snapshot, receipt, archive=None):
    import reports
    title, body, markdown = reports.weekly(day, snapshot, archive)
    receipt.send("weekly_email", (title, body), "operator")
    receipt.send("weekly_webex", markdown, "webex")
    receipt.send("weekly_webhook", markdown, "webhook")
    receipt.finish()


def run_weekly(day=None, resume=False):
    _setup_logging()
    import pulse_events as pe
    from delivery import Delivery
    day = day or datetime.now(timezone.utc).date()
    if config.DRY_RUN:
        return run_preview(None, "preview")
    latest = _prior(day + timedelta(days=1))
    if not latest:
        raise SystemExit("No saved snapshot available for this week.")
    # A late manual run and the Monday schedule share a single receipt.
    monday = day - timedelta(days=day.weekday())
    receipt = Delivery(monday, "weekly", resume=resume)
    _weekly_messages(day, pe.read(latest), receipt)


def run_resume(day, mode):
    import pulse_events as pe
    from delivery import Delivery
    if mode == "weekly":
        return run_weekly(day, resume=True)
    path = Path(config.SNAPSHOT_DIR) / f"{day}.json"
    if not path.exists():
        raise SystemExit("No saved snapshot to resume.")
    receipt = Delivery(day, "daily", resume=True)
    snapshot = pe.read(path)
    receipt.step("snapshot", lambda: None, local=True)
    diff_file = Path(diff_path(day))
    if diff_file.exists():
        diff = pe.read(diff_file)
    else:
        previous = _prior(day)
        if not previous:
            raise SystemExit("Missing comparison and prior baseline. No messages sent.")
        diff = _prepare_diff(pe.read(previous), snapshot, day)
    receipt.step("comparison", lambda: pe.save(diff_file, diff), local=True)
    _publish_daily(day, snapshot, diff, receipt)


def run_preview(requested=None, output_dir="preview"):
    """Replay accepted snapshots or collect afresh. The only writes go into a preview folder."""
    _setup_logging()
    config.DRY_RUN = True
    import collector
    import emailer
    import pulse_events as pe
    import reports
    from delivery import Delivery
    dest = Path(output_dir).resolve()
    store = Path(config.SNAPSHOT_DIR).resolve()
    for protected in (store, Path(config.DIFF_DIR).resolve(), Path(config.DASHBOARD_DIR).resolve(),
                      Path(".git").resolve(), Path(__file__).parent.resolve()):
        if protected == dest or protected.is_relative_to(dest) or (
                protected != Path(__file__).parent.resolve() and dest.is_relative_to(protected)):
            raise SystemExit("Choose a dedicated preview directory outside production data and docs.")
    if dest.exists() and any(p.is_symlink() for p in dest.iterdir()):
        raise SystemExit("Choose a preview directory without symlinks.")
    day = requested or datetime.now(timezone.utc).date()
    previous = _prior(day)
    old = pe.read(previous) if previous else None
    if requested:
        path = store / f"{day}.json"
        if not path.exists():
            raise SystemExit("No saved snapshot for that date. Use a date in the retained snapshot window.")
        snapshot = pe.read(path)
    else:
        snapshot = collector.collect_all(validate=False)
        _apply_source_health(snapshot, old)
        collector.validate_snapshot(snapshot)
    original = Path(config.DIFF_DIR) / f"{day}_diff.json"
    saved = pe.read(original) if original.exists() else None
    if requested and not old and saved is None:
        raise SystemExit("Replay needs a previous snapshot or saved comparison.")
    recomputed = bool(old or not saved)
    diff = _prepare_diff(old, snapshot, day) if recomputed else copy.deepcopy(saved)
    archive = pe.history(str(day))
    data = pe.view(snapshot, str(day), diff, archive=archive, include_catalog=True)
    diff["_view"] = data
    warnings = _render(diff, dest)
    daily, weekly = (Delivery(day, mode, preview=True) for mode in ("daily", "weekly"))
    if warnings:
        daily.data["warnings"] = list(warnings)
    _fire_alerts(diff, emailer, daily)
    _weekly_messages(day, snapshot, weekly, archive)
    files = []
    messages = []
    # Never leave a previous day's optional email on display after a quiet run.
    manifest = dest / ".cc-pulse-emails.json"
    earlier = pe.read(manifest) if manifest.exists() else []
    def local_links(content):
        # Keep the actual Markdown intact. Only the clickable preview links use local files.
        return content.replace('href="' + pe.DASHBOARD, 'href="cc_dashboard.html')
    for name, item in {**daily.messages, **weekly.messages}.items():
        if name.endswith("_email"):
            filename = name + ".html"
            (dest / filename).write_text(local_links(item[1]), encoding="utf-8")
            files.append((filename, name.replace("_", " ").title()))
        elif "webex" in name:
            messages.append(f"<h2>{reports.esc(name.replace('_', ' ').title())}</h2>"
                            + local_links(reports.webex_preview(item)))
    generated = [name for name, _ in files]
    for name in earlier:
        if name not in generated and re.fullmatch(r"[a-z_]+_email\.html", name):
            (dest / name).unlink(missing_ok=True)
    pe.save(manifest, generated)
    if not any("webex" in k for k in daily.messages):
        messages.insert(0, "<p>No daily team Webex message would be sent.</p>")
    (dest / "webex-preview.html").write_text(reports.page("Webex preview · " + str(day), "".join(messages)), encoding="utf-8")
    current = {e["id"]: e for e in pe.events(diff, str(day))}
    prior = {e["id"]: e for e in pe.events(saved or {}, str(day))}
    subtitle = f"Recomputed against {previous.stem}." if previous else "No earlier snapshot. Using saved changes or a first baseline."
    comparison = f"<p>{subtitle} {len(current)} changes · {len(diff.get('alerts', []))} priority alerts.</p>"
    if saved is not None:
        different = [e for key, e in current.items() if key in prior and prior[key] != e]
        comparison += (f'<p>Saved production comparison · {len(prior)} distinct changes · '
                       f'{len(saved.get("alerts", []))} alerts.</p>')
        for label, rows in (("Only in the new comparison", [e for k, e in current.items() if k not in prior]),
                            ("Only in the saved comparison", [e for k, e in prior.items() if k not in current]),
                            ("Changed details", different)):
            comparison += f"<h3>{label} · {len(rows)}</h3>" + (reports._event_list(rows) if rows else "")
    else:
        comparison += "<p>No saved production comparison for this date.</p>"
    (dest / "daily-summary.html").write_text(reports.page("Changes · " + str(day),
        local_links(comparison + reports._event_list(data["today"]))), encoding="utf-8")
    links = [('cc_dashboard.html', 'Open the dashboard'), ('daily-summary.html', 'Compare with production'),
             ('webex-preview.html', 'Preview Webex'), *files]
    nav = "".join(f'<p><a style="color:#22D3EE" href="{url}">{title}</a></p>' for url, title in links)
    body = ("<p>Local preview only. Nothing was sent or published. Dashboard links open this local copy. Source links open the issuing site.</p>"
            + nav + local_links(comparison))
    (dest / "index.html").write_text(reports.page(f"CC Pulse preview · {day}", body), encoding="utf-8")
    log.info("Preview ready at %s", dest / "index.html")


def run_bootstrap() -> None:
    """Collect the initial snapshot without producing a diff."""
    _setup_logging()
    if Path(config.SNAPSHOT_DIR).exists() and _prior(date.max):
        raise SystemExit("Bootstrap requires an empty store. Existing snapshots retained.")
    import collector

    log.info("Bootstrap mode — collecting initial snapshot (no diff).")
    try:
        snap = collector.collect_all()
    except collector.SanityError as exc:
        log.error("Bootstrap rejected by sanity check: %s", exc)
        sys.exit(1)

    path = snapshot_path()
    _save_json(snap, path)
    log.info("Bootstrap complete. Snapshot at %s", path)
    log.info("Run the daily job tomorrow to get your first diff.")

def run_redash(output_dir: str = None) -> tuple[str, ...]:
    """Re-render the dashboard and rolling feeds without delivery."""
    import pulse_events as pe
    import glob as _glob

    diffs = sorted(_glob.glob(os.path.join(config.DIFF_DIR, "*_diff.json")))
    if not diffs:
        log.error("No diff files found in %s. Check the data checkout and CC_DIFF_DIR (docs/OPERATIONS.md).", config.DIFF_DIR)
        sys.exit(1)

    dest = output_dir or config.DASHBOARD_DIR
    latest = diffs[-1]
    log.info("[Redash] Loading diff from %s", latest)
    diff = _load_json(latest)
    day = Path(latest).name[:10]
    snapshot = pe.read(Path(config.SNAPSHOT_DIR) / f"{day}.json")
    # A manual capture may postdate the last scheduled comparison. Never
    # advance the dashboard clock to a malformed or future capture date.
    as_of = max(day, pe.nato_capture(snapshot, str(datetime.now(timezone.utc).date())))
    diff["_view"] = pe.view(snapshot, as_of, include_catalog=True)
    warnings = _render(diff, dest)
    log.info("[Redash] Dashboard re-rendered to %s from %s", dest, latest)
    return warnings

def main() -> None:
    parser = argparse.ArgumentParser(
        description="CC Pulse — Common Criteria monitoring engine"
    )
    parser.add_argument(
        "--weekly",
        action="store_true",
        help="Send weekly email digest from stored daily diffs",
    )
    parser.add_argument(
        "--bootstrap",
        action="store_true",
        help="Collect initial snapshot only (no diff)",
    )
    parser.add_argument(
        "--readme",
        action="store_true",
        help="Post the pinned README/info message to Webex (then pin it manually)",
    )
    parser.add_argument(
        "--redash",
        action="store_true",
        help="Re-render dashboard from the latest stored diff (no collection)",
    )
    parser.add_argument(
        "--staging",
        action="store_true",
        help="Rebuild the dashboard and feeds under preview/staging/ from saved data without delivery",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help=(
            "Assemble full snapshot from snapshots/partial/*.json (written by "
            "matrix collect jobs), then diff, render dashboard, and send alerts. "
            "Used by the merge-and-notify Actions job."
        ),
    )
    parser.add_argument("--preview", action="store_true", help="Isolated collection or replay without delivery")
    parser.add_argument("--date", type=date.fromisoformat, help="Saved UTC day for replay or resume")
    parser.add_argument("--output-dir", default="preview")
    parser.add_argument("--resume", action="store_true", help="Recover missing stages for one saved date")
    parser.add_argument("--mode", choices=("daily", "weekly"), default="daily")
    args = parser.parse_args()
    if sum([args.preview, args.weekly, args.bootstrap, args.readme, args.redash,
            args.staging, args.merge, args.resume]) > 1:
        parser.error("Choose one operation")
    if args.date and not (args.preview or args.resume):
        parser.error("--date requires --preview or --resume")
    if args.resume and (not args.date or config.DRY_RUN):
        parser.error("Resume needs a date and live mode")
    if args.preview or (config.DRY_RUN and not (args.redash or args.staging or args.readme)):
        return run_preview(args.date, args.output_dir)
    if args.resume:
        return run_resume(args.date, args.mode)

    if args.readme:
        _setup_logging()
        _, _, _, emailer = _imports()
        if not config.DRY_RUN and not emailer.send_readme_message():
            raise SystemExit("Webex guide delivery was not confirmed.")
    elif args.staging:
        run_redash(output_dir=config.STAGING_DIR)
    elif args.redash:
        run_redash()
    elif args.bootstrap:
        run_bootstrap()
    elif args.weekly:
        run_weekly()
    elif args.merge:
        run_merge()
    else:
        run_daily()

if __name__ == "__main__":
    main()
