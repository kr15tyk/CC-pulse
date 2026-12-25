"""Render CC Pulse's standalone HTML dashboard.

The shared event view supplies the daily cards, searchable history, Cisco
listings, milestones and trends. The production runner publishes RSS from the
same view. Legacy callers without a view still receive a daily page and feed.
"""
import glob
import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape as xml_escape

from jinja2 import Environment, FileSystemLoader

import config
from alert_rules import alert_title, classification

log = logging.getLogger(__name__)


def _load_recent_diffs(n: int = 7) -> list:
    """Load the most recent N daily diff files for sparkline data."""
    pattern = os.path.join(config.DIFF_DIR, "*_diff.json")
    paths = sorted(glob.glob(pattern))[-n:]
    diffs = []
    for p in paths:
        try:
            with open(p, encoding="utf-8") as fh:
                diffs.append(json.load(fh))
        except Exception:
            pass
    return diffs



def _build_history(n: int = 90) -> list:
    """Scan the last N days of diffs and extract curated history entries.

    Each entry is a dict with:
      date      - YYYY-MM-DD string
      category  - one of: cisco_cert, cisco_archived, pp_new, pp_removed,
                          td_new, nato_cisco, eucc_cisco, in_eval_new,
                          in_eval_removed, csfc_change, pcl_cert
      kind      - 'new' | 'removed' | 'updated'
      title     - human-readable one-liner
      detail    - optional sub-text (lab, PPs, etc.)
      url       - optional link
    Returned sorted newest-first.
    """
    pattern = os.path.join(config.DIFF_DIR, "*_diff.json")
    paths = sorted(glob.glob(pattern))[-n:]
    entries = []

    for p in paths:
        try:
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        date = (d.get("period_end") or "")[:10]
        if not date:
            continue
        niap = d.get("niap", {})

        # Cisco NDcPP new certifications
        for item in niap.get("cisco_ndcpp", {}).get("added", []):
            name = item.get("product_name") or item.get("name") or "Unknown product"
            vendor = item.get("vendor_id_name") or "Cisco"
            cert_date = (item.get("certification_date") or "")[:10]
            lab = item.get("assigned_lab_name") or ""
            pps = ", ".join(
                pp.get("pp_short_name", "") for pp in item.get("protection_profiles") or []
            )
            pid = item.get("product_id") or item.get("v_id") or ""
            url = f"https://www.niap-ccevs.org/products/{pid}" if pid else "https://www.niap-ccevs.org/products"
            entries.append({
                "date": date, "category": "cisco_cert", "kind": "new",
                "title": f"{vendor} — {name}",
                "detail": f"Certified {cert_date} · {lab}{(' · ' + pps) if pps else ''}",
                "url": url,
            })

        # Cisco NDcPP newly archived
        for item in niap.get("cisco_ndcpp", {}).get("newly_archived", []):
            name = item.get("product_name") or "Unknown product"
            entries.append({
                "date": date, "category": "cisco_archived", "kind": "removed",
                "title": f"Archived: {name}",
                "detail": "",
                "url": "https://www.niap-ccevs.org/",
            })

        # New Protection Profiles
        for pp in niap.get("pps", {}).get("added", []):
            entries.append({
                "date": date, "category": "pp_new", "kind": "new",
                "title": f"New PP: {pp.get('pp_short_name') or pp.get('pp_name') or '?'}",
                "detail": pp.get("pp_name") or "",
                "url": f"https://www.niap-ccevs.org/Profile/PP.cfm?id={pp.get('pp_id','')}" if pp.get("pp_id") else "https://www.niap-ccevs.org/",
            })

        # Removed / sunsetted PPs
        for pp in niap.get("pps", {}).get("removed", []):
            entries.append({
                "date": date, "category": "pp_removed", "kind": "removed",
                "title": f"Removed PP: {pp.get('pp_short_name') or pp.get('pp_name') or '?'}",
                "detail": pp.get("pp_name") or "",
                "url": "https://www.niap-ccevs.org/",
            })

        for kind in ("revised", "content_changes"):
            for pp in niap.get("pps", {}).get(kind, []):
                changed = pp.get("changed_fields", [])
                old_values = pp.get("old_values", {})
                new_values = pp.get("new_values", {})
                comparisons = []
                for field in changed:
                    if field in old_values or field in new_values:
                        old_value = old_values.get(field)
                        new_value = new_values.get(field, pp.get(field))
                        comparisons.append(
                            f"{field.replace('_', ' ')}: {old_value or '∅'} → {new_value or '∅'}"
                        )
                detail = " · ".join(comparisons) or ", ".join(changed) or "published document changed"
                entries.append({
                    "date": date, "category": "pp_new", "kind": "updated",
                    "title": f"Revised PP: {pp.get('pp_short_name') or pp.get('pp_name') or '?'}",
                    "detail": detail,
                    "url": pp.get("document_url") or "https://www.niap-ccevs.org/protection-profiles",
                })

        # New Technical Decisions
        for td in niap.get("tds", {}).get("added", []):
            entries.append({
                "date": date, "category": "td_new", "kind": "new",
                "title": f"New TD: {td.get('identifier') or td.get('td_id') or '?'}",
                "detail": td.get("pp_short_name") or td.get("title") or "",
                "url": f"https://www.niap-ccevs.org/technical-decisions/{td.get('identifier') or td.get('td_id') or ''}",
            })

        # NIAP announcements, events, and policy-letter changes
        for section, kinds in (
            ("news", ("added", "revised", "deactivated", "reactivated", "removed")),
            ("events", ("added", "revised", "deactivated", "reactivated", "removed")),
            ("policies", ("added", "revised", "archived", "reactivated", "removed")),
        ):
            for change_kind in kinds:
                for item in niap.get(section, {}).get(change_kind, []):
                    title = (
                        item.get("title") or item.get("policy_title")
                        or item.get("name") or f"NIAP {config.niap_section_label(section)}"
                    )
                    entries.append({
                        "date": date,
                        "category": f"niap_{section}",
                        "kind": (
                            "new" if change_kind in ("added", "reactivated")
                            else "removed" if change_kind in ("removed", "deactivated", "archived")
                            else "updated"
                        ),
                        "title": f"NIAP {config.niap_section_label(section)} {change_kind}: {title}",
                        "detail": "",
                        "url": item.get("url") or item.get("link") or (
                            "https://www.niap-ccevs.org/policies"
                            if section == "policies" else
                            "https://www.niap-ccevs.org/announcements"
                        ),
                    })

        # NATO NIAPCL Cisco additions
        for item in d.get("nato", {}).get("cisco_added", []):
            name = item.get("name") or item.get("raw_text", "")[:80] or "Unknown"
            entries.append({
                "date": date, "category": "nato_cisco", "kind": "new",
                "title": f"NATO NIAPCL: {name}",
                "detail": item.get("manufacturer") or "",
                "url": item.get("link") or "https://www.ia.nato.int/",
            })

        # EUCC Cisco additions
        for item in d.get("eucc", {}).get("cisco_added", []):
            name = item.get("name") or item.get("text", "")[:80] or "Unknown"
            entries.append({
                "date": date, "category": "eucc_cisco", "kind": "new",
                "title": f"EUCC: {name}",
                "detail": "",
                "url": item.get("href") or "https://certification.enisa.europa.eu/",
            })

        # NIAP PCL all-cert additions (non-Cisco, Cisco already covered above)
        for item in niap.get("pcl_all", {}).get("added", []):
            # Skip if already captured as Cisco NDcPP
            vendor = (item.get("vendor_id_name") or "").lower()
            pid = str(item.get("product_id") or "")
            cisco_pids = {str(c.get("product_id") or "") for c in niap.get("cisco_ndcpp", {}).get("added", [])}
            if pid in cisco_pids:
                continue
            name = item.get("product_name") or "Unknown"
            cert_date = (item.get("certification_date") or "")[:10]
            lab = item.get("assigned_lab_name") or ""
            pps = ", ".join(
                pp.get("pp_short_name", "") for pp in item.get("protection_profiles") or []
            )
            url = f"https://www.niap-ccevs.org/products/{pid}" if pid else "https://www.niap-ccevs.org/products"
            entries.append({
                "date": date, "category": "pcl_cert", "kind": "new",
                "title": f"{item.get('vendor_id_name') or 'Unknown'} — {name}",
                "detail": f"Certified {cert_date}{(' · ' + lab) if lab else ''}{(' · ' + pps) if pps else ''}",
                "url": url,
            })

        # CSfC component selection changes
        for sel_name, sel_data in d.get("csfc", {}).get("selection_links", {}).items():
            if sel_data.get("changed"):
                entries.append({
                    "date": date, "category": "csfc_change", "kind": "updated",
                    "title": f"CSfC Selection updated: {sel_name}",
                    "detail": "",
                    "url": "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Components-List/",
                })

        # CSfC Components List and Announcements changes
        for page_key in ("apl", "announcements"):
            page_diff = d.get("csfc", {}).get("pages", {}).get(page_key, {})
            for kind in ("added", "removed", "updated"):
                for item in page_diff.get(kind, []):
                    label = "Component" if page_key == "apl" else "Announcement"
                    if kind == "updated":
                        change_kind = "updated"
                        title = f"CSfC {label} updated: {(item.get('text') or '')[:80]}"
                    else:
                        change_kind = "new" if kind == "added" else "removed"
                        title = f"CSfC {label}: {(item.get('text') or '')[:80]}"
                    entries.append({
                        "date": date,
                        "category": "csfc_change",
                        "kind": change_kind,
                        "title": title,
                        "detail": "",
                        "url": item.get("href") or (
                            "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Components-List/"
                            if page_key == "apl" else
                            "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Announcements/"
                        ),
                    })

        for kind in ("added", "removed", "updated"):
            for document in d.get("csfc", {}).get("documents", {}).get(kind, []):
                entries.append({
                    "date": date, "category": "csfc_change", "kind": kind,
                    "title": f"CSfC capability package {kind}: {document.get('label') or document.get('key', '')}",
                    "detail": "full-document fingerprint",
                    "url": document.get("url") or document.get("old_url") or "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Capability-Packages/",
                })

        for kind in ("added", "removed", "updated"):
            for document in d.get("ietf_cnsa", {}).get(kind, []):
                entries.append({
                    "date": date, "category": "pp_new", "kind": kind,
                    "title": f"IETF CNSA {kind}: {document.get('title') or document.get('name', '')}",
                    "detail": ", ".join(document.get("changed_fields", [])),
                    "url": document.get("document_url") or "https://datatracker.ietf.org/",
                })
        for project in d.get("ieee_pqc", {}).get("updated", []):
            entries.append({
                "date": date, "category": "pp_new", "kind": "updated",
                "title": f"IEEE {project.get('project', 'P802.11bt')} milestone",
                "detail": f"{project.get('old_draft', '')} → {project.get('draft', '')}",
                "url": project.get("timeline_url") or "https://www.ieee802.org/11/Reports/802.11_Timelines.htm",
            })

    # Sort newest-first
    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries

def _section_daily_counts(diffs: list, section_key: str) -> list:
    """Return per-section change counts for the last N days (for sparkline)."""
    counts = []
    for d in diffs:
        n = 0
        if section_key == "niap_pp":
            pps = d.get("niap", {}).get("pps", {})
            n = (len(pps.get("added", [])) + len(pps.get("removed", [])) +
                 len(pps.get("sunset_changes", [])) + len(pps.get("status_changes", [])) +
                 len(pps.get("revised", [])) + len(pps.get("content_changes", [])))
        elif section_key == "niap_td":
            tds = d.get("niap", {}).get("tds", {})
            n = len(tds.get("added", [])) + len(tds.get("removed", []))
        elif section_key == "niap_news":
            niap = d.get("niap", {})
            n = sum(
                len(niap.get(section, {}).get(kind, []))
                for section, kinds in (
                    ("news", ("added", "revised", "deactivated", "reactivated", "removed")),
                    ("events", ("added", "revised", "deactivated", "reactivated", "removed")),
                    ("policies", ("added", "revised", "archived", "reactivated", "removed")),
                )
                for kind in kinds
            )
        elif section_key == "cctl":
            n = sum(len(v) for v in d.get("cctl_labs", {}).values() if v)
        elif section_key == "csfc":
            csfc = d.get("csfc", {})
            n = sum(1 for cp in csfc.get("selection_links", {}).values() if cp.get("changed"))
            n += sum(
                len(page_diff.get("added", [])) + len(page_diff.get("removed", [])) + len(page_diff.get("updated", []))
                for page_key, page_diff in csfc.get("pages", {}).items()
                if page_key in ("apl", "announcements") and isinstance(page_diff, dict)
            )
            n += sum(
                len(csfc.get("documents", {}).get(kind, []))
                for kind in ("added", "removed", "updated")
            )
        elif section_key == "standards":
            ietf = d.get("ietf_cnsa", {})
            ieee = d.get("ieee_pqc", {})
            n = sum(len(ietf.get(kind, [])) for kind in ("added", "removed", "updated", "rfc9846_adoption"))
            n += sum(len(ieee.get(kind, [])) for kind in ("added", "removed", "updated"))
        elif section_key == "cc_crypto":
            n = sum(len(p.get("added", [])) for p in d.get("cc_crypto", {}).get("pages", {}).values() if isinstance(p, dict))
        elif section_key == "pcl_all":
            pa = d.get("niap", {}).get("pcl_all", {})
            n = (len(pa.get("added", [])) + len(pa.get("removed", [])) +
                 len(pa.get("newly_archived", [])))
        elif section_key == "in_eval":
            ie = d.get("niap", {}).get("in_evaluation", {})
            n = len(ie.get("added", [])) + len(ie.get("removed", []))
        counts.append(n)
    return counts


# Only the public projection is embedded in the HTML. Never serialize the
# whole diff, internal notification configuration, or health diagnostics.
_PUBLIC_FIELDS = (
    "id", "date", "source", "kind", "title", "detail", "url", "related_url", "vendor",
    "product_id", "profile", "before", "after", "tags", "family", "status",
    "version", "lab", "certified", "deadline", "deadline_type", "days",
    "scope", "role", "vid", "notes", "compliance", "niap_status", "csfc_status",
    "csfc_date", "csfc_url", "catalogue_search",
    "archive_date", "archive_timing", "sunset_date", "past_sunset", "maintenance_count",
)


def _explorer_data(view: dict, safe_url) -> dict:
    def public_rows(rows):
        for row in rows:
            item = {key: row[key] for key in _PUBLIC_FIELDS if row.get(key) not in (None, "")}
            # Feed node paths identify articles internally. They aren't product IDs.
            if (item.get("source", "").startswith("CISA ")
                    and re.fullmatch(r"/node/\d+/?", str(item.get("product_id", "")))):
                del item["product_id"]
            for key in ("url", "related_url", "csfc_url"):
                if key in item:
                    item[key] = safe_url(item[key])
            yield item

    data = {key: view.get(key, "") for key in ("as_of", "history_start", "nato_date")}
    # Replay and preview pages describe the age at collection, not at page load.
    data["nato_age"] = ""
    data["nato_attention"] = False
    try:
        days = (datetime.fromisoformat(data["as_of"]).date() -
                datetime.fromisoformat(data["nato_date"]).date()).days
    except (TypeError, ValueError):
        days = -1
    if days >= 0:
        data["nato_age"] = f"{days} day{'s' if days != 1 else ''} old"
        if days > 7:
            data["nato_attention"] = True
            data["nato_age"] += " · Stale" if days > 14 else " · Overdue"
    else:
        data.update(nato_attention=True, nato_date="", nato_age="Capture age unknown")
    data["gaps"] = view.get("gaps", [])
    data["freshness"] = {name: data["nato_date"] if name.startswith("NATO") else stamp
                         for name, stamp in view.get("freshness", {}).items()}
    # Keep the public allowlist inside the same failure boundary as the
    # optional import. Never substitute raw catalog rows if it fails.
    data["catalog"] = {"products": [], "pp": {}}
    if "catalog" in view and not view.get("catalog_unavailable"):
        try:
            from competitor_data import public_catalog
            catalog = public_catalog(view["catalog"], safe_url)
            if catalog["products"]:
                data["catalog"] = catalog
        except Exception:
            log.warning("Unable to prepare the public vendor comparison catalog")
    data["catalog_unavailable"] = not data["catalog"]["products"]
    for key in ("events", "today", "inventory", "milestones"):
        data[key] = list(public_rows(view.get(key, [])))
    return data


