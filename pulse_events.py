"""Project input records into a small public change history shared by every channel."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import config
from scripts.nato_links import with_product_links
from source_health import component_rows

DASHBOARD = "https://kr15tyk.github.io/CC-pulse/cc_dashboard.html"
REMINDERS = (90, 60, 30, 14, 7, 0)
NIAP = {"pcl_all": "NIAP PCL", "in_evaluation": "NIAP PCL", "cisco_ndcpp": "NIAP PCL",
        "pps": "NIAP Protection Profiles", "tds": "NIAP TD", "news": "NIAP News",
        "events": "NIAP Events", "policies": "NIAP Policies"}
KIND = {"added": "new", "removed": "removed", "updated": "updated", "revised": "updated",
        "newly_archived": "archived", "archived": "archived", "deactivated": "deactivated",
        "reactivated": "reactivated", "sunset_changes": "sunset", "content_changes": "updated",
        "status_changes": "updated", "version_changes": "updated", "list_updates": "updated",
        "rfc9846_adoption": "updated"}
SOURCES = {
    "NIAP News": config.NIAP_ANNOUNCEMENTS_URL, "NIAP Events": config.NIAP_ANNOUNCEMENTS_URL,
    "NIAP Policies": config.NIAP_POLICIES_URL, "NATO NIAPCL": config.NATO_NIAPCL_URL,
    "EUCC Certificates": config.EUCC_CERTIFICATES_URL, "EUCC Requirements": config.EUCC_REQUIREMENTS_URL,
    "CSfC APL": config.CSFC_PRODUCT_LIST_URL, "ND iTC RFIs": config.ND_ITC_TD_URL,
    "CC Portal News": "https://www.commoncriteriaportal.org/news/",
    "CC Portal Products": "https://www.commoncriteriaportal.org/products/",
    "CC Portal PPs": "https://www.commoncriteriaportal.org/pps/",
    "IEEE PQC": config.IEEE_80211_TIMELINE_URL,
}


def clean(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(filter(None, (clean(x) for x in value)))
    if isinstance(value, dict):
        return pick(value, "pp_short_name", "name", "title", "pp_name", "id")
    return " ".join(re.sub(r"[\x00-\x1f\ufffe\uffff]|<[^>]*>", " ", str(value)).split())


def pick(row, *keys):
    for k in keys:
        if row.get(k) not in (None, "", [], {}):
            return clean(row[k])
    return ""


def safe_link(value):
    try:
        parsed = urlsplit(value)
        if parsed.scheme in ("https", "http") and parsed.hostname and not parsed.username:
            return value
    except ValueError:
        pass
    return ""


def identifier(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:24]


def _public_source(item):
    """Relabel previously stored feed entries without changing their IDs or RSS GUIDs."""
    source = item["source"].removeprefix("CSfC Feed · ")
    if source.startswith(("NSA ", "CISA ", "DISA ")):
        return dict(item, source=source, scope="NSA / CISA news")
    if source.startswith("CSfC "):
        return dict(item, scope="CSfC products" if source == "CSfC APL" else "CSfC program")
    return item


def _transition(row):
    before, after = [], []
    old = dict(row.get("old_values") or {})
    for field in ("status", "sunset", "sunset_date", "version", "revision", "workflow_state",
                  "expires", "document_filename", "cnsa_markers", "text", "moddate", "href",
                  "phase", "projected_release", "highlights"):
        if (field == "status" and "status_sort" in old) or (field == "sunset" and "sunset_date" in old):
            continue
        for prefix in ("old_", "_old_"):
            if prefix + field in row:
                old.setdefault(field, row[prefix + field])
    for field, value in old.items():
        if "sha256" in field or field.startswith("_"):
            continue
        new = row.get("new_" + field, row.get(field))
        if clean(new) == clean(value):
            continue
        label = field.replace("status_sort", "status").replace("_", " ") + " " if len(old) > 1 else ""
        if field.endswith("_date") and iso(value) != iso(new):
            value, new = iso(value) or value, iso(new) or new
        before.append(label + (clean(value)[:240] or "unset"))
        after.append(label + (clean(new)[:240] or "unset"))
    return " · ".join(before), " · ".join(after)


def _listed_date(value):
    """Only classify real dates or ISO timestamps from a registry or comparison."""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip()).date().isoformat()
        except ValueError:
            pass
    return ""


def niap_sunset_context(row, day):
    """A past listed date does not change NIAP's status or establish an extension."""
    if (row.get("status_sort") or row.get("status")) != "Certified":
        return {}
    sunset, observed = _listed_date(row.get("sunset_date")), _listed_date(day)
    if not sunset or not observed or sunset >= observed:
        return {}
    result = {"sunset_date": sunset, "past_sunset": True}
    maintenance = row.get("active_maintenances")
    if isinstance(maintenance, list):
        count = sum(1 for item in maintenance if isinstance(item, dict)
                    and (item.get("maintenance_id") or item.get("title") or item.get("completion_date")))
        if count:
            result["maintenance_count"] = count
    return result


