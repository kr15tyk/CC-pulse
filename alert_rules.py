"""Shared priority categories and conservative grouping of document revisions."""
from __future__ import annotations

import re
from collections import defaultdict


CATEGORIES = ("Cisco activity", "Certification and standards", "Industry intelligence")
CISCO_KINDS = ("archived", "removed", "left evaluation", "updated", "evaluation", "new", "certified")


def alert_title(alert):
    """Distinguish same-title NIAP decisions without changing the saved source title."""
    title = alert.get("title", "")
    record = alert.get("record_id")
    if alert.get("source") == "NIAP TD" and record and str(record) not in title:
        return f"{record} — {title}"
    return title


def classification(alert):
    """Use the event's identity before topic labels, including for older saved alerts."""
    if alert.get("category") in CATEGORIES:
        return alert["category"]
    if alert.get("competitor"):
        return CATEGORIES[2]
    reason = alert.get("reason", "")
    terms = {term.casefold() for term in alert.get("matched_keywords", [])}
    if (reason in ("Cisco activity", "Cisco listing changed") or "cisco" in terms
            or re.search(r"\bcisco\b", f"{alert.get('vendor', '')} {alert.get('title', '')}", re.I)):
        return CATEGORIES[0]
    if (reason == "Standards update" or alert.get("source", "").startswith((
            "NIAP TD", "NIAP PP", "NIAP Protection", "NIAP Policies", "CC Portal PPs",
            "CSfC Component Selections", "CSfC Capability Package", "CSfC: cap_packages",
            "CSfC: schedule", "CSfC Documents", "CC Crypto", "ND-iTC", "ND iTC",
            "IETF", "IEEE", "EUCC Requirements"))
            or any(t.startswith(("fips ", "sp 800-", "rfc ", "fcs_", "mod_", "pkg_", "pp-module",
                                 "cnsa", "pqc", "ccdb-", "cpp_")) for t in terms)
            or terms.intersection({"ndcpp", "pp_app", "ml-kem", "ml-dsa", "slh-dsa", "post-quantum",
                                   "quantum-resistant", "algorithm transition", "802.11bt", "tls 1.3",
                                   "ssh", "lms", "xmss", "protection profile", "cnssp 15"})):
        return CATEGORIES[1]
    return CATEGORIES[2]


def _document_version(title, labels):
    # Only identify the document named at the start. A paragraph may also
    # mention other packages which must not be folded into this revision.
    text = re.sub(r"\s+\([A-Z]{2,10}\)", "", title)
    text = " ".join(text.split()).casefold()
    text = re.sub(r"^(?:download\s+)?(?:the\s+)?(?:csfc\s+)?", "", text)
    for label in labels:
        match = re.match(re.escape(label.casefold()) + r"\s+(?:v(?:ersion)?\s*)?(\d+(?:\.\d+)+)\b", text)
        if match:
            return label, match[1]
    return None, None


def group_csfc_revisions(alerts, labels):
    """Combine only clear before/after references to one known versioned document."""
    groups = defaultdict(list)
    for i, alert in enumerate(alerts):
        if alert["source"] == "CSfC: cap_packages" and alert["kind"] in ("new", "removed"):
            label, version = _document_version(alert["title"], labels)
        elif alert["source"] == "CSfC Capability Package" and alert["kind"] == "updated":
            label, version = (alert["title"] if alert["title"] in labels else None), None
        else:
            continue
        if label and alert.get("event_id"):
            groups[(alert["date"], label)].append((i, alert, version))

    result = dict(enumerate(alerts))
    for (_, label), rows in groups.items():
        old = {v for _, a, v in rows if a["kind"] == "removed"}
        new = {v for _, a, v in rows if a["kind"] == "new"}
        if len(old) != 1 or len(new) != 1 or old == new:
            continue
        if sum(a["kind"] == "updated" for _, a, _ in rows) > 1:
            continue
        # Prefer the explicitly monitored document, then the new download link.
        current = [a for _, a, _ in rows if a["kind"] != "removed"]
        primary = max(current, key=lambda a: (a["kind"] == "updated", ".pdf" in a.get("url", "").lower()))
        others = [a["event_id"] for _, a, _ in rows if a is not primary]
        for index, _, _ in rows:
            del result[index]
        result[rows[0][0]] = dict(primary, source="CSfC Capability Package", title=label, kind="updated",
            detail=f"Version {next(iter(old))} → {next(iter(new))} · {len(rows)} related changes in Activity",
            reason="Document revision", related_event_ids=others,
            matched_keywords=sorted({term for _, a, _ in rows for term in a.get("matched_keywords", [])}))
    return list(result.values())