# Group only the already deduplicated events. Cisco is a filter on these
# records, never another category to add into the source totals.
_GROUPS = (
    ("niap", "NIAP", "us", ("niap",)),
    ("csfc", "CSfC products", "us", ("csfc apl", "csfc components list")),
    ("csfc-program", "CSfC program", "us", ("csfc",)),
    ("agency-news", "NSA / CISA news", "us", ("nsa", "cisa", "disa")),
    ("standards", "CNSA / PQC", "us", ("ietf", "ieee", "rfc")),
    ("cc-crypto", "CC Crypto", "us", ("cc crypto", "ccdb")),
    ("cc-portal", "CC Portal", "intl", ("cc portal",)),
    ("nato", "NATO NIAPCL", "intl", ("nato",)),
    ("nd-itc", "ND-iTC", "intl", ("nd-itc", "nd itc", "nit rfi")),
    ("cctl", "CCTL Labs", "intl", ("cctl", "atsec", "lightship")),
    ("eucc", "EUCC / ENISA", "eu", ("eucc", "enisa")),
)


def _source_group(source):
    name = source.lower()
    return next((key for key, _, _, names in _GROUPS if name.startswith(names)), "other")


def _daily_groups(events):
    groups = {
        key: {"id": key, "label": label, "tab": tab, "rows": []}
        for key, label, tab, _ in _GROUPS
    }
    for event in events:
        key = _source_group(event["source"])
        if key == "other":
            groups.setdefault(key, {"id": key, "label": "Other sources", "tab": "intl", "rows": []})
        groups[key]["rows"].append(event)
    for group in groups.values():
        group["count"] = len(group["rows"])
    return list(groups.values())


# Summary order is fixed even when the detailed sections move by activity.
# Each entry has a key, full name, desktop label, narrow label and source checks.
_DAILY_TILES = (
    ("all", "All changes", "", "All", ()),
    ("niap", "NIAP", "", "", ("NIAP",)),
    ("csfc-all", "CSfC", "", "", ("CSfC",)),
    ("agency-news", "NSA / CISA news", "NSA/CISA", "", ("CSfC",)),
    ("cc-portal", "CC Portal", "", "", ("CC Portal",)),
    ("eucc", "EUCC / ENISA", "EUCC/ENISA", "EUCC", ("EUCC / ENISA",)),
    ("nato", "NATO", "", "", ("NATO NIAPCL",)),
    ("nd-itc", "ND-iTC", "", "", ("ND-iTC",)),
    ("standards", "CNSA / PQC", "CNSA/PQC", "", ("IETF CNSA 2.0", "IEEE 802.11bt")),
    ("cctl", "CCTL Labs", "", "CCTL", ("CCTL Labs",)),
    ("cc-crypto", "CC Crypto", "", "Crypto", ("CC Crypto",)),
    ("alerts", "Priority alerts", "", "Alerts", ()),
)


def _source_issue(key, checks, explorer, health):
    if key == "nato" and explorer["nato_attention"]:
        return explorer["nato_age"]
    # Agency feeds have separate checks even when the parent CSfC collector
    # succeeded. Display only public status, never collector diagnostics.
    if key == "agency-news" and isinstance(health.get("csfc"), dict):
        feeds = health["csfc"].get("feeds") or {}
        if isinstance(feeds, dict) and feeds:
            if any(not isinstance(feed, dict) or feed.get("status") != "healthy" for feed in feeds.values()):
                return "Some agency feeds could not be verified"
            if health["csfc"].get("partial"):
                return ""
    issues = []
    for source in checks:
        if explorer["health"].get(source) in ("Retained", "Unavailable", "Capture age unknown"):
            stamp = explorer["freshness"].get(source)
            prefix = source + " · " if len(checks) > 1 else ""
            issues.append(prefix + ("Last confirmed " + stamp if stamp else "No confirmed date"))
    return " · ".join(issues)


def _daily_tiles(explorer, groups, alerts, health):
    from pulse_events import change_label

    by_id = {group["id"]: group for group in groups}
    tiles, incomplete = [], {}
    for key, name, label, short, checks in _DAILY_TILES:
        ids = ("csfc", "csfc-program") if key == "csfc-all" else (key,)
        rows = explorer["today"] if key == "all" else [
            row for group in ids if group in by_id for row in by_id[group]["rows"]
        ]
        count = alerts if key == "alerts" else len(rows)
        issue = _source_issue(key, checks, explorer, health)
        if issue:
            incomplete.update(dict.fromkeys(ids, issue))
        # Keep the all-sources total short. Show the two removal timings
        # separately when the user inspects the Portal.
        kinds = Counter("removed" if key == "all" and row.get("kind") == "removed"
                        else change_label(row).lower() for row in rows)
        notes = [f"{n} {kind}" for kind, n in kinds.most_common()]
        if key == "alerts":
            notes = ["Review matches" if count else "No priority matches"]
        elif key == "nato":
            notes.append(issue or "Manual capture · " + explorer["nato_date"])
        elif issue:
            notes.extend([issue, "Check incomplete"])
        elif not count:
            notes.append("No product or program changes" if key == "csfc-all" else "No changes")
        tiles.append(dict(key=key, name=name, label=label or name, short=short,
                          count=count, issue=issue, note=" · ".join(notes)))
    return tiles, incomplete


def _collected_at(timestamp: str) -> str:
    try:
        collected = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if collected.tzinfo is None:
            collected = collected.replace(tzinfo=timezone.utc)
        return collected.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M ET")
    except (ValueError, AttributeError):
        return "Unavailable"