def _portal_archive_note(item):
    if not item.get("archive_timing"):
        return ""
    when = "before" if item["archive_timing"] == "before" else "on or after"
    return f'Detected {when} listed archive date {item["archive_date"]}'


def record(day, source, kind, row):
    """Whitelist fields. Never publish raw collector responses or diagnostic data."""
    component = source == "CSfC APL"
    if component:
        # A product can be listed in multiple roles or software versions.
        # Legacy saved rows had only text. Preserve those permalinks.
        original_role = row.get("type")
        original_version = pick(row, "version")
        normalized = component_rows([row])
        if normalized:
            row = normalized[0]
    title = pick(row, "product_name", "policy_title", "pp_name", "name", "title", "object_name",
                 "question", "label", "key", "text", "subject", "identifier", "document_url", "href", "link")
    if source.startswith(("IETF", "IEEE")):
        title = pick(row, "title", "name", "project") or title
    vendor = pick(row, "vendor_id_name", "vendor", "manufacturer")
    if source == "CC Portal Products" and not vendor:
        vendor = clean(row.get("title")).partition(": ")[0] if ": " in clean(row.get("title")) else ""
    pid = pick(row, "product_id", "identifier", "pp_id", "policy_num", "id", "rfi_id", "object_id", "key")
    profile = pick(row, "protection_profiles", "protection_profile", "pp_short_name", "pps")
    url = safe_link(pick(row, "document_url", "url", "href", "link", "pdf"))
    if source == "NIAP PCL" and pid:
        url = f"{config.NIAP_BASE}/products/{pid}"
    elif source == "NIAP TD" and pid:
        url = f"{config.NIAP_BASE}/technical-decisions/{pid}"
    elif source == NIAP["pps"] and pid and not url:
        url = f"{config.NIAP_BASE}/Profile/PP.cfm?id={pid}"
    tags = []
    if source == "NATO NIAPCL" or re.search(r"\bcisco\b", vendor + " " + title, re.I):
        tags.append("cisco")
    if source.startswith(("CC Portal", "EUCC", "NATO")):
        tags.append("international")
    if source.startswith(("ND iTC", "IETF", "IEEE", "CC Crypto", "NIAP TD", "NIAP Protection",
                          "NIAP Policies", "CC Portal PPs", "EUCC Requirements", "CSfC Documents",
                          "CSfC Schedule", "CSfC Cap Packages")):
        tags.append("standards")
    if source.startswith(("CCTL", "NIAP PCL", "CC Portal Products", "CSfC APL", "EUCC Certificates",
                          "NIAP News", "CSfC Feed", "NIST")):
        tags.append("industry")
    before, after = _transition(row)
    if source == "NIAP PCL" and kind == "archived" and not before:
        before, after = "Certified", "Archived"
    detail = [pick(row, "status_sort", "status", "workflow_state"), pick(row, "type", "category"),
              pick(row, "scheme"), pick(row, "assigned_lab_name")]
    date_value = iso(pick(row, "certified", "cert_date", "certification_date"))
    extra = {}
    if component:
        version = pick(row, "version")
        extra.update(role=pick(row, "type"), vid=pick(row, "v_id"), version=version,
                     csfc_status="Removed" if kind == "removed" else "Listed",
                     csfc_date=date_value, lab=pick(row, "lab"), notes=pick(row, "notes"),
                     compliance=pick(row, "compliance"), csfc_url=config.CSFC_PRODUCT_LIST_URL)
        if day:
            detail.extend([version and "Software " + version, date_value and "NIAP date " + date_value])
    elif source == "CSfC Schedule":
        # NSA may report a quarter, "TBD" or "Released". These aren't deadlines.
        release = pick(row, "projected_release")
        detail.extend([pick(row, "version"), pick(row, "phase"),
                       release and "Release · " + release, pick(row, "highlights")])
    elif date_value and day:
        detail.append("Certified " + date_value)
    if source.removeprefix("CSfC Feed · ").startswith("CISA ") and row.get("published"):
        # The feed can arrive a day after publication. Keep the observation date
        # and original node ID for identity even when the timestamp is unusable.
        published = pick(row, "published")
        try:
            stamp = parsedate_to_datetime(published).date().isoformat()
        except (ValueError, TypeError, OverflowError):
            stamp = _listed_date(published)
        if stamp:
            detail.append("Published " + stamp)
    if kind == "removed" and source in ("CC Portal Products", "EUCC Certificates", "NIAP PCL"):
        detail.insert(0, "No longer on the monitored list")
    if source == "CC Portal Products" and kind == "removed":
        # This is when the absence was observed, not an effective withdrawal date.
        archive, observed = _listed_date(row.get("archive_date")), _listed_date(day)
        if archive and observed:
            extra.update(archive_date=archive,
                         archive_timing="before" if observed < archive else "on_or_after")
            detail.insert(1, _portal_archive_note(extra))
    if source == "NIAP PCL" and kind not in ("removed", "archived"):
        extra.update(niap_sunset_context(row, day))
        if extra.get("past_sunset"):
            detail.append(f'Listed sunset {extra["sunset_date"]} passed')
            if extra.get("maintenance_count"):
                detail.append("Maintenance on file")
    fields = [f.replace("status_sort", "status").replace("_", " ") for f in row.get("changed_fields", []) if "sha256" not in f]
    if fields:
        detail.append("Changed " + ", ".join(fields))
    if row.get("hash_changed") or "content_sha256" in row.get("changed_fields", []):
        detail.append("Document content changed")
    if row.get("references_rfc9846") and source.startswith("IETF"):
        detail.append("References RFC 9846")
    # An APL product may appear under several component roles with the same VID.
    key = pid or url or title
    if source == "ND iTC AWL":
        key = (pick(row, "list", "list_name"), pid or pick(row, "object_name") or title)
    elif component:
        key = (url or title, title, original_role)
        if original_version:
            key += (original_version,)
    elif source == "CSfC Schedule":
        key = title
    elif not pid and (not url or url == SOURCES.get(source) or source.startswith("NATO")):
        key = title.casefold()
    if source == "NATO NIAPCL":
        extra["catalogue_search"] = not url or url == config.NATO_NIAPCL_URL
    return _public_source(dict(
        id=identifier(day, source, key), date=day, source=source, kind=kind,
        title=title or pid or source, detail=" · ".join(filter(None, detail)),
        url=url or SOURCES.get(source, ""), vendor=vendor, product_id=pid,
        profile=profile, before=before, after=after, tags=tags, **extra))


