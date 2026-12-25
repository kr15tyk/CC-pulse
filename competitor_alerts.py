"""Optional team alerts for selected vendor milestones. No subscriptions or delivery here."""

import re

from priority_terms import matches

# Keep these aliases aligned with dashboard_templates/competitors.js. Dashboard
# preferences live in the browser and never enable the team notification rules.
DEFAULT_VENDORS = ("Fortinet", "Juniper", "HPE Aruba", "Palo Alto Networks")
_ALIASES = (
    (r"Cisco(?:$| Systems\b)", "Cisco"),
    (r"(?:HPE )?Juniper(?: |,|$)", "Juniper"),
    (r"Fortinet(?:,|$)", "Fortinet"),
    (r"Palo Alto Networks\b", "Palo Alto Networks"),
    (r"(?:HPE Aruba$|HPE Aruba Networking|Aruba, a Hewlett Packard Enterprise Company)\b", "HPE Aruba"),
    (r"SonicWall(?:,|$)", "SonicWall"),
    (r"Red Hat(?:,|$)", "Red Hat"),
    (r"Arista Networks\b", "Arista Networks"),
)


def brand(vendor):
    name = " ".join((vendor or "").split())
    if name.casefold() in ("", "unknown", "n/a"):
        return ""
    for pattern, family in _ALIASES:
        if re.match(pattern, name, re.I):
            return family
    return name


def _milestone(event):
    source, kind = event["source"], event["kind"]
    if source == "NIAP PCL":
        if kind == "evaluation":
            return "Entered evaluation"
        if kind == "certified":
            return "NIAP certification"
    if source == "CSfC APL" and event.get("role"):
        return {"new": "CSfC role added", "removed": "CSfC role removed"}.get(kind)
    # History can combine a Portal removal and a NIAP archive for the same VID.
    portal_removal = source == "CC Portal Products" and kind == "removed"
    merged = source == "NIAP PCL" and kind == "archived" and event.get("related_url")
    if (portal_removal or merged) and event.get("archive_timing") == "before":
        return "Left CC Portal before the listed archive date"
    # A new Portal listing alone does not establish a new certification.
    return None


def _profiles(event):
    if event["kind"] != "certified":
        return []
    import config

    names = (name.strip() for name in event.get("profile", "").split(","))
    return [name for name in dict.fromkeys(names) if matches(name, config.NIAP_PQC_PP_PATTERNS)]


def candidates(entries, existing_alerts, vendors=()):
    """Return only additional priority items for the explicitly selected vendors."""
    selected = {brand(v).casefold() for v in vendors} - {"", "cisco"}
    if not selected:
        return []
    seen = set()
    for alert in existing_alerts:
        seen.add(alert.get("event_id"))
        seen.update(alert.get("related_event_ids", ()))
    result = []
    for event in entries:
        if event["id"] in seen or "cisco" in event.get("tags", ()):
            continue
        vendor = brand(event.get("vendor"))
        if vendor.casefold() not in selected or not (milestone := _milestone(event)):
            continue
        seen.add(event["id"])
        profiles = _profiles(event)
        role = event.get("role", "")
        title = event["title"]
        if not title.casefold().startswith(vendor.casefold()):
            title = f"{vendor} · {title}"
        if role:
            title += f" · {role}"
        detail = event.get("detail", "")
        if profiles:
            detail = " · ".join(filter(None, (detail, "Monitored profiles · " + ", ".join(profiles))))
        result.append(dict(
            source=event["source"], kind=event["kind"], title=title, vendor=event["vendor"],
            competitor=vendor, role=role, detail=detail, url=event["url"], date=event["date"],
            event_id=event["id"], record_id=event.get("product_id", ""),
            tab="history", reason=f"Competitor · {milestone}",
            matched_keywords=[], monitored_profiles=profiles,
        ))
    return result