# -- Dashboard HTML template --------------------------------------------------
DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="refresh" content="3600">
<meta name="viewport" content="width=device-width, initial-scale=1">
{{ noindex_meta | safe }}
<title>CC Pulse Dashboard</title>
<link rel="alternate" type="application/rss+xml" title="CC Pulse" href="cc_pulse.rss">
{% if explorer %}
{% for category in ['cisco','standards','international','industry'] %}
<link rel="alternate" type="application/rss+xml" title="CC Pulse · {{ category | title }}" href="cc_pulse_{{ category }}.rss">
{% endfor %}
{% endif %}
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap');
  :root {
    --bg:#f4f6f9; --nav-bg:#0d1f3e; --card:#ffffff; --card-border:#dde3ed; --panel:#edf1f7;
    --border:#dde3ed; --text:#1a2d4e; --text-light:#4a5f7a; --muted:#6b82a0;
    --primary:#049fd9; --primary-dark:#0376a8; --accent:#049fd9;
    --green:#00875a; --amber:#d97706; --red:#c0392b; --alert-color:#d97706;
    --font:'Inter',-apple-system,BlinkMacSystemFont,sans-serif;
    --gradient-hero:linear-gradient(135deg,#0d1f3e 0%,#0d2b5e 50%,#1a3566 100%);
    --shadow-sm:0 1px 3px rgba(0,0,0,0.08),0 1px 2px rgba(0,0,0,0.05);
    --shadow-md:0 4px 12px rgba(0,0,0,0.08),0 2px 4px rgba(0,0,0,0.05);
  }
  [data-theme="dark"]{
    --bg:#0d1117;--nav-bg:#0a1628;--card:#161b22;--card-border:#30363d;--panel:#1f2937;
    --border:#30363d;--text:#e6edf3;--text-light:#848d97;--muted:#6e7681;
    --primary:#58a6ff;--primary-dark:#1f6feb;--accent:#58a6ff;
    --green:#3fb950;--amber:#d29922;--red:#f85149;--alert-color:#d29922;
    --shadow-sm:0 1px 3px rgba(0,0,0,.3),0 1px 2px rgba(0,0,0,.2);
    --shadow-md:0 4px 12px rgba(0,0,0,.4),0 2px 4px rgba(0,0,0,.3)
  }
  .ham-btn{background:none;border:1px solid rgba(255,255,255,.2);color:rgba(255,255,255,.8);border-radius:6px;padding:4px 10px;font-size:1.05rem;cursor:pointer;font-family:var(--font);transition:all .2s;line-height:1.2;letter-spacing:1px}
  .ham-btn:hover,.ham-btn[aria-expanded="true"]{background:rgba(255,255,255,.12);color:#fff;border-color:rgba(255,255,255,.5)}
  .ham-menu{display:none;position:absolute;top:calc(100% + 6px);right:0;background:var(--card);border:1px solid var(--border);border-radius:10px;box-shadow:var(--shadow-md);min-width:200px;z-index:500;overflow:hidden;flex-direction:column}
  .ham-menu.open{display:flex}
  .ham-item{display:flex;align-items:center;gap:.65rem;padding:.6rem 1rem;font-size:.82rem;color:var(--text);text-decoration:none;background:none;border:none;width:100%;text-align:left;cursor:pointer;font-family:var(--font);transition:background .12s}
  .ham-item:hover{background:var(--panel)}
  .ham-item .ham-icon{font-size:.95rem;width:1.2rem;text-align:center;flex-shrink:0}
  .ham-item.ham-divider{border-top:1px solid var(--border);margin-top:.25rem;padding-top:.6rem}
  .ham-item.ham-disabled{opacity:.45;cursor:not-allowed;pointer-events:none}
  .ham-wrap{position:relative;display:flex;align-items:center;gap:.75rem}
  .sources-overlay{display:none;position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:9000;align-items:flex-start;justify-content:center;padding-top:5vh}
  .sources-overlay.open{display:flex}
  .sources-modal{background:var(--card);border:1px solid var(--border);border-radius:12px;box-shadow:var(--shadow-md);width:min(820px,95vw);max-height:85vh;overflow:hidden;display:flex;flex-direction:column}
  .sources-modal-hdr{display:flex;align-items:center;justify-content:space-between;padding:.85rem 1.25rem;border-bottom:1px solid var(--border);background:var(--primary);border-radius:12px 12px 0 0}
  .sources-modal-hdr h2{font-size:1rem;color:#fff;margin:0}
  .sources-close{background:none;border:none;color:rgba(255,255,255,.8);font-size:1.2rem;cursor:pointer;padding:0 4px;line-height:1;transition:color .15s}
  .sources-close:hover{color:#fff}
  .sources-modal-body{overflow-y:auto;padding:1.25rem;display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:1rem}
  .sources-group{border:1px solid var(--border);border-radius:8px;padding:.75rem 1rem;background:var(--bg)}
  .sources-group-title{font-size:.8rem;font-weight:700;color:var(--primary);text-transform:uppercase;letter-spacing:.04em;margin-bottom:.5rem}
  .sources-item{font-size:.78rem;color:var(--text);padding:.25rem 0;border-top:1px solid var(--border);display:flex;gap:.4rem;align-items:baseline;line-height:1.4}
  .sources-item:first-of-type{border-top:none}
  .sources-item a{color:var(--primary);text-decoration:none;word-break:break-word}
  .sources-item a:hover{text-decoration:underline}
  .sources-item .src-label{font-weight:600;min-width:0;flex-shrink:0}
  .dark-toggle{background:none;border:1px solid rgba(255,255,255,.2);color:rgba(255,255,255,.7);border-radius:6px;padding:3px 10px;font-size:.75rem;cursor:pointer;font-family:var(--font);transition:all .2s;margin-left:.5rem}
  .dark-toggle:hover{background:rgba(255,255,255,.1);color:#fff}
  *{box-sizing:border-box;margin:0;padding:0}
  body{background:var(--bg);color:var(--text);font-family:var(--font);font-size:14px;line-height:1.6}
  a{color:var(--primary);text-decoration:none} a:hover{color:var(--primary-dark);text-decoration:underline}
  .site-nav{background:var(--nav-bg);padding:0 1.5rem;display:flex;align-items:center;gap:1rem;height:44px;position:sticky;top:0;z-index:200;box-shadow:0 1px 4px rgba(0,0,0,0.2)}
  .nav-title{font-size:1.25rem;font-weight:700;letter-spacing:.04em;
    background:linear-gradient(90deg,#7dd3fc 0%,#38bdf8 30%,#0ea5e9 60%,#2563eb 100%);
    -webkit-background-clip:text;-webkit-text-fill-color:transparent;
    background-clip:text;text-fill-color:transparent;
    font-family:inherit;white-space:nowrap;line-height:1}
  .nav-spacer{flex:1} .nav-meta{font-size:.75rem;color:rgba(255,255,255,0.55)}
  .sticky-top{position:sticky;top:32px;z-index:100;background:var(--card);border-bottom:1px solid var(--border);padding:.75rem 2rem;box-shadow:var(--shadow-sm)}
  .trend-bar{display:flex;flex-wrap:wrap;gap:.75rem}
  .stat{background:var(--card);border:1px solid var(--card-border);border-radius:8px;padding:.75rem 1.25rem;min-width:80px;flex:1;transition:border-color .2s,box-shadow .2s;box-shadow:var(--shadow-sm)}
  .stat:hover{border-color:var(--primary);box-shadow:0 4px 12px rgba(4,159,217,.12)}
  .stat a{color:inherit;text-decoration:none;display:block}
  .stat-num{font-size:1.8rem;font-weight:700;color:#b0bec5;line-height:1;margin-bottom:.2rem}
  .stat-num.active-num{color:var(--primary)} .stat-num.alert-num{color:var(--alert-color)}
  .stat.has-data{border-color:rgba(4,159,217,.3)} .stat.has-alert{border-color:rgba(217,119,6,.3)}
  .stat.no-data{opacity:.45;transform:scale(.97)}
  .stat-lbl,.stat-label{font-size:.68rem;color:var(--muted);text-transform:uppercase;letter-spacing:.1em;font-weight:600}
  .main-content{max-width:1200px;margin:0 auto;padding:2rem}
  .alert-banner{background:rgba(217,119,6,.06);border:1px solid rgba(217,119,6,.3);border-radius:8px;padding:.75rem 1.1rem;margin-bottom:1.5rem;font-weight:600;color:var(--alert-color);font-size:.875rem}
  .alert-banner::before{content:"⚠ "}
  .ctrl-bar{font-size:.75rem;color:var(--muted);margin-bottom:1rem;display:flex;gap:.6rem;align-items:center;flex-wrap:wrap}
  .ctrl-btn{background:var(--card);border:1px solid var(--border);color:var(--text-light);font-family:var(--font);font-size:.72rem;padding:4px 12px;cursor:pointer;border-radius:6px;transition:all .15s;font-weight:500}
  .ctrl-btn:hover{border-color:var(--primary);color:var(--primary);background:rgba(4,159,217,.05)}
  .mark-all-btn{font-size:.7rem;padding:3px 8px;margin-left:.5rem;background:rgba(217,119,6,.1);border-color:rgba(217,119,6,.4);color:#d97706;cursor:pointer;position:relative;z-index:2}
  .mark-all-btn:hover{background:rgba(217,119,6,.2)}
  .ctrl-hint{font-size:.65rem;color:var(--muted);opacity:.6;position:relative}
  .keys-tooltip{display:none;position:absolute;top:calc(100% + 6px);right:0;background:var(--card);border:1px solid var(--border);border-radius:8px;padding:.75rem 1rem;font-size:.75rem;white-space:nowrap;z-index:200;box-shadow:var(--shadow-md);min-width:200px}
  .keys-tooltip.visible{display:block}
  .keys-tooltip table{border-collapse:collapse}
  .keys-tooltip td{padding:.2rem .5rem;color:var(--text)}
  .keys-tooltip td:first-child{text-align:right}
  kbd{background:var(--panel);border:1px solid var(--border);border-radius:3px;padding:.1rem .35rem;font-size:.7rem;font-family:monospace;color:var(--text)}
    mark.sh{background:rgba(217,119,6,.2);color:var(--text);border-radius:2px;padding:0 2px}
  .search-hidden{display:none!important} .no-results-msg{color:var(--muted);font-size:.8rem;padding:.5rem 0;display:none;font-style:italic}
  .section-group{margin-bottom:2rem}
  .section-label{font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:.15em;color:var(--primary);padding:0 0 .6rem 0;border-bottom:2px solid var(--border);margin-bottom:.75rem;display:flex;align-items:center;gap:.5rem}
  .section-label::before{content:'';display:inline-block;width:3px;height:13px;background:var(--primary);border-radius:2px}
  .section-group .card{margin-bottom:.6rem}
  .card{background:var(--card);border:1px solid var(--border);border-radius:10px;overflow:hidden;box-shadow:var(--shadow-sm);transition:box-shadow .2s,border-color .2s}
  .card:hover{box-shadow:var(--shadow-md)}
  .card-new{border-left:3px solid var(--green)} .card-updated{border-left:3px solid var(--primary)} .card-alert{border-left:3px solid var(--alert-color)}
  .card-hdr{display:flex;align-items:center;gap:.75rem;padding:.85rem 1.25rem;cursor:pointer;user-select:none;transition:background .15s}
  .card-hdr:hover{background:var(--panel)} .card-hdr>span:first-child{font-weight:600;flex:1;color:var(--text);font-size:.9rem}
  .card-count{font-size:.68rem;color:var(--muted);background:var(--panel);padding:2px 9px;border-radius:100px;border:1px solid var(--border);font-weight:600}
  .toggle-icon{font-size:.6rem;color:var(--muted);margin-left:4px}
  .card-body{padding:1rem 1.25rem;border-top:1px solid var(--border)} .card-body.collapsed{display:none}
  .sub-hdr{font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:.1em;padding:.5rem 0 .3rem;margin-top:.25rem}
  .sub-new{color:var(--green)} .sub-removed{color:var(--red)} .sub-updated{color:var(--primary)}
  .item-row{display:flex;justify-content:space-between;align-items:baseline;gap:.5rem;padding:5px 0;border-bottom:1px solid var(--border)} .item-row:last-child{border-bottom:none}
  .item-link{color:var(--primary);flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.85rem}
  .item-link::before{content:"→ ";color:var(--muted);font-size:.75rem}
  .item-meta{font-size:.7rem;color:var(--muted);white-space:nowrap;flex-shrink:0}
  .item-sub{font-size:.72rem;color:var(--muted);padding:1px 0 4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding-left:1.4em}
  .no-change{color:var(--muted);font-size:.8rem;padding:.5rem 0;font-style:italic}
  .alert-item .item-link{color:var(--alert-color)} .alert-item .item-link::before{content:"⚡ ";color:var(--alert-color)} .alert-item .item-meta{color:var(--alert-color);opacity:.85}
  .alert-dismissed{opacity:.3} .alert-dismissed .item-link{text-decoration:line-through}
  .dismiss-btn{background:none;border:1px solid var(--border);color:var(--muted);font-family:var(--font);font-size:.62rem;padding:2px 7px;cursor:pointer;margin-left:auto;white-space:nowrap;border-radius:4px;transition:all .15s}
  .dismiss-btn:hover{border-color:var(--primary);color:var(--primary)} .dismiss-btn.seen{border-color:var(--primary);color:var(--primary)}
  .alert-monitoring{font-size:.65rem;color:var(--muted);margin-bottom:.75rem;padding-bottom:.5rem;border-bottom:1px solid var(--border);word-break:break-word}
  .alert-monitoring::before{content:"Monitoring: ";font-weight:700;color:var(--text-light)}
  .lab-row{margin-bottom:.5rem} .lab-hdr{display:flex;align-items:center;gap:.5rem;padding:5px 0;cursor:pointer;transition:color .15s} .lab-hdr:hover{color:var(--primary)}
  .lab-name{font-weight:600;flex:1;font-size:.85rem} .lab-cnt{font-size:.7rem;color:var(--muted)} .lab-body{padding-left:.75rem} .lab-body.collapsed{display:none}
  .cp-row{padding:6px 0;border-bottom:1px solid var(--border)} .cp-row:last-child{border-bottom:none} .cp-name{color:var(--primary);font-weight:600}
  .cp-meta{font-size:.7rem;color:var(--muted);margin-top:2px} .cp-detail{font-size:.72rem;color:var(--muted)} .cp-date{font-size:.7rem}
  .new-badge{display:inline-block;background:#00875a;color:#fff;font-size:.55rem;font-weight:700;padding:1px 5px;border-radius:3px;margin-right:.35rem;letter-spacing:.04em;vertical-align:middle;animation:newGlow 2s ease-in-out infinite}
  @keyframes newGlow{0%,100%{box-shadow:0 0 4px rgba(0,135,90,.5)}50%{box-shadow:0 0 10px rgba(0,135,90,.9)}}
  .last-active{font-size:.65rem;color:var(--muted);opacity:.6;margin-left:.4rem} .card.zero-hidden{display:none} .section-group.group-hidden{display:none}
  footer,.site-footer{margin-top:3rem;padding:1.5rem 2rem;border-top:1px solid var(--border);font-size:.75rem;color:var(--muted);display:flex;justify-content:space-between;align-items:center;gap:1rem;flex-wrap:wrap;background:var(--card)}
  @media(max-width:768px){
  .main-content{padding:1rem}
  .sticky-top{padding:.5rem 1rem;top:0}
  .site-nav{padding:0 1rem;gap:.5rem}
  .trend-bar{display:grid;grid-template-columns:repeat(2,1fr);gap:.5rem}
  .stat{min-width:unset}
  .ctrl-bar{flex-wrap:wrap;gap:.5rem}
  .tab-btn{font-size:.75rem;padding:.35rem .6rem}
  .tab-badge{display:inline-flex;align-items:center;justify-content:center;background:#e55;color:#fff;border-radius:10px;font-size:.6rem;font-weight:700;min-width:16px;height:16px;padding:0 4px;margin-left:.3rem;vertical-align:middle}
}
@media(max-width:400px){
  .trend-bar{grid-template-columns:repeat(2,1fr)}
}
/* ── Regional tab navigation ── */
        .tab-nav{display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:1.5rem;border-bottom:2px solid var(--border);padding-bottom:.5rem}
        .tab-btn{background:none;border:1px solid var(--border);color:var(--text-light);font-family:var(--font);font-size:.8rem;padding:6px 16px;cursor:pointer;border-radius:8px 8px 0 0;transition:all .2s;font-weight:500;margin-bottom:-2px}
        .tab-btn:hover{border-color:var(--primary);color:var(--primary);background:rgba(4,159,217,.05)}
        .tab-btn.active{border-color:var(--primary);color:var(--primary);background:rgba(4,159,217,.08);border-bottom:2px solid var(--bg)}
        .section-group[data-tab]{display:none}
        .section-group[data-tab].tab-active{display:block}
        /* US sections don't have data-tab — they are always shown when tab-us is active */
        .tab-us-hidden{display:none}

/* ── History timeline ── */
.timeline{display:flex;flex-direction:column;gap:0}
.tl-entry{display:grid;grid-template-columns:90px 1fr;gap:0 1.2rem;padding:.55rem 0;border-bottom:1px solid var(--border)}
.tl-entry:last-child{border-bottom:none}
.tl-date{font-size:.72rem;color:var(--muted);font-weight:600;padding-top:.15rem;white-space:nowrap}
.tl-dot{width:8px;height:8px;border-radius:50%;flex-shrink:0;margin-top:.35rem}
.tl-body{display:flex;flex-direction:column;gap:.15rem}
.tl-title{font-size:.82rem;color:var(--text);font-weight:500}
.tl-title a{color:var(--primary);text-decoration:none}
.tl-title a:hover{text-decoration:underline}
.tl-detail{font-size:.72rem;color:var(--muted)}
.tl-badge{display:inline-block;font-size:.62rem;font-weight:600;padding:1px 6px;border-radius:4px;margin-right:5px;vertical-align:middle;text-transform:uppercase;letter-spacing:.03em}
.tl-badge.new{background:#dcfce7;color:#166534}
.tl-badge.removed{background:#fee2e2;color:#991b1b}
.tl-badge.updated{background:#fef9c3;color:#854d0e}
.hist-nav{display:flex;gap:.5rem;align-items:center;margin-bottom:1rem;flex-wrap:wrap}
  .hist-nav-btn{background:var(--card);border:1px solid var(--border);color:var(--text);border-radius:6px;padding:4px 12px;font-size:.75rem;cursor:pointer;font-family:var(--font);transition:all .15s}
  .hist-nav-btn:hover{border-color:var(--primary);color:var(--primary)}
  .hist-nav-btn.active{background:var(--primary);border-color:var(--primary);color:#fff}
  .tl-filter{display:flex;flex-wrap:wrap;gap:.4rem;margin-bottom:1rem;align-items:center}
.tl-filter-btn{background:none;border:1px solid var(--border);color:var(--text-light);font-size:.72rem;padding:3px 10px;border-radius:12px;cursor:pointer;transition:all .15s}
.tl-filter-btn:hover,.tl-filter-btn.active{border-color:var(--primary);color:var(--primary);background:rgba(4,159,217,.07)}
.tl-empty{color:var(--muted);font-size:.82rem;padding:.5rem 0;font-style:italic}
{% if explorer %}
{% include "explorer.css" %}
{% include "panels.css" %}
{% include "competitors.css" %}
{% endif %}
</style>
</head>
<body>

<nav class="site-nav" aria-label="Dashboard tools">
  <span class="nav-title">CC Pulse Dashboard</span>
  <span class="nav-spacer"></span>
  <div class="ham-wrap">
    <span class="nav-meta">Last collection · {{ collected_at }}</span>
    <button class="ham-btn" id="ham-btn" onclick="toggleHamMenu()" aria-label="Dashboard menu" aria-controls="ham-menu" aria-expanded="false" aria-haspopup="menu" title="Open menu">&#9776;</button>
    <div class="ham-menu" id="ham-menu" role="menu" aria-labelledby="ham-btn">
      <a class="ham-item" id="dashboard-home" href="https://kr15tyk.github.io/CC-pulse/cc_dashboard.html" role="menuitem"><span class="ham-icon">&#127968;</span>Home</a>
      <a class="ham-item" href="https://kr15tyk.github.io/CC-pulse/webex.html" role="menuitem"><span class="ham-icon">&#128225;</span>Use in Webex</a>
      <button class="ham-item" id="ham-darkmode" onclick="toggleDarkMode()" role="menuitem"><span class="ham-icon" id="ham-dark-icon">&#127769;</span><span id="ham-dark-label">Dark Mode</span></button>
      <button class="ham-item" onclick="showSourcesModal()" role="menuitem"><span class="ham-icon">&#128203;</span>Source List</button>
      <a class="ham-item ham-divider" href="cc_pulse.rss" role="menuitem"><span class="ham-icon">&#128225;</span>RSS feed</a>
      <button class="ham-item" id="copy-feed-btn" onclick="copyFeedUrl()" role="menuitem"><span class="ham-icon">&#128203;</span>Copy RSS URL</button>
      {% if explorer %}
      {% for category in ['cisco','standards','international','industry'] %}
      <a class="ham-item" href="cc_pulse_{{ category }}.rss" role="menuitem">{{ category | title }} RSS</a>
      {% endfor %}
      {% endif %}
    </div>
  </div>
</nav>

<div id="sources-overlay" class="sources-overlay" onclick="closeSourcesModalOutside(event)">
  <div class="sources-modal" role="dialog" aria-modal="true" aria-labelledby="sources-title">
    <div class="sources-modal-hdr">
      <h2 id="sources-title">📋 Monitored Sources</h2>
      <button class="sources-close" onclick="closeSourcesModal()" aria-label="Close monitored sources" title="Close">&times;</button>
    </div>
    <div class="sources-modal-body">
      {% if explorer and explorer.freshness %}
      <div class="sources-group">
        <div class="sources-group-title">Last confirmed collection</div>
        {% for name, date in explorer.freshness.items() %}
        <div class="sources-item"><span class="src-label">{{ name }}</span> {{ date or "Unavailable" }}{% if explorer.health.get(name) in ["Retained","Manual"] %} · {{ explorer.health[name] }}{% endif %}</div>
        {% endfor %}
      </div>
      {% endif %}
      <div class="sources-group">
        <div class="sources-group-title">🇺🇸 NIAP (National Information Assurance Partnership)</div>
        <div class="sources-item"><span class="src-label">Products (PCL):</span><a href="https://www.niap-ccevs.org/api/project/product/pcl_products_all/" target="_blank" rel="noopener">niap-ccevs.org &mdash; PCL Products API</a></div>
        <div class="sources-item"><span class="src-label">Protection Profiles:</span><a href="https://www.niap-ccevs.org/api/protection-profile/public_pps_all/" target="_blank" rel="noopener">niap-ccevs.org &mdash; Protection Profiles API</a></div>
        <div class="sources-item"><span class="src-label">Technical Decisions:</span><a href="https://www.niap-ccevs.org/api/technical-decision/frontend_tds/" target="_blank" rel="noopener">niap-ccevs.org &mdash; Technical Decisions API</a></div>
        <div class="sources-item"><span class="src-label">News &amp; Events:</span><a href="https://www.niap-ccevs.org/api/publish/announcements/get_news_frontend/" target="_blank" rel="noopener">niap-ccevs.org &mdash; Announcements API</a></div>
        <div class="sources-item"><span class="src-label">Policy Letters:</span><a href="https://www.niap-ccevs.org/policies" target="_blank" rel="noopener">niap-ccevs.org &mdash; Policies</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">🇺🇸 CSfC (Commercial Solutions for Classified)</div>
        <div class="sources-item"><span class="src-label">Main:</span><a href="https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/" target="_blank" rel="noopener">nsa.gov &mdash; CSfC Home</a></div>
        <div class="sources-item"><span class="src-label">Components List:</span><a href="https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Components-List/" target="_blank" rel="noopener">nsa.gov &mdash; CSfC Components List</a></div>
        <div class="sources-item"><span class="src-label">Capability Packages:</span><a href="https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Capability-Packages/" target="_blank" rel="noopener">nsa.gov &mdash; Capability Packages</a></div>
        {% if explorer and config_csfc_schedule_url %}<div class="sources-item"><a href="{{ config_csfc_schedule_url | safe_url }}" target="_blank" rel="noopener">Capability Package and Annex Schedule</a></div>{% endif %}
      </div>
      <div class="sources-group">
        <div class="sources-group-title">NSA / CISA news</div>
        <div class="sources-item"><span class="src-label">NSA News (RSS):</span><a href="https://www.nsa.gov/DesktopModules/ArticleCS/RSS.ashx?ContentType=1&amp;Site=1282&amp;max=20" target="_blank" rel="noopener">nsa.gov &mdash; NSA News RSS</a></div>
        <div class="sources-item"><a href="https://www.nsa.gov/Press-Room/Press-Releases-Statements/" target="_blank" rel="noopener">NSA press releases</a></div>
        <div class="sources-item"><a href="https://www.cisa.gov/news.xml" target="_blank" rel="noopener">CISA News RSS</a></div>
        <div class="sources-item"><span class="src-label">CISA Alerts (RSS):</span><a href="https://www.cisa.gov/cybersecurity-advisories/all.xml" target="_blank" rel="noopener">cisa.gov &mdash; All Advisories</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">🌐 CC Portal (International)</div>
        <div class="sources-item"><span class="src-label">News:</span><a href="https://www.commoncriteriaportal.org/news/index.cfm" target="_blank" rel="noopener">commoncriteriaportal.org &mdash; News</a></div>
        <div class="sources-item"><span class="src-label">Products:</span><a href="https://www.commoncriteriaportal.org/products/index.cfm" target="_blank" rel="noopener">commoncriteriaportal.org &mdash; Products</a></div>
        <div class="sources-item"><span class="src-label">Protection Profiles:</span><a href="https://www.commoncriteriaportal.org/pps/index.cfm" target="_blank" rel="noopener">commoncriteriaportal.org &mdash; PPs</a></div>
        <div class="sources-item"><span class="src-label">Publications (Crypto):</span><a href="https://www.commoncriteriaportal.org/cc/index.cfm" target="_blank" rel="noopener">commoncriteriaportal.org &mdash; CC Publications</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">🇪🇺 EUCC / ENISA</div>
        <div class="sources-item"><span class="src-label">Scheme Requirements:</span><a href="https://certification.enisa.europa.eu/browse-topic/eucc_en" target="_blank" rel="noopener">certification.enisa.europa.eu &mdash; EUCC Scheme</a></div>
        <div class="sources-item"><span class="src-label">Certified Products:</span><a href="https://certification.enisa.europa.eu/certificates_en" target="_blank" rel="noopener">certification.enisa.europa.eu &mdash; Certificates</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">NATO NIAPCL</div>
        {% if explorer %}<div class="sources-item">Last manual capture · {{ explorer.nato_date or "Unavailable" }}{% if explorer.nato_age %} · {{ explorer.nato_age }} as of {{ explorer.as_of }}{% endif %}</div>{% endif %}
        <div class="sources-item"><span class="src-label">Product Catalogue:</span><a href="https://www.ia.nato.int/Search/NIAPC/AND/Category_/Manufacturer_10/Country_/SecurityGroup_" target="_blank" rel="noopener">ia.nato.int &mdash; NIAPCL Search</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">🌐 ND-iTC (Network Device iTC)</div>
        <div class="sources-item"><span class="src-label">NIT RFIs (ND-iTC TDs):</span><a href="https://nd-itc.github.io/TD/tech_dec.html" target="_blank" rel="noopener">nd-itc.github.io &mdash; Technical Decisions</a></div>
        <div class="sources-item"><span class="src-label">NDcPP Allowed-With:</span><a href="https://nd-itc.github.io/AWL/NDcPP_allowed_with_list.html" target="_blank" rel="noopener">nd-itc.github.io &mdash; NDcPP AWL</a></div>
        <div class="sources-item"><span class="src-label">FW Module Allowed-With:</span><a href="https://nd-itc.github.io/AWL/FW_allowed_with_list.html" target="_blank" rel="noopener">nd-itc.github.io &mdash; FW AWL</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">🔐 CNSA 2.0 / Post-Quantum Standards</div>
        <div class="sources-item"><span class="src-label">IPsec Profile:</span><a href="https://datatracker.ietf.org/doc/draft-guthrie-cnsa2-ipsec-profile/" target="_blank" rel="noopener">IETF Datatracker &mdash; CNSA 2.0 IPsec</a></div>
        <div class="sources-item"><span class="src-label">TLS Profile:</span><a href="https://datatracker.ietf.org/doc/draft-becker-cnsa2-tls-profile/" target="_blank" rel="noopener">IETF Datatracker &mdash; CNSA 2.0 TLS</a></div>
        <div class="sources-item"><span class="src-label">SSH Profile:</span><a href="https://datatracker.ietf.org/doc/draft-becker-cnsa2-ssh-profile/" target="_blank" rel="noopener">IETF Datatracker &mdash; CNSA 2.0 SSH</a></div>
        <div class="sources-item"><span class="src-label">PKIX Profile:</span><a href="https://datatracker.ietf.org/doc/draft-jenkins-cnsa2-pkix-profile/" target="_blank" rel="noopener">IETF Datatracker &mdash; CNSA 2.0 PKIX</a></div>
        <div class="sources-item"><span class="src-label">TLS 1.3 RFC:</span><a href="https://datatracker.ietf.org/doc/rfc9846/" target="_blank" rel="noopener">IETF Datatracker &mdash; RFC 9846</a></div>
        <div class="sources-item"><span class="src-label">WLAN PQC:</span><a href="https://www.ieee802.org/11/Reports/802.11_Timelines.htm" target="_blank" rel="noopener">IEEE 802.11 &mdash; P802.11bt timeline</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">🧪 CCTL Labs</div>
        <div class="sources-item"><span class="src-label">Lightship Security:</span><a href="https://lightshipsec.com/blog/" target="_blank" rel="noopener">lightshipsec.com &mdash; Blog (RSS)</a></div>
        <div class="sources-item"><span class="src-label">atsec:</span><a href="https://www.atsec.com/blog/" target="_blank" rel="noopener">atsec.com &mdash; Blog (scraped)</a></div>
      </div>
      <div class="sources-group">
        <div class="sources-group-title">🔒 CC Crypto Catalog (CCDB-018)</div>
        <div class="sources-item"><span class="src-label">CCDB-018 v1.0 (Jan 2025):</span><a href="https://www.commoncriteriaportal.org/files/ccfiles/CCDB-018-v1.0-2025-Jan-31-Final-Specification_of_Functional_Requirements_for_Cryptography.pdf" target="_blank" rel="noopener">commoncriteriaportal.org &mdash; CCDB-018 PDF</a></div>
        <div class="sources-item"><span class="src-label">CCDB-014 v3.1:</span><a href="https://www.commoncriteriaportal.org/files/operatingprocedures/CCDB-014-v3.1-2024-February-29-Final-Assurance_Continuity.pdf" target="_blank" rel="noopener">commoncriteriaportal.org &mdash; CCDB-014 PDF</a></div>
        <div class="sources-item"><span class="src-label">CC:2022 Part 2:</span><a href="https://www.commoncriteriaportal.org/files/ccfiles/CC2022PART2R1.pdf" target="_blank" rel="noopener">commoncriteriaportal.org &mdash; CC:2022 SFRs PDF</a></div>
      </div>
    </div>
  </div>
</div>

{% if explorer %}
{% include "explorer.html" %}
{% else %}
<div class="sticky-top">
  <div class="trend-bar">
    <div class="stat"><a href="#sec-niap-pp" onclick="navigateTo('sec-niap-pp');return false;">
      <div class="stat-num {% if niap_total_stat > 0 %}active-num{% endif %}">{{ niap_total_stat }}</div>
      <div class="stat-lbl">NIAP Changes</div>
    </a></div>
    <div class="stat"><a href="#sec-csfc" onclick="navigateTo('sec-csfc');return false;">
      <div class="stat-num {% if csfc_total_stat > 0 %}active-num{% endif %}">{{ csfc_total_stat }}</div>
      <div class="stat-lbl">CSfC Selection Updates</div>
    </a></div>
    <div class="stat"><a href="#sec-cc-portal" onclick="navigateTo('sec-cc-portal');return false;">
      <div class="stat-num {% if cc_portal_total_stat > 0 %}active-num{% endif %}">{{ cc_portal_total_stat }}</div>
      <div class="stat-lbl">CC Portal</div>
    </a></div>
    <div class="stat"><a href="#sec-nato" onclick="navigateTo('sec-nato');return false;">
      <div class="stat-num {% if nato_total > 0 %}active-num{% endif %}">{{ nato_total }}</div>
      <div class="stat-lbl">NATO NIAPCL</div>
    </a></div>
    <div class="stat"><a href="#sec-cctl" onclick="navigateTo('sec-cctl');return false;">
      <div class="stat-num {% if cctl_total_stat > 0 %}active-num{% endif %}">{{ cctl_total_stat }}</div>
      <div class="stat-lbl">CCTL Updates</div>
    </a></div>
    <div class="stat"><a href="#sec-eucc-req" onclick="navigateTo('sec-eucc-req');return false;">
      <div class="stat-num {% if eucc_total > 0 %}active-num{% endif %}">{{ eucc_total }}</div>
      <div class="stat-lbl">EUCC Changes</div>
    </a></div>
    <div class="stat"><a href="#sec-ietf-cnsa" onclick="navigateTo('sec-ietf-cnsa');return false;">
      <div class="stat-num {% if standards_total > 0 %}active-num{% endif %}">{{ standards_total }}</div>
      <div class="stat-lbl">CNSA / PQC Standards</div>
    </a></div>
    <div class="stat"><a href="#sec-alerts" onclick="navigateTo('sec-alerts');return false;">
      <div class="stat-num {% if alert_total > 0 %}alert-num{% endif %}">{{ alert_total }}</div>
      <div class="stat-lbl">Alerts</div>
    </a></div>
  </div>
</div><!-- /sticky-top -->
<div class="main-content">
<div class="ctrl-bar">
  <button class="ctrl-btn" onclick="expandAll()" title="Expand all cards [E]">[E] Expand All</button>
  <button class="ctrl-btn" onclick="collapseAll()" title="Collapse all cards [C]">[C] Collapse All</button>
  <button class="ctrl-btn" id="filter-btn" onclick="toggleZeroFilter()" title="Toggle zero-change cards [F]">[F] Hide Empty</button>
  <span class="ctrl-hint" id="keys-hint-wrap">
  <button class="ctrl-btn" id="keys-hint-btn" onclick="document.getElementById('keys-hint-box').classList.toggle('visible')" title="Keyboard shortcuts">&#9000; Keys</button>
  <div id="keys-hint-box" class="keys-tooltip">
    <table><tr><td><kbd>E</kbd></td><td>Expand all</td></tr>
    <tr><td><kbd>C</kbd></td><td>Collapse all</td></tr>
    <tr><td><kbd>F</kbd></td><td>Toggle empty cards</td></tr>
        <tr><td><kbd>1</kbd><kbd>2</kbd><kbd>3</kbd></td><td>Switch tabs</td></tr></table>
  </div>
</span>
</div>

<!-- Regional tab navigation -->
      
      
<!-- Alerts -->
{% if diff.alerts %}
<div class="section-group">
<div class="card card-alert" id="sec-alerts">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>Alerts</span>
    <span class="card-count">{{ alert_total }} alert{% if alert_total != 1 %}s{% endif %}</span>
    <span class="toggle-icon">&#9660;</span>
  </div>
  <div class="card-body">
    <div class="alert-monitoring">{{ watch_keywords | join(', ') }}</div>
    {% for alert in diff.alerts %}
        <div class="item-row alert-item" data-alert-key="{{ alert.source }}-{{ alert.title | replace(' ', '_') }}" data-tab="{{ alert.tab }}">
          {% if alert.url %}
          <a class="item-link" href="{{ (alert.url) | safe_url }}" target="_blank">{{ alert.source }}: {{ alert.title }}</a>
          {% else %}
          <span class="item-link">{{ alert.source }}: {{ alert.title }}</span>
          {% endif %}
          <span class="item-meta">{{ alert.kind }} &middot; {{ alert.matched_keywords | join(', ') }}</span>
          {% if alert.detail %}<div class="item-sub">{{ alert.detail }}</div>{% endif %}
          <button class="dismiss-btn" onclick="dismissAlert(this)" title="Mark as seen">&#10003; Seen</button>
        </div>
        {% endfor %}
  </div>
</div>
{% endif %}
<div class="tab-nav" id="region-tabs">
        <button class="tab-btn active" data-tab="us" onclick="switchTab(this)">&#127482;&#127480; US (NIAP / CSfC)</button>
        <button class="tab-btn" data-tab="intl" onclick="switchTab(this)">&#127760; International</button>
        <button class="tab-btn" data-tab="eu" onclick="switchTab(this)">&#127466;&#127482; EU (EUCC / ENISA)</button>
      
<button class="tab-btn" data-tab="history" onclick="switchTab(this)">🕑 History</button>
</div>

<div class="grid">

<div class="section-group">
  <div class="section-label">NIAP</div>
  <!-- Cisco NDcPP -->
<div class="card {% if cisco_total > 0 %}card-new{% endif %}" id="sec-cisco" data-has-changes="{{ cisco_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>Cisco NDcPP Certifications</span>
    <span class="card-count">{{ cisco_total }} change{% if cisco_total != 1 %}s{% endif %}</span>
    <span class="toggle-icon">{% if cisco_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if cisco_total == 0 %}collapsed{% endif %}">
    {% if diff.niap.cisco_ndcpp.added %}
    <div class="sub-hdr sub-new">New Certifications ({{ diff.niap.cisco_ndcpp.added | length }})</div>
    {% for item in diff.niap.cisco_ndcpp.added %}
    <div class="item-row" data-source="cisco" data-kind="new">
      <span class="item-link">{{ item.vendor_id_name }} &mdash; {{ item.product_name }}</span>
      <span class="item-meta">{% if item.certification_date %}{{ item.certification_date[:10] }}{% endif %}</span>
    </div>
    {% if item.protection_profiles %}
    <div class="item-sub">{{ item.protection_profiles | map(attribute='pp_short_name') | join(', ') }}</div>
    {% endif %}
    {% endfor %}
    {% endif %}
    {% if diff.niap.cisco_ndcpp.removed %}
    <div class="sub-hdr sub-removed">Removed ({{ diff.niap.cisco_ndcpp.removed | length }})</div>
    {% for item in diff.niap.cisco_ndcpp.removed %}
    <div class="item-row" data-source="cisco" data-kind="removed">
      <span class="item-link">{{ item.vendor_id_name }} &mdash; {{ item.product_name }}</span>
      <span class="item-meta">{{ item.status_sort }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.niap.cisco_ndcpp.newly_archived %}
    <div class="sub-hdr sub-updated">Newly Archived ({{ diff.niap.cisco_ndcpp.newly_archived | length }})</div>
    {% for item in diff.niap.cisco_ndcpp.newly_archived %}
    <div class="item-row" data-source="cisco" data-kind="archived">
      <span class="item-link">{{ item.vendor_id_name }} &mdash; {{ item.product_name }}</span>
      <span class="item-meta">Archived</span>
    </div>
    {% if item.protection_profiles %}
    <div class="item-sub">{{ item.protection_profiles | map(attribute='pp_short_name') | join(', ') }}</div>
    {% endif %}
    {% endfor %}
    {% endif %}
    {% if cisco_total == 0 %}<p class="no-change">No changes detected.{% if last_active.pcl_all %} <span class="last-active">(last: {{ last_active.pcl_all }})</span>{% endif %}</p>{% endif %}
  </div>
</div>

  <!-- NIAP In-Evaluation -->
<div class="card {% if in_eval_total > 0 %}card-new{% endif %}" id="sec-niap-inevaluation" data-has-changes="{{ in_eval_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>NIAP In-Evaluation Products</span>
    <span class="card-count">{% if in_eval_total > 0 %}{{ in_eval_total }} change{% if in_eval_total != 1 %}s{% endif %}{% else %}{{ in_eval_current }} active{% endif %}</span>
    </span>
  </div>
  <div class="card-body {% if in_eval_total == 0 %}collapsed{% endif %}">
    {% if diff.niap.in_evaluation.added %}
    <div class="sub-hdr sub-new">Newly In Evaluation ({{ diff.niap.in_evaluation.added | length }})</div>
    {% for item in diff.niap.in_evaluation.added %}
    <div class="item-row" data-source="niap-inevaluation" data-kind="new">
      <span class="item-link">{{ item.vendor_id_name or "" }} -- {{ item.product_name or "" }}</span>
      <span class="item-meta">{% if item.assigned_lab_name %}{{ item.assigned_lab_name }}{% endif %}</span>
    </div>
    {% if item.tech_types %}
    <div class="item-sub">{{ item.tech_types | join(", ") }}</div>
    {% endif %}
    {% endfor %}
    {% endif %}
    {% if diff.niap.in_evaluation.removed %}
    <div class="sub-hdr sub-removed">Left Evaluation ({{ diff.niap.in_evaluation.removed | length }})</div>
    {% for item in diff.niap.in_evaluation.removed %}
    <div class="item-row" data-source="niap-inevaluation" data-kind="removed">
      <span class="item-link">{{ item.vendor_id_name or "" }} -- {{ item.product_name or "" }}</span>
      <span class="item-meta">Completed or Withdrawn</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if in_eval_total == 0 %}
    <p class="no-change">No evaluation changes detected. {{ in_eval_current }} product{% if in_eval_current != 1 %}s{% endif %} currently in evaluation.</p>
    {% endif %}
  </div>
</div>

  <!-- NIAP announcements and events -->
<div class="card {% if niap_news_total > 0 %}card-new{% endif %}" id="sec-niap-news" data-has-changes="{{ niap_news_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>NIAP News &amp; Announcements</span>
    <span class="card-count">{{ niap_news_total }} change{% if niap_news_total != 1 %}s{% endif %}</span>
    </span>
    <span class="toggle-icon">{% if niap_news_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if niap_news_total == 0 %}collapsed{% endif %}">
    {% for group_name, changes in [("News", diff.niap.news), ("Events", diff.niap.events)] %}
      {% for kind, label, css_kind in [("added", "Added", "new"), ("revised", "Revised", "updated"), ("reactivated", "Reactivated", "new"), ("deactivated", "Deactivated", "removed"), ("removed", "Removed", "removed")] %}
        {% if changes.get(kind, []) %}
        <div class="sub-hdr sub-{{ css_kind }}">{{ group_name }} — {{ label }} ({{ changes.get(kind, []) | length }})</div>
        {% for item in changes.get(kind, []) %}
        <div class="item-row" data-source="niap-news" data-kind="{{ css_kind }}">
          <a class="item-link" href="{{ (item.link or item.url or 'https://www.niap-ccevs.org/announcements') | safe_url }}" target="_blank">{{ item.title or item.name or 'NIAP item' }}</a>
          <span class="item-meta">{{ (item.posted or item.date or item.start_date or item.moddate or '')[:10] }}</span>
        </div>
        {% endfor %}
        {% endif %}
      {% endfor %}
    {% endfor %}
    {% if niap_news_total == 0 %}<p class="no-change">No announcement or event changes.</p>{% endif %}
  </div>
</div>

  <!-- NIAP policy letters -->
<div class="card {% if niap_policy_total > 0 %}card-new{% endif %}" id="sec-niap-policies" data-has-changes="{{ niap_policy_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>NIAP Policy Letters</span>
    <span class="card-count">{{ niap_policy_total }} change{% if niap_policy_total != 1 %}s{% endif %}</span>
    <span class="toggle-icon">{% if niap_policy_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if niap_policy_total == 0 %}collapsed{% endif %}">
    {% for kind, label, css_kind in [("added", "Added", "new"), ("revised", "Revised", "updated"), ("reactivated", "Reactivated", "new"), ("archived", "Archived", "removed"), ("removed", "Removed", "removed")] %}
      {% if diff.niap.policies.get(kind, []) %}
      <div class="sub-hdr sub-{{ css_kind }}">{{ label }} ({{ diff.niap.policies.get(kind, []) | length }})</div>
      {% for policy in diff.niap.policies.get(kind, []) %}
      <div class="item-row" data-source="niap-policies" data-kind="{{ css_kind }}">
        <a class="item-link" href="{{ (policy.url or 'https://www.niap-ccevs.org/policies') | safe_url }}" target="_blank">Policy {{ policy.policy_num }}{% if policy.update_num %}, Update {{ policy.update_num }}{% endif %} — {{ policy.policy_title or policy.title }}</a>
        <span class="item-meta">{{ (policy.policy_date or policy.moddate or '')[:10] }}</span>
      </div>
      {% endfor %}
      {% endif %}
    {% endfor %}
    {% if niap_policy_total == 0 %}<p class="no-change">No policy-letter changes.</p>{% endif %}
  </div>
</div>

  <!-- NIAP PCL — All Certifications -->
<div class="card {% if pcl_all_total > 0 %}card-new{% endif %}" id="sec-niap-pcl" data-has-changes="{{ pcl_all_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>NIAP PCL — All Certifications</span>
    <span class="card-count">{{ pcl_all_total }} change{% if pcl_all_total != 1 %}s{% endif %}</span>
    </span>
  </div>
  <div class="card-body {% if pcl_all_total == 0 %}collapsed{% endif %}">
    {% if diff.niap.pcl_all.added %}
    <div class="sub-hdr sub-new">New Certifications ({{ diff.niap.pcl_all.added | length }})</div>
    {% for item in diff.niap.pcl_all.added %}
    <div class="item-row" data-source="niap-pcl" data-kind="new">
      <span class="item-link">{{ item.vendor_id_name }} -- {{ item.product_name }}</span>
      <span class="item-meta">{% if item.certification_date %}{{ item.certification_date[:10] }}{% endif %}</span>
    </div>
    {% if item.protection_profiles %}
    <div class="item-sub">{{ item.protection_profiles | map(attribute="pp_short_name") | join(", ") }}</div>
    {% endif %}
    {% endfor %}
    {% endif %}
    {% if diff.niap.pcl_all.newly_archived %}
    <div class="sub-hdr sub-updated">Newly Archived ({{ diff.niap.pcl_all.newly_archived | length }})</div>
    {% for item in diff.niap.pcl_all.newly_archived %}
    <div class="item-row" data-source="niap-pcl" data-kind="archived">
      <span class="item-link">{{ item.vendor_id_name }} -- {{ item.product_name }}</span>
      <span class="item-meta">Archived</span>
    </div>
    {% if item.protection_profiles %}
    <div class="item-sub">{{ item.protection_profiles | map(attribute="pp_short_name") | join(", ") }}</div>
    {% endif %}
    {% endfor %}
    {% endif %}
    {% if diff.niap.pcl_all.removed %}
    <div class="sub-hdr sub-removed">Removed ({{ diff.niap.pcl_all.removed | length }})</div>
    {% for item in diff.niap.pcl_all.removed %}
    <div class="item-row" data-source="niap-pcl" data-kind="removed">
      <span class="item-link">{{ item.vendor_id_name }} -- {{ item.product_name }}</span>
      <span class="item-meta">{{ item.status_sort }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if pcl_all_total == 0 %}<p class="no-change">No changes detected.{% if last_active.pcl_all %} <span class="last-active">(last: {{ last_active.pcl_all }})</span>{% endif %}</p>{% endif %}
  </div>
</div>

  <!-- NIAP PPs -->
<div class="card {% if niap_pp_total > 0 %}card-new{% endif %}" id="sec-niap-pp" data-has-changes="{{ niap_pp_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>NIAP Protection Profiles</span>
    <span class="card-count">{{ niap_pp_total }} change{% if niap_pp_total != 1 %}s{% endif %}</span>
    </span>
    <span class="toggle-icon">{% if niap_pp_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if niap_pp_total == 0 %}collapsed{% endif %}">
    {% if diff.niap.pps.added %}
    <div class="sub-hdr sub-new">New PPs ({{ diff.niap.pps.added | length }})</div>
    {% for pp in diff.niap.pps.added %}
    <div class="item-row" data-source="niap-pp" data-kind="new">
      <a class="item-link" href="https://www.niap-ccevs.org/Profile/PP.cfm?id={{ pp.pp_id }}" target="_blank">{{ pp.pp_short_name }}</a>
      <span class="item-meta">{{ pp.tech_type }} &middot; {{ pp.pp_date }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.niap.pps.removed %}
    <div class="sub-hdr sub-removed">Removed PPs ({{ diff.niap.pps.removed | length }})</div>
    {% for pp in diff.niap.pps.removed %}
    <div class="item-row" data-source="niap-pp" data-kind="removed">
      <a class="item-link" href="https://www.niap-ccevs.org/Profile/PP.cfm?id={{ pp.pp_id }}" target="_blank">{{ pp.pp_short_name }}</a>
      <span class="item-meta">{{ pp.tech_type }} &middot; {{ pp.pp_date }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.niap.pps.sunset_changes %}
    <div class="sub-hdr sub-updated">Sunset Changes ({{ diff.niap.pps.sunset_changes | length }})</div>
    {% for pp in diff.niap.pps.sunset_changes %}
    <div class="item-row" data-source="niap-pp" data-kind="updated">
      <a class="item-link" href="https://www.niap-ccevs.org/Profile/PP.cfm?id={{ pp.pp_id }}" target="_blank">{{ pp.pp_short_name }}</a>
      <span class="item-meta">{{ pp.tech_type }} &middot; Sunset: {{ pp.sunset_date }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.niap.pps.status_changes %}
    <div class="sub-hdr sub-updated">Status Changes ({{ diff.niap.pps.status_changes | length }})</div>
    {% for pp in diff.niap.pps.status_changes %}
    <div class="item-row" data-source="niap-pp" data-kind="updated">
      <a class="item-link" href="https://www.niap-ccevs.org/Profile/PP.cfm?id={{ pp.pp_id }}" target="_blank">{{ pp.pp_short_name }}</a>
      <span class="item-meta">{{ pp.tech_type }} &middot; {{ pp.status }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.niap.pps.revised %}
    <div class="sub-hdr sub-updated">Metadata Revisions ({{ diff.niap.pps.revised | length }})</div>
    {% for pp in diff.niap.pps.revised %}
    <div class="item-row" data-source="niap-pp" data-kind="updated">
      <a class="item-link" href="{{ (pp.document_url or ('https://www.niap-ccevs.org/Profile/PP.cfm?id=' ~ pp.pp_id)) | safe_url }}" target="_blank">{{ pp.pp_short_name }}</a>
      <span class="item-meta">{{ pp.changed_fields | join(', ') }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.niap.pps.content_changes %}
    <div class="sub-hdr sub-updated">Document Revisions ({{ diff.niap.pps.content_changes | length }})</div>
    {% for pp in diff.niap.pps.content_changes %}
    <div class="item-row" data-source="niap-pp" data-kind="updated">
      <a class="item-link" href="{{ (pp.document_url or ('https://www.niap-ccevs.org/Profile/PP.cfm?id=' ~ pp.pp_id)) | safe_url }}" target="_blank">{{ pp.pp_short_name }}</a>
      <span class="item-meta">{% if pp.hash_changed %}full-content SHA-256 changed{% else %}published file version changed{% endif %}{% if pp.cnsa_markers %} &middot; {{ pp.cnsa_markers | join(', ') }}{% endif %}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if niap_pp_total == 0 %}<p class="no-change">No changes detected.{% if last_active.niap_pp %} <span class="last-active">(last: {{ last_active.niap_pp }})</span>{% endif %}</p>{% endif %}
  </div>
</div>

  <!-- NIAP TDs -->
<div class="card {% if niap_td_total > 0 %}card-new{% endif %}" id="sec-niap-td" data-has-changes="{{ niap_td_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>NIAP Technical Decisions</span>
    <span class="card-count">{{ niap_td_total }} change{% if niap_td_total != 1 %}s{% endif %}</span>
    </span>
    <span class="toggle-icon">{% if niap_td_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if niap_td_total == 0 %}collapsed{% endif %}">
    {% if diff.niap.tds.added %}
    <div class="sub-hdr sub-new">New TDs ({{ diff.niap.tds.added | length }})</div>
    {% for td in diff.niap.tds.added %}
    <div class="item-row" data-source="niap-td" data-kind="new">
      <a class="item-link" href="https://www.niap-ccevs.org/technical-decisions/{{ td.identifier }}" target="_blank">{{ td.identifier }} &mdash; {{ td.title }}</a>
      <span class="item-meta">{% if td.publication_date %}{{ td.publication_date[:10] }}{% endif %}</span>
    </div>
    {% if td.protection_profile %}
    <div class="item-sub">Applies to: {% for pp in td.protection_profile[:3] %}{{ pp.pp_short_name }}{% if not loop.last %}, {% endif %}{% endfor %}{% if td.protection_profile | length > 3 %} +{{ (td.protection_profile | length) - 3 }} more{% endif %}</div>
    {% endif %}
    {% endfor %}
    {% endif %}
    {% if diff.niap.tds.removed %}
    <div class="sub-hdr sub-removed">Removed TDs ({{ diff.niap.tds.removed | length }})</div>
    {% for td in diff.niap.tds.removed %}
    <div class="item-row" data-source="niap-td" data-kind="removed">
      <a class="item-link" href="https://www.niap-ccevs.org/technical-decisions/{{ td.identifier }}" target="_blank">{{ td.identifier }} &mdash; {{ td.title }}</a>
      <span class="item-meta">{% if td.removed_on %}Removed: {{ td.removed_on[:10] }}{% endif %}</span>
    </div>
    {% if td.protection_profile %}
    <div class="item-sub">Was for: {% for pp in td.protection_profile[:3] %}{{ pp.pp_short_name }}{% if not loop.last %}, {% endif %}{% endfor %}</div>
    {% endif %}
    {% endfor %}
    {% endif %}
    {% if niap_td_total == 0 %}<p class="no-change">No changes detected.{% if last_active.niap_td %} <span class="last-active">(last: {{ last_active.niap_td }})</span>{% endif %}</p>{% endif %}
  </div>
</div>
</div>


<div class="section-group">
  <div class="section-label">CSfC</div>
  <!-- CSfC Components, Announcements, and Selection Documents -->
<div class="card {% if csfc_total > 0 %}card-updated{% endif %}" id="sec-csfc" data-has-changes="{{ csfc_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>CSfC Components &amp; Announcements</span>
    <span class="card-count">{{ csfc_total }} update{% if csfc_total != 1 %}s{% endif %}</span>
    <span class="toggle-icon">{% if csfc_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if csfc_total == 0 %}collapsed{% endif %}">
    {% for cp_name, cp in diff.csfc.selection_links.items() %}
    {% if cp.changed %}
    <div class="cp-row" data-source="csfc" data-kind="updated">
      <a class="item-link" href="{{ (cp.new_href or cp.old_href or config_csfc_components_url) | safe_url }}" target="_blank">{{ cp_name }}</a>
      <div class="cp-detail">
        <span class="cp-date">Selection document link changed</span>
      </div>
    </div>
    {% endif %}
    {% endfor %}
    {% for page_key, page_diff in diff.csfc.pages.items() %}
      {% if page_key in ['apl', 'announcements'] %}
        {% for item in page_diff.added %}
        <div class="item-row" data-source="csfc" data-kind="new">
          <a class="item-link" href="{{ (item.href or (config_csfc_components_url if page_key == 'apl' else config_csfc_announcements_url)) | safe_url }}" target="_blank">{{ item.text }}</a>
          <span class="item-meta">{% if page_key == 'apl' %}component added{% else %}announcement added{% endif %}</span>
        </div>
        {% endfor %}
        {% for item in page_diff.removed %}
        <div class="item-row" data-source="csfc" data-kind="removed">
          <a class="item-link" href="{{ (item.href or (config_csfc_components_url if page_key == 'apl' else config_csfc_announcements_url)) | safe_url }}" target="_blank">{{ item.text }}</a>
          <span class="item-meta">{% if page_key == 'apl' %}component removed{% else %}announcement removed{% endif %}</span>
        </div>
        {% endfor %}
        {% for item in page_diff.get('updated', []) %}
        <div class="item-row" data-source="csfc" data-kind="updated">
          <a class="item-link" href="{{ (item.href or (config_csfc_components_url if page_key == 'apl' else config_csfc_announcements_url)) | safe_url }}" target="_blank">{{ item.text }}</a>
          <span class="item-meta">{% if page_key == 'apl' %}component updated{% else %}announcement updated{% endif %}</span>
        </div>
        {% endfor %}
      {% endif %}
    {% endfor %}
    {% for kind in ['added', 'removed', 'updated'] %}
      {% for doc in diff.csfc.documents.get(kind, []) %}
      <div class="item-row" data-source="csfc" data-kind="{{ kind }}">
        <a class="item-link" href="{{ (doc.url or doc.old_url or config_csfc_cap_packages_url) | safe_url }}" target="_blank">{{ doc.label or doc.key }}</a>
        <span class="item-meta">capability package {{ kind }}</span>
      </div>
      {% endfor %}
    {% endfor %}
    {% if csfc_total == 0 %}<p class="no-change">No changes detected.{% if last_active.csfc %} <span class="last-active">(last: {{ last_active.csfc }})</span>{% endif %}</p>{% endif %}
  </div>
</div>
</div>

<div class="section-group">
  <div class="section-label">CNSA 2.0 &amp; Post-Quantum Standards</div>
  <div class="card {% if ietf_total > 0 %}card-updated{% endif %}" id="sec-ietf-cnsa" data-has-changes="{{ ietf_total }}">
    <div class="card-hdr" onclick="toggleCard(this)">
      <span>IETF CNSA 2.0 Profiles</span>
      <span class="card-count">{{ ietf_total }} update{% if ietf_total != 1 %}s{% endif %}</span>
      <span class="toggle-icon">{% if ietf_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
    </div>
    <div class="card-body {% if ietf_total == 0 %}collapsed{% endif %}">
      {% for kind in ['added', 'removed', 'updated'] %}
        {% for doc in diff.ietf_cnsa.get(kind, []) %}
        <div class="item-row" data-source="ietf-cnsa" data-kind="{{ kind }}">
          <a class="item-link" href="{{ doc.document_url | safe_url }}" target="_blank">{{ doc.title or doc.name }}</a>
          <span class="item-meta">{% if doc.old_revision != doc.revision %}{{ doc.old_revision or '?' }} &rarr; {{ doc.revision or '?' }}{% else %}{{ doc.workflow_state }}{% endif %}</span>
        </div>
        {% endfor %}
      {% endfor %}
      {% for doc in diff.ietf_cnsa.rfc9846_adoption %}
      <div class="item-row" data-source="ietf-cnsa" data-kind="updated">
        <a class="item-link" href="{{ doc.document_url | safe_url }}" target="_blank">RFC 9846 adopted by the CNSA 2.0 TLS profile</a>
        <span class="item-meta">{% if doc.replaced_rfc8446 %}RFC 8446 replaced{% else %}new RFC 9846 reference{% endif %}</span>
      </div>
      {% endfor %}
      {% if ietf_total == 0 %}<p class="no-change">No changes detected.</p>{% endif %}
    </div>
  </div>

  <div class="card {% if ieee_total > 0 %}card-updated{% endif %}" id="sec-ieee-pqc" data-has-changes="{{ ieee_total }}">
    <div class="card-hdr" onclick="toggleCard(this)">
      <span>IEEE 802.11bt Post-Quantum Cryptography</span>
      <span class="card-count">{{ ieee_total }} update{% if ieee_total != 1 %}s{% endif %}</span>
      <span class="toggle-icon">{% if ieee_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
    </div>
    <div class="card-body {% if ieee_total == 0 %}collapsed{% endif %}">
      {% for kind in ['added', 'removed', 'updated'] %}
        {% for project in diff.ieee_pqc.get(kind, []) %}
        <div class="item-row" data-source="ieee-pqc" data-kind="{{ kind }}">
          <a class="item-link" href="{{ project.timeline_url | safe_url }}" target="_blank">{{ project.project }} &mdash; {{ project.title }}</a>
          <span class="item-meta">{% if project.old_draft != project.draft %}{{ project.old_draft or '?' }} &rarr; {{ project.draft or '?' }}{% else %}status/timeline updated{% endif %}</span>
        </div>
        {% endfor %}
      {% endfor %}
      {% if ieee_total == 0 %}<p class="no-change">No changes detected.</p>{% endif %}
    </div>
  </div>
</div>

<div class="section-group">
  <div class="section-label">Documentation</div>
  <!-- CC Crypto Docs -->
<div class="card {% if cc_crypto_total > 0 %}card-updated{% endif %}" id="sec-cc-crypto" data-has-changes="{{ cc_crypto_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>CC Crypto Documentation</span>
    <span class="card-count">{{ cc_crypto_total }} update{% if cc_crypto_total != 1 %}s{% endif %}</span>
    </span>
    <span class="toggle-icon">{% if cc_crypto_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if cc_crypto_total == 0 %}collapsed{% endif %}">
    {% for page_key, page_diff in diff.cc_crypto.pages.items() %}
      {% for item in page_diff.added %}
      <div class="item-row" data-source="cc-crypto" data-kind="updated">
        <a class="item-link" href="{{ (item.href or 'https://www.commoncriteriaportal.org/') | safe_url }}" target="_blank">{{ item.text or page_key }}</a>
        <span class="item-meta">{{ page_key }}</span>
      </div>
      {% endfor %}
    {% endfor %}
    {% if cc_crypto_total == 0 %}<p class="no-change">No changes detected.{% if last_active.cc_crypto %} <span class="last-active">(last: {{ last_active.cc_crypto }})</span>{% endif %}</p>{% endif %}
  </div>
</div>

</div>
<div class="section-group" id="tab-pane-intl" data-tab="intl">
        <div class="section-label">International</div>
        
<div class="section-group">
  <div class="section-label">CC Portal</div>
  <!-- CC Portal (international) -->
<div class="card {% if cc_portal_total > 0 %}card-new{% endif %}" id="sec-cc-portal" data-has-changes="{{ cc_portal_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>CC Portal (International)</span>
    <span class="card-count">{{ cc_portal_total }} new item{% if cc_portal_total != 1 %}s{% endif %}</span>
    </span>
    <span class="toggle-icon">{% if cc_portal_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
  </div>
  <div class="card-body {% if cc_portal_total == 0 %}collapsed{% endif %}">
    {% if diff.cc_portal.news.added %}
    <div class="sub-hdr sub-new">News ({{ diff.cc_portal.news.added | length }})</div>
    {% for item in diff.cc_portal.news.added %}
    <div class="item-row" data-source="cc-portal" data-kind="new">
      <a class="item-link" href="{{ (item.link or item.url or 'https://www.commoncriteriaportal.org/') | safe_url }}" target="_blank">{{ item.title or item.text or item }}</a>
      <span class="item-meta">{{ item.date or '' }}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.cc_portal.pps.added %}
    <div class="sub-hdr sub-new">New International PPs ({{ diff.cc_portal.pps.added | length }})</div>
    {% for pp in diff.cc_portal.pps.added %}
    <div class="item-row" data-source="cc-portal" data-kind="new">
      <a class="item-link" href="{{ (pp.link or 'https://www.commoncriteriaportal.org/pps/') | safe_url }}" target="_blank">{{ pp.title or pp.text or pp }}</a>
      <span class="item-meta">{{ pp.scheme or '' }}{% if pp.issued %} · {{ pp.issued }}{% endif %}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if diff.cc_portal.products.added %}
    <div class="sub-hdr sub-new">New Certified Products ({{ diff.cc_portal.products.added | length }})</div>
    {% for prod in diff.cc_portal.products.added %}
    <div class="item-row" data-source="cc-portal" data-kind="new">
      <a class="item-link" href="{{ (prod.link or 'https://www.commoncriteriaportal.org/products/') | safe_url }}" target="_blank">{{ prod.title or prod.name or prod }}</a>
      <span class="item-meta">{{ prod.scheme or '' }}{% if prod.certified %} · {{ prod.certified }}{% endif %}</span>
    </div>
    {% endfor %}
    {% endif %}
    {% if cc_portal_total == 0 %}<p class="no-change">No new international items.{% if last_active.cc_portal %} <span class="last-active">(last: {{ last_active.cc_portal }})</span>{% endif %}</p>{% endif %}
  </div>
</div><!-- NATO NIAPCL -->
        <div class="card {% if nato_total > 0 %}card-new{% endif %}" id="sec-nato" data-has-changes="{{ nato_total }}">
          <div class="card-hdr" onclick="toggleCard(this)">
            <span>NATO NIAPCL Products</span>
            <span class="card-count">{{ nato_total }} change{% if nato_total != 1 %}s{% endif %}</span>
            <span class="toggle-icon">{% if nato_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
          </div>
          <div class="card-body {% if nato_total == 0 %}collapsed{% endif %}">
            {% if diff.nato.cisco_added %}
            <div class="sub-hdr sub-new">New Cisco NATO Listings ({{ diff.nato.cisco_added | length }})</div>
            {% for item in diff.nato.cisco_added %}
            <div class="item-row" data-source="nato" data-kind="new">
              <a class="item-link" href="{{ (item.link or config_nato_url) | safe_url }}" target="_blank">{{ item.name or item.raw_text }}</a>
              <span class="item-meta">{{ item.manufacturer or '' }}</span>
            </div>
            {% endfor %}
            {% endif %}
            {% if diff.nato.pages %}
            {% for page_key, page_diff in diff.nato.pages.items() %}
            {% if page_diff.added %}
            <div class="sub-hdr sub-new">{{ page_key }} — New Items ({{ page_diff.added | length }})</div>
            {% for item in page_diff.added %}
            <div class="item-row" data-source="nato" data-kind="new">
              <a class="item-link" href="{{ (item.link or item.href or '#') | safe_url }}" target="_blank">{{ item.name or item.text or item.raw_text or item }}</a>
              <span class="item-meta"></span>
            </div>
            {% endfor %}
            {% endif %}
            {% endfor %}
            {% endif %}
            {% if nato_total == 0 %}<p class="no-change">No NATO NIAPCL changes detected.</p>{% endif %}
          </div>
        </div>

<div class="section-group">
  <div class="section-label">CCTL</div>
  <!-- CCTL Updates -->
<div class="card {% if cctl_total > 0 %}card-new{% endif %}" id="sec-cctl" data-has-changes="{{ cctl_total }}">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>CCTL Updates</span>
    <span class="card-count">{{ cctl_total }} new item{% if cctl_total != 1 %}s{% endif %}</span>
    </span>
    <span class="toggle-icon collapsed">▼</span>
  </div>
  <div class="card-body {% if cctl_total == 0 %}collapsed{% endif %}">
    {% for lab_name, lab_items in diff.cctl_labs.items() %}
    {% if lab_items %}
    <div class="lab-row">
      <div class="lab-hdr" onclick="toggleLab(this)">
        <span class="lab-name">{{ lab_name }}</span>
        <span class="lab-cnt">{{ lab_items | length }} item{% if lab_items | length != 1 %}s{% endif %}</span>
        <span class="lab-toggle">▼</span>
      </div>
      <div class="lab-body collapsed">
        {% for item in lab_items %}
        <div class="item-row" data-source="cctl" data-kind="new">
          <a class="item-link" href="{{ (item.link) | safe_url }}" target="_blank">{{ item.title }}</a>
          <span class="item-meta">{{ item.published }}</span>
        </div>
        {% endfor %}
      </div>
    </div>
    {% endif %}
    {% endfor %}
    {% if cctl_total == 0 %}<p class="no-change">No new items.{% if last_active.cctl %} <span class="last-active">Last: {{ last_active.cctl }}</span>{% endif %}</p>{% endif %}
  </div>
</div>
</div>      
</div>
</div>   </div>

      <div class="section-group" id="tab-pane-eu" data-tab="eu">
        <div class="section-label">EU (EUCC / ENISA)</div>
        <!-- EUCC Requirements -->
        <div class="card {% if eucc_req_total > 0 %}card-updated{% endif %}" id="sec-eucc-req" data-has-changes="{{ eucc_req_total }}">
          <div class="card-hdr" onclick="toggleCard(this)">
            <span>EUCC Requirements &amp; Scheme Updates</span>
            <span class="card-count">{{ eucc_req_total }} change{% if eucc_req_total != 1 %}s{% endif %}</span>
            <span class="toggle-icon">{% if eucc_req_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
          </div>
          <div class="card-body {% if eucc_req_total == 0 %}collapsed{% endif %}">
            {% if diff.eucc.pages and diff.eucc.pages.requirements %}
            {% for item in diff.eucc.pages.requirements.added %}
            <div class="item-row" data-source="eucc" data-kind="updated">
              <a class="item-link" href="{{ (item.href or '#') | safe_url }}" target="_blank">{{ item.text or item.name or item }}</a>
              <span class="item-meta"></span>
            </div>
            {% endfor %}
            {% endif %}
            {% if eucc_req_total == 0 %}<p class="no-change">No EUCC requirement changes detected.</p>{% endif %}
          </div>
        </div>
        <!-- EUCC Certificates -->
        <div class="card {% if eucc_cert_total > 0 %}card-new{% endif %}" id="sec-eucc-certs" data-has-changes="{{ eucc_cert_total }}">
          <div class="card-hdr" onclick="toggleCard(this)">
            <span>EUCC Certified Products</span>
            <span class="card-count">{{ eucc_cert_total }} new{% if eucc_cert_total != 1 %} items{% else %} item{% endif %}</span>
            <span class="toggle-icon">{% if eucc_cert_total == 0 %}&#9658;{% else %}&#9660;{% endif %}</span>
          </div>
          <div class="card-body {% if eucc_cert_total == 0 %}collapsed{% endif %}">
            {% if diff.eucc.cisco_added %}
            <div class="sub-hdr sub-new">New Cisco EUCC Certifications ({{ diff.eucc.cisco_added | length }})</div>
            {% for item in diff.eucc.cisco_added %}
            <div class="item-row" data-source="eucc" data-kind="new">
              <a class="item-link" href="{{ (item.href or '#') | safe_url }}" target="_blank">{{ item.name or item.text }}</a>
              <span class="item-meta"></span>
            </div>
            {% endfor %}
            {% endif %}
            {% if diff.eucc.pages and diff.eucc.pages.certificates %}
            {% for item in diff.eucc.pages.certificates.added %}
            <div class="item-row" data-source="eucc" data-kind="new">
              <a class="item-link" href="{{ (item.href or '#') | safe_url }}" target="_blank">{{ item.name or item.text or item }}</a>
              <span class="item-meta"></span>
            </div>
            {% endfor %}
            {% endif %}
            {% if eucc_cert_total == 0 %}<p class="no-change">No new EUCC certified products.</p>{% endif %}
          </div>
        </div>
      </div>


<div class="section-group" id="tab-pane-history" data-tab="history">
<div class="section-label">History</div>

<div class="card card-new" id="sec-history" data-has-changes="1">
  <div class="card-hdr" onclick="toggleCard(this)">
    <span>Change History</span>
    <span class="card-count">{{ history_entries | length }} event{% if history_entries | length != 1 %}s{% endif %}</span>
    <span class="toggle-icon">▼</span>
  </div>
  <div class="card-body">
    <div class="tl-filter" id="tl-filter-bar">
      <span style="font-size:.72rem;color:var(--muted);margin-right:.2rem">Filter:</span>
      <button class="tl-filter-btn active" data-cat="all" onclick="filterHistory(this)">All</button>
      <button class="tl-filter-btn" data-cat="cisco_cert" onclick="filterHistory(this)">🏆 Cisco NDcPP</button>
      <button class="tl-filter-btn" data-cat="cisco_archived" onclick="filterHistory(this)">📦 Cisco Archived</button>
      <button class="tl-filter-btn" data-cat="pp_new,pp_removed" onclick="filterHistory(this)">📄 PPs</button>
      <button class="tl-filter-btn" data-cat="td_new" onclick="filterHistory(this)">📋 TDs</button>
      <button class="tl-filter-btn" data-cat="pcl_cert" onclick="filterHistory(this)">✅ PCL Certs</button>
      <button class="tl-filter-btn" data-cat="nato_cisco" onclick="filterHistory(this)">🛡 NATO</button>
      <button class="tl-filter-btn" data-cat="eucc_cisco" onclick="filterHistory(this)">🇪🇺 EUCC</button>
      <button class="tl-filter-btn" data-cat="csfc_change" onclick="filterHistory(this)">🔒 CSfC</button>
    </div>
    <div class="timeline" id="history-timeline">
    {% if history_entries %}
      {% for entry in history_entries %}
      <div class="tl-entry" data-cat="{{ entry.category }}">
        <div class="tl-date">{{ entry.date }}</div>
        <div class="tl-body">
          <div class="tl-title">
            <span class="tl-badge {{ entry.kind }}">{{ entry.kind }}</span>
            {% if entry.url %}<a href="{{ (entry.url) | safe_url }}" target="_blank">{{ entry.title }}</a>{% else %}{{ entry.title }}{% endif %}
          </div>
          {% if entry.detail %}<div class="tl-detail">{{ entry.detail }}</div>{% endif %}
        </div>
      </div>
      {% endfor %}
    {% else %}
      <p class="tl-empty">No history entries found. Run the daily job at least once to populate this tab.</p>
    {% endif %}
    </div>
  </div>
</div>

</div>

</div><!-- /main-content -->
<footer>
  <span>CC Pulse &middot; Page generated {{ generated_at }}</span>
  <span>Last collection · {{ collected_at }}</span>
</footer>

<script>
function toggleCard(h){const card=h.closest('.card'),b=card.querySelector('.card-body'),i=h.querySelector('.toggle-icon');if(!b)return;const c=b.classList.toggle('collapsed');if(i)i.textContent=c?'\u25ba':'\u25bc'}
function toggleLab(h){const b=h.nextElementSibling,i=h.querySelector('.lab-toggle');if(!b)return;const c=b.classList.toggle('collapsed');if(i)i.textContent=c?'\u25ba':'\u25bc'}
function expandAll(){document.querySelectorAll('.card-body').forEach(b=>{b.classList.remove('collapsed');const i=b.previousElementSibling.querySelector('.toggle-icon');if(i)i.textContent='\u25bc'})}
function collapseAll(){document.querySelectorAll('.card-body').forEach(b=>{b.classList.add('collapsed');const i=b.previousElementSibling.querySelector('.toggle-icon');if(i)i.textContent='\u25ba'})}
let _zeroHidden=false;
function toggleZeroFilter(){_zeroHidden=!_zeroHidden;document.querySelectorAll('.card[data-has-changes]').forEach(c=>{const n=parseInt(c.dataset.hasChanges,10)||0;if(n===0)c.classList.toggle('zero-hidden',_zeroHidden)});const b=document.getElementById('filter-btn');if(b)b.textContent=_zeroHidden?'[F] Show All':'[F] Hide Empty';_reconcileGroupVisibility()}
function _reconcileGroupVisibility(){document.querySelectorAll('.section-group').forEach(g=>{const cards=g.querySelectorAll('.card');if(!cards.length)return;const anyVisible=Array.from(cards).some(c=>!c.classList.contains('zero-hidden'));g.classList.toggle('group-hidden',!anyVisible)})}
function dismissAlert(btn){const r=btn.closest('.item-row');if(r)r.classList.add('alert-dismissed')}
function initAlertDismiss(){const stored=JSON.parse(sessionStorage.getItem('dismissed')||'[]');stored.forEach(k=>{const el=document.querySelector('[data-alert-key="'+k+'"]');if(el)el.classList.add('alert-dismissed')});document.querySelectorAll('.dismiss-btn').forEach(btn=>{btn.addEventListener('click',()=>{const r=btn.closest('[data-alert-key]');if(!r)return;const d=JSON.parse(sessionStorage.getItem('dismissed')||'[]');d.push(r.dataset.alertKey);sessionStorage.setItem('dismissed',JSON.stringify(d))})})}
let _activeKind='all';
</script>
{% endif %}
<script>
function toggleDarkMode() {
  const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  document.documentElement.setAttribute('data-theme', isDark ? 'light' : 'dark');
  const btn = document.getElementById('dark-toggle');
  if (btn) btn.textContent = isDark ? '🌙 Dark' : '\u2600\uFE0F Light';
  updateHamDarkLabel(isDark);
  try { localStorage.setItem('cc-pulse-theme', isDark ? 'light' : 'dark'); } catch {}
}

function markAllAlertsSeen(evt) {
  if (evt) evt.stopPropagation();
  document.querySelectorAll('.alert-item').forEach(function(item) {
    item.style.opacity = '0.45';
    item.style.transform = 'scale(0.98)';
  });
  const btn = document.getElementById('mark-all-alerts');
  if (btn) { btn.textContent = '\u2713 All Seen'; btn.disabled = true; }
  const countEl = document.querySelector('.card-alert .card-count');
  if (countEl) countEl.style.opacity = '0.4';
  localStorage.setItem('cc-alerts-seen-' + new Date().toDateString(), '1');
}

async function copyFeedUrl() {
  const url = 'https://kr15tyk.github.io/CC-pulse/cc_pulse.rss';
  try {
    await navigator.clipboard.writeText(url);
    const btn = document.getElementById('copy-feed-btn');
    const orig = btn.textContent;
    btn.textContent = 'Copied!';
    setTimeout(function(){ btn.textContent = orig; }, 2000);
  } catch { window.prompt('Copy this RSS address', url); }
}

function toggleHamMenu() {
  var menu = document.getElementById('ham-menu');
  var btn  = document.getElementById('ham-btn');
  var open = menu.classList.toggle('open');
  btn.setAttribute('aria-expanded', open ? 'true' : 'false');
}
function closeHamMenu() {
  var menu = document.getElementById('ham-menu');
  var btn  = document.getElementById('ham-btn');
  if (menu) { menu.classList.remove('open'); }
  if (btn)  { btn.setAttribute('aria-expanded', 'false'); }
}
function updateHamDarkLabel(isDark) {
  var icon  = document.getElementById('ham-dark-icon');
  var label = document.getElementById('ham-dark-label');
  if (icon)  icon.textContent  = isDark ? '🌙' : '☀️';
  if (label) label.textContent = isDark ? 'Dark Mode' : 'Light Mode';
}
document.addEventListener('click', function(e) {
  var wrap = document.querySelector('.ham-wrap');
  if (wrap && !wrap.contains(e.target)) closeHamMenu();
});
const menuButton = document.getElementById('ham-btn');
const menuWrap = menuButton.closest('.ham-wrap');
menuWrap.addEventListener('focusout', function(e) {
  if (e.relatedTarget && !menuWrap.contains(e.relatedTarget)) closeHamMenu();
});
menuWrap.addEventListener('keydown', function(e) {
  const keys = ['ArrowDown', 'ArrowUp', 'Home', 'End'];
  if (!keys.includes(e.key)) return;
  e.preventDefault();
  if (menuButton.getAttribute('aria-expanded') !== 'true') toggleHamMenu();
  const items = Array.from(menuWrap.querySelectorAll('[role="menuitem"]'));
  const index = items.indexOf(e.target);
  const last = items.length - 1;
  if (e.key === 'Home') items[0].focus();
  if (e.key === 'End') items[last].focus();
  if (e.key === 'ArrowDown') items[index === last ? 0 : index + 1].focus();
  if (e.key === 'ArrowUp') items[index <= 0 ? last : index - 1].focus();
});
let sourceTrigger;
function showSourcesModal() {
  sourceTrigger = menuWrap.contains(document.activeElement) ? menuButton : document.activeElement;
  closeHamMenu();
  document.getElementById('sources-overlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  document.querySelector('.sources-close').focus();
}
function closeSourcesModal() {
  if (!document.getElementById('sources-overlay').classList.contains('open')) return;
  document.getElementById('sources-overlay').classList.remove('open');
  document.body.style.overflow = '';
  sourceTrigger?.focus();
}
function closeSourcesModalOutside(e) {
  if (e.target === document.getElementById('sources-overlay')) closeSourcesModal();
}
document.addEventListener('keydown', function(e) {
  if (e.key !== 'Escape') return;
  if (menuButton.getAttribute('aria-expanded') === 'true') menuButton.focus();
  closeSourcesModal();
  closeHamMenu();
});
{% if explorer %}
(() => {
  "use strict";
{% include "explorer.js" %}
{% include "competitors.js" %}
  initSeen();
  route();
})();
{% else %}
function initEnhancements() {
  // Dark mode restore
  const savedTheme = localStorage.getItem('cc-pulse-theme') || 'light';
  document.documentElement.setAttribute('data-theme', savedTheme);
  const darkBtn = document.getElementById('dark-toggle');
  if (darkBtn) darkBtn.textContent = savedTheme === 'dark' ? '\u2600\uFE0F Light' : '🌙 Dark';
  updateHamDarkLabel(document.documentElement.getAttribute('data-theme') === 'dark');

  // Zero stat tile de-emphasis
  document.querySelectorAll('.stat').forEach(function(tile) {
    const num = tile.querySelector('.stat-num');
    if (num && num.textContent.trim() === '0') tile.classList.add('no-data');
  });

  // New since last visit badges
  const lastVisit = parseInt(localStorage.getItem('cc-last-visit') || '0');
  const now = Date.now();
  localStorage.setItem('cc-last-visit', now.toString());
  if (lastVisit > 0) {
    document.querySelectorAll('.tl-entry').forEach(function(entry) {
      const dateEl = entry.querySelector('.tl-date');
      if (!dateEl) return;
      const entryTime = new Date(dateEl.textContent.trim()).getTime();
      if (entryTime > lastVisit && entryTime < now) {
        const titleEl = entry.querySelector('.tl-title');
        if (titleEl && !titleEl.querySelector('.new-badge')) {
          const badge = document.createElement('span');
          badge.className = 'new-badge';
          badge.textContent = 'NEW';
          titleEl.insertBefore(badge, titleEl.firstChild);
        }
      }
    });
  }

  // Dynamically add Mark All Seen button to alerts card header
  const alertItems = document.querySelectorAll('.alert-item');
  if (alertItems.length > 0) {
    const alertHdr = document.querySelector('.card-alert .card-hdr');
    if (alertHdr && !alertHdr.querySelector('.mark-all-btn')) {
      const markBtn = document.createElement('button');
      markBtn.id = 'mark-all-alerts';
      markBtn.className = 'ctrl-btn mark-all-btn';
      markBtn.title = 'Mark all as seen';
      markBtn.textContent = '\u2713 Mark All Seen';
      markBtn.addEventListener('click', function(e) { e.stopPropagation(); markAllAlertsSeen(e); });
      const toggleIcon = alertHdr.querySelector('.toggle-icon');
      if (toggleIcon) alertHdr.insertBefore(markBtn, toggleIcon);
      else alertHdr.appendChild(markBtn);
    }
  }

  // Tab change count badges
  const tabCounts = {};
  document.querySelectorAll('.section-group').forEach(function(sg) {
    const tab = sg.getAttribute('data-tab');
    if (!tab || tab === 'history') return;
    const count = sg.querySelectorAll('.item-row:not(.no-change)').length;
    tabCounts[tab] = (tabCounts[tab] || 0) + count;
  });
  document.querySelectorAll('.tab-btn').forEach(function(btn) {
    const tab = btn.getAttribute('data-tab');
    const count = tabCounts[tab];
    if (count > 0 && !btn.querySelector('.tab-badge')) {
      const badge = document.createElement('span');
      badge.className = 'tab-badge';
      badge.textContent = count;
      btn.appendChild(badge);
    }
  });

  // History 7-day digest nav
  const histSec = document.querySelector('.section-group[data-tab="history"]');
  if (histSec) {
    const card = histSec.querySelector('.card');
    if (card && !histSec.querySelector('.hist-nav')) {
      const navDiv = document.createElement('div');
      navDiv.className = 'hist-nav';
      navDiv.innerHTML = '<span style="font-size:.75rem;color:var(--muted);font-weight:600">View:</span>' +
        '<button class="hist-nav-btn active" data-hist-view="week">Last 7 Days</button>' +
        '<button class="hist-nav-btn" data-hist-view="month">Last 30 Days</button>' +
        '<button class="hist-nav-btn" data-hist-view="all">All History</button>';
      navDiv.querySelectorAll('.hist-nav-btn').forEach(function(b) {
        b.addEventListener('click', function() { setHistoryView(b); });
      });
      histSec.insertBefore(navDiv, card);
      setHistoryView(navDiv.querySelector('[data-hist-view="all"]'));
    }
  }
}

function applyHistoryFilters() {
  const activeViewBtn = document.querySelector('.hist-nav-btn.active');
  const view = activeViewBtn ? activeViewBtn.getAttribute('data-hist-view') : 'week';
  const activeFilterBtn = document.querySelector('.tl-filter-btn.active');
  const cats = activeFilterBtn ? activeFilterBtn.dataset.cat.split(',') : ['all'];
  const daysBack = view === 'month' ? 30 : 7;
  const cutoff = new Date();
  cutoff.setDate(cutoff.getDate() - daysBack);
  document.querySelectorAll('.tl-entry').forEach(function(entry) {
    let showByDate = true;
    if (view !== 'all') {
      const dateEl = entry.querySelector('.tl-date');
      showByDate = dateEl ? new Date(dateEl.textContent.trim() + 'T00:00:00') >= cutoff : true;
    }
    const showByCat = cats[0] === 'all' || cats.includes(entry.dataset.cat);
    entry.style.display = (showByDate && showByCat) ? '' : 'none';
  });
}

function setHistoryView(btn) {
  document.querySelectorAll('.hist-nav-btn').forEach(function(b) { b.classList.remove('active'); });
  if (btn) btn.classList.add('active');
  applyHistoryFilters();
}

document.addEventListener('click', function(e) {
  const box = document.getElementById('keys-hint-box');
  const btn = document.getElementById('keys-hint-btn');
  if (box && box.classList.contains('visible') && !box.contains(e.target) && e.target !== btn) {
    box.classList.remove('visible');
  }
});

document.addEventListener('DOMContentLoaded', function() {
  initAlertDismiss();
  initEnhancements();
  const params = new URLSearchParams(window.location.search);
  const requestedTab = params.get('tab');
  if (['us', 'intl', 'eu', 'history'].includes(requestedTab)) {
    const tabButton = document.querySelector('.tab-btn[data-tab="' + requestedTab + '"]');
    if (tabButton) switchTab(tabButton);
  }
  const targetId = window.location.hash.slice(1);
  if (targetId) {
    setTimeout(function() {
      const target = document.getElementById(targetId);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 100);
  }
});

function switchTab(btn) {
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            const tab = btn.dataset.tab;
            // Show/hide NATO and EU tab panes
            document.querySelectorAll('.section-group[data-tab]').forEach(p => {
                p.classList.toggle('tab-active', p.dataset.tab === tab);
            });
            // Show/hide US sections (those without data-tab attribute, inside .grid)
            document.querySelectorAll('.grid > .section-group:not([data-tab])').forEach(p => {
                p.classList.toggle('tab-us-hidden', tab !== 'us');
            });

            // Auto-collapse alerts when leaving US tab (never force-expand)
            const alertCard=document.getElementById('sec-alerts');
            if(alertCard){
              const alertBody=alertCard.nextElementSibling;
              const alertIcon=alertCard.querySelector('.toggle-icon');
              const isUS=(btn.dataset.tab==='us'||!btn.dataset.tab);
              if(!isUS&&alertBody&&!alertBody.classList.contains('collapsed')){
                alertBody.classList.add('collapsed');
                if(alertIcon)alertIcon.textContent='\u25ba';
              }
            }
        }
  

      function navigateTo(sectionId) {
        const section = document.getElementById(sectionId);
        if (!section) return;
        // Determine target tab: intl/eu panes carry data-tab; US sections have none
        const pane = section.closest('.section-group[data-tab]');
        const targetTab = pane ? pane.dataset.tab : 'us';
        const activeBtn = document.querySelector('.tab-btn.active');
        if (!activeBtn || activeBtn.dataset.tab !== targetTab) {
          const btn = document.querySelector('.tab-btn[data-tab="' + targetTab + '"]');
          if (btn) switchTab(btn);
        }
        // Expand the section's first collapsed card
        const firstCard = section.querySelector('.card-hdr');
        if (firstCard) {
          const body = firstCard.nextElementSibling;
          if (body && body.classList.contains('collapsed')) toggleCard(firstCard);
        }
        // Scroll after tab switch reflow
        setTimeout(() => {
          section.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 50);
      }

function filterHistory(btn) {
  // Update active button
  document.querySelectorAll('.tl-filter-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  applyHistoryFilters();
}
{% endif %}
</script>
</body>
</html>
"""


# -- RSS feed builder ---------------------------------------------------------
def _build_rss(diff: dict, generated_at: str) -> str:
    """Return an RSS 2.0 XML string summarising the diff."""
    items_xml = []

    for pp in diff.get("niap", {}).get("pps", {}).get("added", []):
        title = f"New PP: {pp.get('pp_short_name', '')}"
        link  = f"https://www.niap-ccevs.org/Profile/PP.cfm?id={pp.get('pp_id', '')}"
        items_xml.append(
            f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
            f"<description>{xml_escape(pp.get('pp_name', ''))}</description></item>"
        )

    for pp in diff.get("niap", {}).get("pps", {}).get("removed", []):
        title = f"Removed PP: {pp.get('pp_short_name', '')}"
        link  = f"https://www.niap-ccevs.org/Profile/PP.cfm?id={pp.get('pp_id', '')}"
        items_xml.append(
            f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
            f"<description>{xml_escape(pp.get('pp_name', ''))}</description></item>"
        )

    for kind in ("revised", "content_changes"):
        for pp in diff.get("niap", {}).get("pps", {}).get(kind, []):
            title = f"NIAP PP Revised: {pp.get('pp_short_name', '')}"
            link = pp.get("document_url") or (
                f"https://www.niap-ccevs.org/Profile/PP.cfm?id={pp.get('pp_id', '')}"
            )
            detail = ", ".join(pp.get("changed_fields", [])) or "published document changed"
            items_xml.append(
                f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
                f"<description>{xml_escape(detail)}</description></item>"
            )

    for td in diff.get("niap", {}).get("tds", {}).get("added", []):
        title = f"New TD: {td.get('identifier', '')}"
        items_xml.append(
            f"<item><title>{xml_escape(title)}</title>"
            f"<link>https://www.niap-ccevs.org/</link>"
            f"<description>{xml_escape(td.get('pp_short_name', ''))}</description></item>"
        )

    niap_content = diff.get("niap", {})
    for section, kinds in (
        ("news", ("added", "revised", "deactivated", "reactivated", "removed")),
        ("events", ("added", "revised", "deactivated", "reactivated", "removed")),
        ("policies", ("added", "revised", "archived", "reactivated", "removed")),
    ):
        for kind in kinds:
            for item in niap_content.get(section, {}).get(kind, []):
                item_title = (
                    item.get("title") or item.get("policy_title")
                    or item.get("name") or f"NIAP {config.niap_section_label(section)}"
                )
                title = f"NIAP {config.niap_section_label(section)} {kind}: {item_title}"
                link = item.get("link") or item.get("url") or (
                    "https://www.niap-ccevs.org/policies"
                    if section == "policies" else
                    "https://www.niap-ccevs.org/announcements"
                )
                date = (
                    item.get("date") or item.get("posted")
                    or item.get("policy_date") or item.get("moddate") or ""
                )
                items_xml.append(
                    f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
                    f"<description>{xml_escape(date)}</description></item>"
                )

    for lab, lab_items in diff.get("cctl_labs", {}).items():
        for it in (lab_items or []):
            title = f"[{lab}] {it.get('title', '')}"
            link  = it.get("link", "#")
            items_xml.append(
                f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
                f"<description>{xml_escape(it.get('summary', '')[:200])}</description></item>"
            )

    for cp_name, cp in diff.get("csfc", {}).get("selection_links", {}).items():
        if cp.get("changed"):
            link = (
                cp.get("new_href") or cp.get("old_href")
                or "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Components-List/"
            )
            items_xml.append(
                f"<item><title>{xml_escape('CSfC Selection Updated: ' + cp_name)}</title>"
                f"<link>{xml_escape(link)}</link>"
                f"<description>Component selection document updated.</description></item>"
            )

    csfc_urls = {
        "apl": "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Components-List/",
        "announcements": "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Announcements/",
    }
    for page_key, page_diff in diff.get("csfc", {}).get("pages", {}).items():
        if page_key not in csfc_urls:
            continue
        for kind in ("added", "removed"):
            for item in page_diff.get(kind, []):
                label = "Component" if page_key == "apl" else "Announcement"
                change_label = "Added" if kind == "added" else "Removed"
                title = f"CSfC {label} {change_label}: {(item.get('text') or '')[:80]}"
                link = item.get("href") or csfc_urls[page_key]
                items_xml.append(
                    f"<item><title>{xml_escape(title)}</title>"
                    f"<link>{xml_escape(link)}</link>"
                    f"<description>CSfC {xml_escape(page_key)} item {change_label.lower()}.</description></item>"
                )

    for kind in ("added", "removed", "updated"):
        for document in diff.get("csfc", {}).get("documents", {}).get(kind, []):
            title = f"CSfC Capability Package {kind.title()}: {document.get('label') or document.get('key', '')}"
            link = document.get("url") or document.get("old_url") or "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Capability-Packages/"
            items_xml.append(
                f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
                f"<description>Tracked capability-package document changed.</description></item>"
            )

    for page_key, page_diff in diff.get("cc_crypto", {}).get("pages", {}).items():
        for item in page_diff.get("added", []):
            link = item.get("href", "https://www.commoncriteriaportal.org/")
            items_xml.append(
                f"<item><title>{xml_escape('CC Crypto: ' + (item.get('text') or page_key)[:80])}</title>"
                f"<link>{xml_escape(link)}</link>"
                f"<description>New item on CC Crypto {xml_escape(page_key)} page.</description></item>"
            )

    for kind in ("added", "removed", "updated"):
        for document in diff.get("ietf_cnsa", {}).get(kind, []):
            title = f"IETF CNSA {kind.title()}: {document.get('title') or document.get('name', '')}"
            link = document.get("document_url") or "https://datatracker.ietf.org/"
            items_xml.append(
                f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
                f"<description>{xml_escape(', '.join(document.get('changed_fields', [])))}</description></item>"
            )
    for document in diff.get("ietf_cnsa", {}).get("rfc9846_adoption", []):
        items_xml.append(
            f"<item><title>RFC 9846 adopted by the CNSA 2.0 TLS profile</title>"
            f"<link>{xml_escape(document.get('document_url') or 'https://datatracker.ietf.org/doc/rfc9846/')}</link>"
            f"<description>TLS profile reference transition detected.</description></item>"
        )
    for kind in ("added", "removed", "updated"):
        for project in diff.get("ieee_pqc", {}).get(kind, []):
            title = f"IEEE 802.11bt {kind.title()}: {project.get('draft') or 'status update'}"
            link = project.get("timeline_url") or "https://www.ieee802.org/11/Reports/802.11_Timelines.htm"
            items_xml.append(
                f"<item><title>{xml_escape(title)}</title><link>{xml_escape(link)}</link>"
                f"<description>{xml_escape(project.get('status_text', ''))}</description></item>"
            )

    for alert in diff.get("alerts", []):
        items_xml.append(
            f"<item><title>{xml_escape('ALERT: ' + alert.get('source', '') + ' – ' + alert.get('title', ''))}</title>"
            f"<link>https://kr15tyk.github.io/CC-pulse/cc_dashboard.html</link>"
            f"<description>{xml_escape('Kind: ' + alert.get('kind', '') + ' | Keywords: ' + ', '.join(alert.get('matched_keywords', [])))}</description></item>"
        )

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0"><channel>\n'
        f'<title>CC Pulse</title>\n'
        f'<link>https://kr15tyk.github.io/CC-pulse/cc_dashboard.html</link>\n'
        f'<description>Common Criteria monitoring - {generated_at}</description>\n'
        + "\n".join(items_xml)
        + "\n</channel></rss>\n"
    )
    return xml


# -- Main render entry point --------------------------------------------------
def render_dashboard(diff: dict, output_dir: str = "docs") -> tuple[str, ...]:
    """Write the standalone page and return non-fatal dashboard warning codes."""
    os.makedirs(output_dir, exist_ok=True)
    ET = ZoneInfo("America/New_York")
    generated_at = datetime.now(ET).strftime("%Y-%m-%d %H:%M ET")

    # Compute totals
    niap         = diff.get("niap", {})
    # Mixed-version history is expected during rollout. Seed the newer NIAP
    # content shapes so old diff files can still be re-rendered safely.
    for section, kinds in {
        "news": ("added", "revised", "deactivated", "reactivated", "removed"),
        "events": ("added", "revised", "deactivated", "reactivated", "removed"),
        "policies": ("added", "revised", "archived", "reactivated", "removed"),
    }.items():
        changes = niap.setdefault(section, {})
        for kind in kinds:
            changes.setdefault(kind, [])
    pps          = niap.get("pps", {})
    for kind in ("added", "removed", "sunset_changes", "status_changes", "revised", "content_changes"):
        pps.setdefault(kind, [])
    tds          = niap.get("tds", {})
    cisco        = niap.get("cisco_ndcpp", {})
    pcl_all      = niap.get("pcl_all", {})
    in_eval      = niap.get("in_evaluation", {})
    news         = niap.get("news", {})
    events       = niap.get("events", {})
    policies     = niap.get("policies", {})

    niap_pp_total   = (len(pps.get("added", [])) + len(pps.get("removed", [])) +
                       len(pps.get("sunset_changes", [])) + len(pps.get("status_changes", [])) +
                       len(pps.get("revised", [])) + len(pps.get("content_changes", [])))
    niap_td_total   = len(tds.get("added", [])) + len(tds.get("removed", []))
    cisco_total     = (len(cisco.get("added", [])) + len(cisco.get("removed", [])) +
                       len(cisco.get("newly_archived", [])))
    pcl_all_total   = (len(pcl_all.get("added", [])) + len(pcl_all.get("removed", [])) +
                       len(pcl_all.get("newly_archived", [])))
    in_eval_added   = len(in_eval.get("added", []))
    in_eval_removed = len(in_eval.get("removed", []))
    in_eval_total   = in_eval_added + in_eval_removed
    in_eval_current = in_eval.get("current_count", 0)
    niap_news_total = sum(
        len(collection.get(kind, []))
        for collection in (news, events)
        for kind in ("added", "revised", "deactivated", "reactivated", "removed")
    )
    niap_policy_total = sum(
        len(policies.get(kind, []))
        for kind in ("added", "revised", "archived", "reactivated", "removed")
    )

    cctl_total      = sum(len(v) for v in diff.get("cctl_labs", {}).values() if v)
    csfc_diff       = diff.get("csfc", {})
    csfc_diff.setdefault("documents", {"added": [], "removed": [], "updated": []})
    csfc_total      = sum(1 for cp in csfc_diff.get("selection_links", {}).values()
                          if cp.get("changed"))
    csfc_total     += sum(
        len(page_diff.get("added", [])) + len(page_diff.get("removed", [])) + len(page_diff.get("updated", []))
        for page_key, page_diff in csfc_diff.get("pages", {}).items()
        if page_key in ("apl", "announcements") and isinstance(page_diff, dict)
    )
    csfc_total     += sum(
        len(csfc_diff["documents"].get(kind, []))
        for kind in ("added", "removed", "updated")
    )
    cc_crypto_total = sum(len(p.get("added", [])) for p in diff.get("cc_crypto", {}).get("pages", {}).values() if isinstance(p, dict))
    alert_total     = len(diff.get("alerts", []))

    ietf_diff = diff.setdefault(
        "ietf_cnsa", {"added": [], "removed": [], "updated": [], "rfc9846_adoption": []}
    )
    ieee_diff = diff.setdefault("ieee_pqc", {"added": [], "removed": [], "updated": []})
    ietf_total = sum(len(ietf_diff.get(kind, [])) for kind in ("added", "removed", "updated"))
    ietf_total += len(ietf_diff.get("rfc9846_adoption", []))
    ieee_total = sum(len(ieee_diff.get(kind, [])) for kind in ("added", "removed", "updated"))
    standards_total = ietf_total + ieee_total

    niap_total_stat = (
        niap_pp_total + niap_td_total + cisco_total + pcl_all_total
        + in_eval_total + niap_news_total + niap_policy_total
    )
    cctl_total_stat = cctl_total
    csfc_total_stat = csfc_total


    # CC Portal totals
    ccp                 = diff.get("cc_portal", {})
    cc_portal_news_n    = len(ccp.get("news", {}).get("added", []))
    cc_portal_pps_n     = len(ccp.get("pps", {}).get("added", []))
    cc_portal_prod_n    = len(ccp.get("products", {}).get("added", []))
    cc_portal_total     = cc_portal_news_n + cc_portal_pps_n + cc_portal_prod_n
    cc_portal_total_stat = cc_portal_total

    # NATO NIAPCL totals
    nato_diff = diff.get("nato", {})
    nato_total = (
        len(nato_diff.get("cisco_added", [])) +
        len(nato_diff.get("cisco_removed", [])) +
        sum(len(v.get("added", [])) for v in nato_diff.get("pages", {}).values())
    )

    # EUCC totals
    eucc_diff = diff.get("eucc", {})
    eucc_req_total  = len(eucc_diff.get("pages", {}).get("requirements", {}).get("added", []))
    eucc_cert_total = (
        len(eucc_diff.get("cisco_added", [])) +
        len(eucc_diff.get("pages", {}).get("certificates", {}).get("added", []))
    )
    eucc_total = eucc_req_total + eucc_cert_total

    view = diff.get("_view")
    history_entries = _build_history() if view is None else []



    recent_diffs = _load_recent_diffs() if view is None else []
    # Last-active dates: find most recent diff where each section had changes
    def _last_active(section_key):
        for d in reversed(recent_diffs):
            counts = _section_daily_counts([d], section_key)
            if counts and counts[0] > 0:
                return d.get("period_end", "")[:10]
        return None
    last_active = {k: _last_active(k) for k in [
        "niap_pp","niap_td","niap_news","cctl","csfc",
        "cc_crypto","cc_portal","pcl_all","in_eval"
    ]}

    # Render template. autoescape=True so scraped/vendor-controlled strings
    # (product names, RSS titles, hrefs) can't inject markup into the public
    # dashboard. noindex_meta is the only trusted-HTML variable — marked | safe
    # at its use site.
    template_dir = os.path.join(os.path.dirname(__file__), "dashboard_templates")
    env = Environment(autoescape=True, loader=FileSystemLoader(template_dir))
    # Keep the standalone history payload small without bypassing Jinja's
    # script-safe escaping of angle brackets and other sensitive characters.
    env.policies["json.dumps_kwargs"] = {"ensure_ascii": False, "separators": (",", ":")}

    def _safe_url(u):
        """Blank out hrefs that don't use a safe scheme. autoescape handles
        metacharacters, but javascript:/data: URLs contain none and would
        otherwise render as clickable. Applied via the |safe_url filter."""
        u = ("" if u is None else str(u)).strip()
        low = u.lower()
        if low.startswith(("http://", "https://", "mailto:")) or u.startswith("/"):
            return u
        return ""

    env.filters["safe_url"] = _safe_url
    explorer = _explorer_data(view, _safe_url) if view is not None else None
    groups, tiles, incomplete = [], [], {}
    if explorer:
        # Use the same source grouping for Today, Activity, and milestones.
        # Relevance tags also describe cross-listings and serve the RSS feeds.
        areas = {key: area for key, _, area, _ in _GROUPS}
        sources = {r.get("source", "") for field in ("events", "milestones")
                   for r in explorer[field]}
        explorer["areas"] = {s: areas.get(_source_group(s), "intl") for s in sorted(sources)}
        # Expose only a status for each public source, never collection diagnostics.
        health = diff.get("source_health") or {}
        states = {v.get("label", k): v.get("status") for k, v in health.items()
                  if isinstance(v, dict)} if isinstance(health, dict) else {}

        def public_status(name, stamp):
            if name.startswith("NATO"):
                return "Manual" if stamp else "Capture age unknown"
            if not stamp:
                return "Unavailable"
            if states.get(name) not in (None, "healthy") or stamp < explorer["as_of"]:
                return "Retained"
            return "Current"

        explorer["health"] = {name: public_status(name, stamp) for name, stamp in explorer["freshness"].items()}
        groups = _daily_groups(explorer["today"])
        tiles, incomplete = _daily_tiles(explorer, groups, alert_total, health)
    tmpl = env.from_string(DASHBOARD_TEMPLATE)
    html = tmpl.render(
        diff            = diff,
        generated_at    = generated_at,
        collected_at    = _collected_at(diff.get("period_end")),
        explorer        = explorer,
        client_data     = {k: v for k, v in (explorer or {}).items() if k not in ("today", "freshness")},
        groups          = groups,
        tiles           = tiles,
        incomplete      = incomplete,
        niap_pp_total   = niap_pp_total,
        niap_td_total   = niap_td_total,
        cisco_total     = cisco_total,
        niap_news_total = niap_news_total,
        niap_policy_total = niap_policy_total,
        cctl_total      = cctl_total,
        csfc_total      = csfc_total,
        cc_crypto_total = cc_crypto_total,
        ietf_total      = ietf_total,
        ieee_total      = ieee_total,
        standards_total = standards_total,
        alert_total     = alert_total,
        niap_total_stat = niap_total_stat,
        cctl_total_stat = cctl_total_stat,
        csfc_total_stat = csfc_total_stat,
        cc_portal_total      = cc_portal_total,
        cc_portal_total_stat = cc_portal_total_stat,
        period_start         = diff.get("period_start", ""),
        pcl_all_total        = pcl_all_total,
        in_eval_added        = in_eval_added,
        in_eval_removed      = in_eval_removed,
        in_eval_total        = in_eval_total,
        in_eval_current      = in_eval_current,
        period_end           = diff.get("period_end", ""),
        last_active          = last_active,
        watch_keywords       = config.WATCH_KEYWORDS,
        government_terms     = list(getattr(config, "CC_RELEVANCE_KEYWORDS", ())),
        competitor_alerts    = bool(getattr(config, "COMPETITOR_ALERT_VENDORS", ())),
        alert_category       = classification,
        alert_title          = alert_title,
        history_entries      = history_entries,
        nato_total           = nato_total,
        eucc_total           = eucc_total,
        eucc_req_total       = eucc_req_total,
        eucc_cert_total      = eucc_cert_total,
        config_nato_url      = config.NATO_NIAPCL_URL,
        config_eucc_req_url  = config.EUCC_REQUIREMENTS_URL,
        config_eucc_cert_url = config.EUCC_CERTIFICATES_URL,
        config_csfc_components_url = config.CSFC_PRODUCT_LIST_URL,
        config_csfc_schedule_url = config.CSFC_BASE + config.CSFC_PAGES["schedule"] if config.CSFC_PAGES.get("schedule") else "",
        config_csfc_announcements_url = config.CSFC_BASE + config.CSFC_PAGES["announcements"],
        config_csfc_cap_packages_url = config.CSFC_BASE + config.CSFC_PAGES.get("cap_packages", "/Resources/Commercial-Solutions-for-Classified-Program/Capability-Packages/"),
        noindex_meta         = '<meta name="robots" content="noindex, nofollow">' if config.STAGING_DIR in output_dir else '',
    )

    html_path = os.path.join(output_dir, "cc_dashboard.html")
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(line.rstrip() for line in html.splitlines()) + "\n")
    log.info("Dashboard written to %s", html_path)

    # The production runner publishes the rolling feeds from the event store.
    if view is not None:
        return ("competitor_catalog_unavailable",) if explorer["catalog_unavailable"] else ()
    rss = _build_rss(diff, generated_at)
    rss_path = os.path.join(output_dir, "cc_pulse.rss")
    with open(rss_path, "w", encoding="utf-8") as fh:
        fh.write(rss)
    log.info("RSS feed written to %s", rss_path)
    return ()