def _records(diff):
    niap = diff.get("niap", {})
    leaving = {r.get("product_id"): r for r in niap.get("in_evaluation", {}).get("removed", [])}
    certified = {r.get("product_id") for r in niap.get("pcl_all", {}).get("added", [])}
    for key, source in NIAP.items():
        for change, rows in niap.get(key, {}).items():
            if change not in KIND:
                continue
            for row in rows:
                pid = row.get("product_id")
                kind = KIND[change]
                if key == "in_evaluation":
                    if pid in certified:
                        continue
                    kind = {"added": "evaluation", "removed": "left evaluation"}.get(change, kind)
                elif source == "NIAP PCL" and change == "added":
                    kind = "certified" if row.get("status_sort") == "Certified" else "listed"
                    if pid in leaving:
                        row = {**row, "old_status": row.get("old_status") or leaving[pid].get("old_status")
                               or leaving[pid].get("status_sort"), "new_status": "Certified"}
                yield source, kind, row
    groups = [(f"CC Portal {name}", diff.get("cc_portal", {}).get(key, {}))
              for key, name in (("products", "Products"), ("pps", "PPs"), ("news", "News"))]
    nd = diff.get("nd_itc", {})
    groups.extend([("ND iTC RFIs", nd.get("nit_rfis", {})), ("ND iTC AWL", nd.get("awl", {})),
                   ("IETF CNSA", diff.get("ietf_cnsa", {})), ("IEEE PQC", diff.get("ieee_pqc", {})),
                   ("CSfC Documents", diff.get("csfc", {}).get("documents", {}))])
    for domain, label in (("csfc", "CSfC"), ("cc_crypto", "CC Crypto"), ("eucc", "EUCC"), ("nist", "NIST")):
        obj = diff.get(domain, {})
        if obj.get("baseline_reset"):
            continue
        for key, group in obj.get("pages", {}).items():
            groups.append((label + " " + ("APL" if key == "apl" else key.replace("_", " ").title()), group))
        for key, rows in obj.get("feeds", {}).items():
            groups.append((f"{label} Feed · {key}", {"added": rows}))
    for key, rows in diff.get("cctl_labs", {}).items():
        groups.append((f"CCTL · {key}", {"added": rows}))
    for key, row in diff.get("csfc", {}).get("selection_links", {}).items():
        if row.get("changed"):
            kind = "updated" if row.get("old_href") else "new"
            yield "CSfC Documents", kind if row.get("new_href") else "removed", {
                **row, "title": key, "id": key, "href": row.get("new_href") or row.get("old_href")}
    for domain, source in (("nato", "NATO NIAPCL"), ("eucc", "EUCC Certificates")):
        obj = diff.get(domain, {})
        if obj.get("baseline_reset"):
            continue
        for pair in obj.get("cisco_renamed", []):
            yield source, "renamed", {**pair["new"], "old_values": {"name": pair["old"].get("name")}}
        if domain == "nato":
            for row in obj.get("cisco_updated", []):
                yield source, "updated", row
        if domain == "nato" or not obj.get("pages", {}).get("certificates"):
            groups.append((source, {"added": obj.get("cisco_added", []), "removed": obj.get("cisco_removed", [])}))
    for source, group in groups:
        if not isinstance(group, dict):
            continue
        for change, rows in group.items():
            if change in KIND and isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        yield source, KIND[change], row


def events(diff, day):
    # Legacy bootstrap files had no preceding observation. The complete
    # starting inventory must not be presented as newly detected changes.
    # Manual captures do not have a period_start field.
    if "period_start" in diff and not diff["period_start"]:
        return []
    unique, articles = {}, set()
    for src, kind, row in _records(diff):
        item = record(day, src, kind, row)
        if src in ("CC Portal News", "CC Crypto News"):
            article = item["url"] if item["url"] and item["url"] not in SOURCES.values() else item["title"].casefold()
            if article in articles:
                continue
            articles.add(article)
        old = unique.get(item["id"])
        if old and src == "CSfC APL" and item["version"] != old["version"]:
            item["id"] = identifier(item["id"], item["version"])
            old = unique.get(item["id"])
        if old:
            if {old["kind"], kind} == {"new", "removed"}:
                prior, current = (old, item) if kind == "new" else (item, old)
                item = dict(current, kind="updated", before=prior["title"], after=current["title"])
            else:
                if old["kind"] == "updated" and kind in ("archived", "evaluation", "left evaluation"):
                    old["kind"] = kind
                for field in ("detail", "before", "after"):
                    old[field] = " · ".join(dict.fromkeys(filter(None, (old[field], item[field]))))
                continue
        unique[item["id"]] = item
    # The Portal also drops NIAP records on their archive date. Require a
    # matching report VID and product name, and retain both registry links.
    archives = {e["product_id"]: e for e in unique.values()
                if e["source"] == "NIAP PCL" and e["kind"] == "archived"}
    for key, item in list(unique.items()):
        if item["source"] != "CC Portal Products" or item["kind"] != "removed":
            continue
        match = re.search(r"vid[-_ ]?(\d+)\b", item["url"], re.I)
        archive = archives.get(match[1]) if match else None
        if (archive and "related_url" not in archive
                and archive["title"].casefold() == item["title"].casefold()):
            archive["related_url"] = item["url"]
            archive["detail"] += " · Also left CC Portal (" + item["product_id"] + ")"
            if note := _portal_archive_note(item):
                archive["detail"] += " · " + note
                archive.update(archive_date=item["archive_date"], archive_timing=item["archive_timing"])
            archive["tags"].append("international")
            del unique[key]
    return sorted(unique.values(), key=lambda e: ("cisco" not in e["tags"], e["source"], e["title"], e["id"]))


def iso(value):
    try:
        return date.fromisoformat(clean(value)[:10]).isoformat()
    except ValueError:
        return ""


def inventory(snapshot, day):
    current, milestones = {}, {}
    niap, portal = snapshot.get("niap", {}), snapshot.get("cc_portal", {})
    pcl = {clean(row["product_id"]): row for row in niap.get("pcl", []) if row.get("product_id")}
    csfc = snapshot.get("csfc", {})
    components = component_rows(csfc.get("apl_structured") or csfc.get("pages", {}).get("apl", []))
    listed = {clean(row["product_id"]) for row in components if row.get("product_id")}
    nato = with_product_links(snapshot.get("nato", {}).get("cisco_products", []), config.SNAPSHOT_DIR)
    for source, rows, status in (
        ("NIAP PCL", niap.get("pcl", []), ""),
        ("CC Portal Products", portal.get("products", []), "Listed"),
        ("CSfC APL", components, "Listed"),
        ("EUCC Certificates", snapshot.get("eucc", {}).get("cisco_certs", []), "Certified"),
        ("NATO NIAPCL", nato, "Listed"),
        (NIAP["pps"], niap.get("pps", []), ""),
        ("CC Portal PPs", portal.get("pps", []), "Listed"),
    ):
        for row in rows:
            is_profile = source in (NIAP["pps"], "CC Portal PPs")
            if not is_profile and source not in ("EUCC Certificates", "NATO NIAPCL"):
                if not re.search(r"\bcisco\b", pick(row, "vendor_id_name", "vendor", "product_name", "name"), re.I):
                    continue
            item = record("", source, "listed", row)
            if not is_profile and "cisco" not in item["tags"]:
                item["tags"].append("cisco")
            version = pick(row, "version")
            if not version:
                match = re.search(r"\b(?:v(?:ersion)?\.?\s*|release\s+|IOS[- ]XE\s+)(\d+\.\d+[\w.()/-]*)", item["title"], re.I)
                version = match[1] if match else ""
            item.update(status=pick(row, "status_sort", "status") or status, version=version,
                        lab=pick(row, "assigned_lab_name", "lab"), deadline="", deadline_type="",
                        certified=iso(pick(row, "certification_date", "certified", "cert_date")))
            if source == "NIAP PCL":
                item.update(niap_status=item["status"], vid=pick(row, "v_id"))
                item.update(niap_sunset_context(row, day))
                if item["product_id"] in listed:
                    item.update(csfc_status="Listed", csfc_url=config.CSFC_PRODUCT_LIST_URL)
            if source == "CSfC APL":
                # The NIAP product URL identifies the record. Its ID may differ
                # from the VID. A component can remain listed after NIAP archival.
                linked = pcl.get(item["product_id"], {})
                item.update(status="Listed", niap_status=pick(linked, "status_sort", "status"),
                            vid=pick(linked, "v_id") or item["vid"],
                            certified=iso(pick(linked, "certification_date")),
                            profile=pick(linked, "protection_profiles") or item["profile"],
                            lab=item["lab"] or pick(linked, "assigned_lab_name"))
            for field, label in (("archive_date", "Archive"), ("sunset_date", "Sunset"),
                                 ("expiration_date", "Expiration"), ("expires", "Expiration")):
                due = iso(row.get(field))
                if not due or due < day or item["status"] == "Archived":
                    continue
                if not item["deadline"] or due < item["deadline"]:
                    item.update(deadline=due, deadline_type=label)
                days = (date.fromisoformat(due) - date.fromisoformat(day)).days
                mid = identifier(item["id"], due, label)
                milestones[mid] = dict(item, id=mid, deadline=due, deadline_type=label, days=days)
            if not is_profile:
                current[item["id"]] = item
    return (sorted(current.values(), key=lambda i: (i["source"], i["title"])),
            sorted(milestones.values(), key=lambda i: (i["days"], i["title"])))


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _git(store, *args):
    return subprocess.check_output(["git", "-C", str(store), *args])


BACKFILL_VERSION = 2


def _recover(store, daily, manual, as_of, persist, *, previous_backfill=None):
    """Read only dated JSON from the checked-out snapshot branch, never execute historical code."""
    if not (store / ".git").exists():
        return
    # Rotation can delete an old file and add an identical (often quiet)
    # comparison. A detected rename would disappear from the AM filter.
    log = _git(store, "log", "--format=%H", "--no-renames", "--diff-filter=AM", "--name-only", "--",
               "diffs/*_diff.json", "snapshots/diffs/*_diff.json").decode()
    for line in log.splitlines():
        if re.fullmatch(r"[0-9a-f]{40,64}", line):
            rev = line
        elif re.fullmatch(r"(snapshots/)?diffs/\d{4}-\d{2}-\d{2}_diff.json", line):
            day = Path(line).name[:10]
            if day <= as_of and day not in daily:
                data = json.loads(_git(store, "show", f"{rev}:{line}"))
                daily[day] = events(data, day)
                if persist:
                    save(store / "events" / f"{day}.json", daily[day])
    if previous_backfill is None:
        _recover_manual(store, manual, as_of, persist)
    # An older replay cannot certify recovery through a newer date.
    if persist and (not previous_backfill or as_of >= _listed_date(previous_backfill.get("through"))):
        save(store / "events" / "backfill.json", {"version": BACKFILL_VERSION, "through": as_of})


def _recover_manual(store, manual, as_of, persist):
    # Older manual intake commits changed a snapshot in place without writing a diff.
    log = _git(store, "log", "--format=%H %s", "--grep=NATO Cisco baseline update via issue",
               "--name-only", "--", "*.json").decode()
    for line in log.splitlines():
        if match := re.match(r"([a-f0-9]+) .*via issue #(\d+)", line):
            rev, issue = match.groups()
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", line) and line[:10] <= as_of:
            import differ
            now = json.loads(_git(store, "show", f"{rev}:{line}")).get("nato", {})
            old = json.loads(_git(store, "show", f"{rev}^:{line}")).get("nato", {})
            day = iso(now.get("captured_at")) or line[:10]
            if day > as_of or issue in manual:
                continue
            entries = events({"nato": differ.diff_nato(old, now)}, day)
            manual[issue] = entries
            if persist:
                save(store / "manual" / f"{day}-{issue}.json", {"issue": issue, "events": entries})


def _enrich_recent(diff, old, new):
    """Recover previously unreported fields only for an exact, saved baseline pair.

    No new messages are planned here. Keep older records intact if the source
    was unavailable or the source schema was too old for a reliable comparison.
    """
    import differ
    if not old or old.get("collected_at") != diff.get("period_start"):
        return
    if all(s.get("source_health", {}).get("eucc", {}).get("status") == "healthy"
           and s.get("eucc", {}).get("pages", {}).get("certificates") for s in (old, new)):
        diff["eucc"] = differ.diff_eucc(old["eucc"], new["eucc"])
    for domain, key, output, compare in (
        ("niap", "tds", "tds", differ.diff_niap_tds),
        ("niap", "pcl", "pcl_all", differ.diff_niap_pcl_all),
        ("cc_portal", "products", "products", differ.diff_cc_products),
        ("cc_portal", "pps", "pps", differ.diff_cc_pps),
    ):
        if any(s.get("source_health", {}).get(domain, {}).get("status") != "healthy"
               for s in (old, new)):
            continue
        before, after = old.get(domain, {}).get(key), new.get(domain, {}).get(key)
        if before and after and output in diff.get(domain, {}):
            diff[domain][output] = compare(before, after)


def history(as_of, persist=False):
    store = Path(config.SNAPSHOT_DIR)
    marker = store / "events" / "backfill.json"
    backfill = None
    if marker.is_file():
        # The marker is a cache, never the source of truth. An interrupted or
        # malformed legacy marker can be repaired without rewriting saved days.
        try:
            cached = read(marker)
        except ValueError:
            cached = {}
        backfill = cached if isinstance(cached, dict) else {}
    daily, manual = {}, {}
    for p in sorted((store / "events").glob("????-??-??.json")):
        if p.stem <= as_of:
            daily[p.stem] = read(p)
    for p in sorted((store / "manual").glob("*.json")):
        if p.name[:10] <= as_of:
            data = read(p)
            manual[str(data["issue"])] = data["events"]
    previous = None
    for p in sorted(Path(config.DIFF_DIR).glob("????-??-??_diff.json")):
        day = p.name[:10]
        if day <= as_of and day not in daily:
            saved = read(p)
            snapshot_path = store / f"{day}.json"
            if backfill is None and snapshot_path.is_file():
                current = read(snapshot_path)
                _enrich_recent(saved, previous, current)
                previous = current
            daily[day] = events(saved, day)
            if persist:
                save(store / "events" / f"{day}.json", daily[day])
    # Unversioned markers completed the original import. Repair only missing
    # comparison dates, keeping enriched events and manual captures intact.
    version = (backfill or {}).get("version")
    if not isinstance(version, int) or version < BACKFILL_VERSION:
        _recover(store, daily, manual, as_of, persist, previous_backfill=backfill)
    return daily, [e for rows in manual.values() for e in rows]


def nato_capture(snapshot, as_of):
    """Return a confirmed manual capture day, never a future or malformed timestamp."""
    try:
        stamp = datetime.fromisoformat(snapshot.get("nato", {}).get("captured_at")).date().isoformat()
    except (TypeError, ValueError):
        return ""
    return stamp if stamp <= as_of else ""


def view(snapshot, as_of, diff=None, persist=False, archive=None, *, include_catalog=False):
    daily, manual = archive if archive is not None else history(as_of, persist)
    daily = {day: items for day, items in daily.items() if day <= as_of}
    if diff is not None:
        daily[as_of] = events(diff, as_of)
        if persist:
            save(Path(config.SNAPSHOT_DIR) / "events" / f"{as_of}.json", daily[as_of])
    entries = {e["id"]: e for rows in daily.values() for e in rows}
    entries.update({e["id"]: e for e in manual if e["date"] <= as_of})
    rows = sorted((_public_source(e) for e in entries.values()), key=lambda e: e["date"], reverse=True)
    start = min(daily, default=as_of)
    date0 = date.fromisoformat(start)
    dates = (str(date0 + timedelta(days=n)) for n in range((date.fromisoformat(as_of) - date0).days + 1))
    watch, deadlines = inventory(snapshot, as_of)
    # Manual history may have been saved before the product URL was restored.
    # Reuse a link only when the current listing has exactly the same name.
    links = {item["title"].casefold(): item["url"] for item in watch
             if item["source"] == "NATO NIAPCL" and not item["catalogue_search"]}
    for index, item in enumerate(rows):
        if item["source"] == "NATO NIAPCL" and item.get("url") in ("", config.NATO_NIAPCL_URL):
            direct = links.get(item["title"].casefold())
            rows[index] = dict(item, url=direct or config.NATO_NIAPCL_URL, catalogue_search=not direct)
    nato_date = nato_capture(snapshot, as_of)
    fresh = {}
    for key, health in snapshot.get("source_health", {}).items():
        value = health.get("last_success_at") or (health.get("checked_at") if health.get("status") == "healthy" else "")
        if key == "nato":
            value = nato_date
        elif not value and not health.get("last_success_at"):
            for path in sorted(Path(config.DIFF_DIR).glob("????-??-??_diff.json"), reverse=True):
                if path.name[:10] >= as_of:
                    continue
                earlier = read(path).get("source_health", {}).get(key, {})
                if earlier.get("status") == "healthy":
                    value = earlier.get("checked_at") or path.name[:10]
                    break
        fresh[health.get("label", key)] = iso(value)
    result = dict(events=rows, today=[e for e in rows if e["date"] == as_of], inventory=watch,
                  milestones=deadlines, freshness=fresh, gaps=[d for d in dates if d not in daily],
                  nato_date=nato_date, as_of=as_of, history_start=start)
    if include_catalog:
        try:
            from competitor_data import build_catalog
            catalog = build_catalog(snapshot, as_of=as_of)
            if not catalog["products"]:
                raise ValueError("No usable competitor listings")
            result["catalog"] = catalog
        except Exception:
            # No raw exception messages or source data in the public job log.
            import logging
            logging.getLogger(__name__).warning("Unable to build the vendor comparison catalog")
            result["catalog"] = {"products": [], "pp": {}}
            result["catalog_unavailable"] = True
    return result


def permalink(item):
    return f"{DASHBOARD}?tab=history#event-{item['id']}"


def change_label(item):
    """Explain observed removals without inferring a reason or changing filter keys."""
    kind = item.get("kind") or "change"
    if kind == "evaluation":
        return "In evaluation"
    if kind == "removed" and item.get("source") == "CC Portal Products":
        if item.get("archive_timing") == "before":
            return "Removed before listed archive date"
        if item.get("archive_timing") == "on_or_after":
            return "Removed on or after listed archive date"
    return kind.replace("_", " ").capitalize()


def describe(item):
    change = " → ".join(filter(None, (item["before"], item["after"])))
    profile = "Profile · " + item["profile"] if item["profile"] else ""
    return " · ".join(dict.fromkeys(filter(None, (item["detail"], change, profile))))


def write_feeds(data, output_dir):
    start = str(date.fromisoformat(data["as_of"]) - timedelta(days=29))
    for tag in ("", "cisco", "standards", "international", "industry"):
        root = ET.Element("rss", version="2.0")
        channel = ET.SubElement(root, "channel")
        ET.SubElement(channel, "title").text = "CC Pulse" + (" — " + tag.title() if tag else "")
        ET.SubElement(channel, "link").text = DASHBOARD
        ET.SubElement(channel, "description").text = "Common Criteria changes over the last 30 calendar days"
        for e in data["events"]:
            if e["date"] < start or tag and tag not in e["tags"]:
                continue
            entry = ET.SubElement(channel, "item")
            ET.SubElement(entry, "guid", isPermaLink="false").text = "cc-pulse:" + e["id"]
            ET.SubElement(entry, "title").text = f'{change_label(e)} · {e["source"]} · {e["title"]}'
            ET.SubElement(entry, "link").text = permalink(e)
            ET.SubElement(entry, "description").text = " ".join(filter(None, (describe(e), e["url"])))
            stamp = datetime.fromisoformat(e["date"]).replace(tzinfo=timezone.utc)
            ET.SubElement(entry, "pubDate").text = format_datetime(stamp, usegmt=True)
            for category in e["tags"]:
                ET.SubElement(entry, "category").text = category
        suffix = "_" + tag if tag else ""
        ET.ElementTree(root).write(Path(output_dir) / f"cc_pulse{suffix}.rss", encoding="utf-8", xml_declaration=True)
