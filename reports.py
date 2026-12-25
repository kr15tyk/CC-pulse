"""Daily and weekly communication. All formatting is independent of delivery."""
from __future__ import annotations

import html
import os
import re
from datetime import date, timedelta
from pathlib import Path

import config
import pulse_events as pe
from alert_rules import CATEGORIES, CISCO_KINDS, alert_title, classification, group_csfc_revisions


def esc(value):
    return html.escape(str(value), quote=True)


def link(url, label):
    return f'<a style="color:#22D3EE" href="{esc(url)}">{esc(label)}</a>' if pe.safe_link(url) else esc(label)


def page(title, body):
    return ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(title)}</title><body style="margin:0;background:#12102E;color:#E0E7FF">'
            '<main style="margin:auto;padding:20px;max-width:760px;font:16px/1.55 Arial,sans-serif;overflow-wrap:anywhere">'
            f'<h1 style="font-size:23px">{esc(title)}</h1>{body}</main></body></html>')


def _event_list(items, dates=False):
    out = []
    for e in items:
        label = ((e["date"] + " · ") if dates else "") + pe.change_label(e) + " · " + e["source"]
        title = link(e["url"] or pe.permalink(e), e["title"])
        more = esc(pe.describe(e))
        if e.get("related_url"):
            more += " · " + link(e["related_url"], "CC Portal report")
        if e["vendor"] and e["vendor"].lower() not in e["title"].lower():
            more = esc(e["vendor"]) + (" · " + more if more else "")
        out.append(f'<p><strong>{esc(label)}</strong><br>{title}<br>{more} '
                   f'{link(pe.permalink(e), "History")}</p>')
    return "".join(out) or "<p>No recorded changes in this group.</p>"


_DEGRADED = {"stale", "failed", "pending"}
_NSA_FEEDS = {"NSA News", "NSA Press Releases"}
_NSA_HOSTS = {"www.nsa.gov", "media.defense.gov"}
_CSFC_UPDATES = "https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Overview/"


def _nsa_resource(source):
    # Network retries name a host. Parse retries name the page or feed.
    return source in _NSA_HOSTS or source in _NSA_FEEDS or source.startswith("CSfC ")


def _nsa_coverage(h):
    """One coverage note for the program and its NSA feeds. CISA is independent."""
    feeds = {key: feed for key, feed in h.get("feeds", {}).items()
             if key in _NSA_FEEDS and feed.get("status") in _DEGRADED}
    program_gap = h.get("status") in _DEGRADED
    if not program_gap and not feeds:
        return ""
    status = h["status"] if program_gap and not h.get("partial") else "partial coverage"
    title = f"CSfC — {status}"
    codes = sorted({str(r["http_status"]) for r in h.get("retries", [])
                    if not r.get("recovered") and _nsa_resource(r["source"]) and r.get("http_status")})
    if codes:
        labels = {"403": "Access denied (HTTP 403)", "429": "Too many requests (HTTP 429)"}
        title += " · " + ", ".join(labels.get(code, "HTTP " + code) for code in codes)
    lines = [title]
    pages = h.get("pages", {})
    gaps = {key for key, obj in pages.items() if obj.get("status") in _DEGRADED}
    apl = pages.get("pages.apl", {})
    if (status == "partial coverage" and apl.get("status") == "healthy" and apl.get("observed")
            and not any(key.startswith("component_role.") for key in gaps)):
        lines.append(f'{apl["observed"]} current product listings.')

    # Old snapshots can lack per-page results. Preserve their original explanation.
    if program_gap and not gaps:
        if h.get("detail"):
            lines.append(h["detail"])
    elif program_gap:
        labels = {"pages.apl": "Components List", "pages.cap_packages": "Capability Packages index",
                  "pages.kmr": "Customer Handbook", "pages.faq": "FAQ"}
        for key in sorted(gaps):
            if key.startswith(("documents.", "selection_documents.")):
                continue
            item = pages[key]
            label = labels.get(key, key.removeprefix("pages.").replace("_", " ").replace(".", " · "))
            state = "previous data retained" if item.get("previous") else "unavailable"
            lines.append(f"{label[:1].upper() + label[1:]} — {state}.")
        for prefix, name in (("documents.", "Capability documents"), ("selection_documents.", "Selection PDFs")):
            docs = [v for k, v in pages.items() if k.startswith(prefix)]
            retained = sum(v.get("status") == "stale" for v in docs)
            first = sum(v.get("status") == "failed" for v in docs)
            if retained or first:
                current = sum(v.get("status") == "healthy" for v in docs)
                counts = [f"{current}/{len(docs)} verified"]
                if retained:
                    counts.append(f"{retained} prior result{'s' if retained != 1 else ''} retained")
                if first:
                    counts.append(f"{first} awaiting first verification")
                lines.append(f"{name} · " + ", ".join(counts) + ".")
    if feeds:
        lines.append(" · ".join(f'{name} — {obj["status"]}' for name, obj in feeds.items()))
    if program_gap and h.get("last_success_at"):
        lines.append(f'Last successful CSfC program check · {h["last_success_at"][:10]}.')
    return "\n".join(lines)


def health_lines(health):
    lines, degraded = [], 0
    for domain, h in sorted(health.items()):
        name = h.get("label", domain)
        if h.get("capture_overdue") and h.get("status") == "healthy":
            lines.append(f'{name} · Weekly check overdue. Last manual capture {h["captured_at"]}. '
                         'Submit the NATO Cisco Baseline Update form even if the list is unchanged.')
        # Current feeds carry the agency's own label. Older receipts may
        # have only the collector and the feed key.
        nsa = _nsa_coverage(h) if domain == "csfc" else ""
        if nsa:
            degraded += 1
            lines.append(nsa)
        checks = [] if nsa else [(name, h)]
        checks.extend((v.get("label") or f"{name} feed: {k}", v)
                      for k, v in h.get("feeds", {}).items() if not nsa or k not in _NSA_FEEDS)
        for label, obj in checks:
            if obj.get("status") in _DEGRADED:
                degraded += 1
                status = "partial coverage" if obj.get("partial") else obj["status"]
                lines.append(f'{label} — {status} · {obj.get("detail", "")}')
                if obj.get("last_success_at"):
                    lines.append(f'Last successful check for {label} was {obj["last_success_at"][:10]}.')
        recovered = h.get("recovered", [])
        if domain == "csfc":
            # Document checks can recover together after one index page is restored.
            docs = [r for r in recovered if r.startswith(("documents.", "selection_documents."))]
            recovered = [r for r in recovered if r not in docs
                         and not (nsa and " on attempt " in r and _nsa_resource(r.partition(" on attempt ")[0]))]
            if docs:
                recovered.append(f"{len(docs)} document check{'s' if len(docs) != 1 else ''}")
        for r in recovered:
            lines.append(f"{name} recovered · {r}")
        for r in h.get("released", []):
            lines.append(f"{name} review approved · {r}")
        for r in h.get("retries", []):
            if nsa and _nsa_resource(r["source"]):
                continue
            if not r.get("recovered"):
                lines.append(f'{name} · {r["source"]} still unavailable after {r["attempts"]} attempts')
        for r in h.get("pending", []):
            lines.append(f'{name} · {r["key"]} held for review since {r["first_seen"][:10]} '
                         f'({r["previous"]} → {r["observed"]}, {r["reason"]}). '
                         f'After checking the source, use token {r["token"]} in a manual daily run '
                         'before the next UTC day’s scheduled collection.')
            for key, label in (("samples_before", "Previous"), ("samples_after", "Observed")):
                if r.get(key):
                    lines.append(label + " sample · " + pe.clean(r[key]))
    return degraded, lines


def _lines(lines):
    items = ("<li>" + esc(x).replace("\n", "<br>") + "</li>" for x in lines)
    return "<ul>" + "".join(items) + "</ul>" if lines else ""


def _deadlines(items):
    return "".join(f'<p>{esc(i["deadline"])} · {esc(i["deadline_type"])} · {i["days"]} days left<br>'
                   f'{link(i["url"], i["title"])} · {esc(i["source"])}</p>' for i in items)


def daily(diff, day, stages=None, warnings=()):
    data = diff.get("_view", {})
    changes = data["today"] if "today" in data else pe.events(diff, day)
    alerts = diff.get("alerts", [])
    health = diff.get("source_health", {})
    count, notes = health_lines(health)
    summary = f"{len(changes)} recorded change{'s' if len(changes) != 1 else ''} · {len(alerts)} priority alert{'s' if len(alerts) != 1 else ''}"
    if count:
        summary += f" · {count} source(s) degraded"
    catalog_unavailable = data.get("catalog_unavailable") or "competitor_catalog_unavailable" in warnings
    if catalog_unavailable:
        summary += " · Competitor catalog unavailable"
    title = f"CC Pulse · {day} · {summary}"
    links = link(pe.DASHBOARD, "View dashboard")
    run = os.getenv("GITHUB_RUN_ID")
    csfc_gap = health.get("csfc", {}).get("status") in _DEGRADED
    if run:
        links += " · " + link(f"https://github.com/kr15tyk/CC-pulse/actions/runs/{run}",
                              "View run diagnostics" if csfc_gap else "View run")
    body = f"<p>{links}</p>"
    if catalog_unavailable:
        body += ("<p><strong>Competitor catalog unavailable.</strong> Recorded changes remain available. "
                 "Current products, Protection Profiles and upcoming dates are unavailable in Competitors. "
                 "Check the dashboard render in Actions and rebuild the page after resolving the issue.</p>")
    if data.get("gaps") and (day_before := str(date.fromisoformat(day) - timedelta(days=1))) in data["gaps"]:
        body += f"<p>There was no saved comparison on {day_before}. Check History for coverage gaps.</p>"
    if notes:
        body += "<h2>Collection and recovery</h2>" + _lines(notes)
        if csfc_gap:
            body += "<p>" + link(_CSFC_UPDATES, "How to receive CSfC updates directly from NSA") + "</p>"
    elif health:
        body += f"<p>All {len(health)} monitored sources passed their checks.</p>"
    body += "<h2>Recorded changes</h2>"
    if changes:
        body += _event_list(changes)
    else:
        body += "<p>No changes were recorded" + (" in the available data." if count else ".") + "</p>"
    body += "<h2>Priority alerts</h2>"
    if alerts:
        for a in alerts:
            detail = ", ".join(a.get("matched_keywords", []))
            if a.get("competitor"):
                detail = a["reason"]
            elif a.get("related_event_ids"):
                detail = a["detail"]
            context = " · ".join(filter(None, (classification(a), detail)))
            body += f'<p>{link(a.get("url") or pe.DASHBOARD, alert_title(a))} · {esc(context)}</p>'
    else:
        body += "<p>No priority matches. Dedicated announcements are listed separately below.</p>"
    body += "<h2>Notifications and processing</h2>"
    body += _lines([f'{key.replace("_", " ")} — {status}' for key, status in (stages or {}).items()])
    if not any("webex" in key for key in stages or {}):
        body += "<p>No team Webex announcement was needed.</p>"
    reminders = [r for r in data.get("milestones", []) if r["days"] in pe.REMINDERS]
    if reminders:
        body += "<h2>Milestone reminders</h2>" + _deadlines(reminders)
    if health:
        body += "<h2>Source checks</h2>" + _lines([
            f'{h.get("label", key)} · {"partial coverage" if h.get("partial") else h.get("status", "unknown")} · last confirmed '
            f'{(data.get("freshness", {}).get(h.get("label", key)) or "unknown")}'
            for key, h in health.items()])
    return title, page(title, body)


def _alert_sources(source):
    """Map the scanner's display names to Activity sources before comparing identities."""
    aliases = {
        "NIAP PP": ("NIAP Protection Profiles",), "NIAP PP Document": ("NIAP Protection Profiles",),
        "CSfC Capability Package": ("CSfC Documents",), "CSfC Component Selections": ("CSfC Documents",),
        "CC Portal": ("CC Portal Products", "CC Portal PPs", "CC Portal News"),
        "ND-iTC NIT RFI": ("ND iTC RFIs",), "ND-iTC Allowed-With": ("ND iTC AWL",),
        "IEEE 802.11bt": ("IEEE PQC",), "IETF CNSA TLS": ("IETF CNSA",),
    }
    if source.startswith("CC Crypto: "):
        return ("CC Crypto " + source.split(": ", 1)[1].title(),)
    return aliases.get(source, (source,))


def _match_alert(alert, by_id, by_title, by_url, by_record):
    """Prefer a source-specific ID. Ambiguous titles must never choose a different record."""
    if aid := alert.get("event_id"):
        return by_id.get(aid)
    source = alert["source"]
    sources = _alert_sources(source)
    if rid := alert.get("record_id"):
        records = [e for s in sources for e in by_record.get((s, str(rid)), ())]
        return records[0] if len(records) == 1 else None

    def scoped(rows):
        return [e for e in rows if e["source"] in sources
                or (source == "CCTL Labs" and e["source"].startswith("CCTL · "))]

    titles = scoped(by_title.get(pe.clean(alert.get("title")).casefold(), ()))
    urls = scoped(by_url.get(alert.get("url"), ()))
    if len(urls) == 1 and (not titles or urls[0] in titles):
        return urls[0]
    if len(titles) == 1:
        return titles[0]
    return None


def prioritize(diff, entries):
    """Connect alerts to matching records without merging unrelated items on a shared landing page."""
    unique = {}
    by_title, by_url, by_record = {}, {}, {}
    by_id = {e["id"]: e for e in entries}
    pages = diff.get("csfc", {}).get("pages", {})
    for e in entries:
        if e.get("product_id"):
            by_record.setdefault((e["source"], str(e["product_id"])), []).append(e)
        by_title.setdefault(e["title"].casefold(), []).append(e)
        if e["url"]:
            by_url.setdefault(e["url"], []).append(e)
    for raw in diff.get("alerts", []):
        a = dict(raw)
        component = a.pop("component_ref", None)
        ref = ["apl", *component] if component else a.pop("page_ref", None)
        if ref and entries:
            # Use exactly the same projection as History, before truncating a
            # title or substituting a link shared by several roles.
            page_key, bucket, index = ref
            row = pages[page_key][bucket][index]
            source = "CSfC APL" if page_key == "apl" else "CSfC " + page_key.replace("_", " ").title()
            event_id = pe.record(entries[0]["date"], source, pe.KIND[bucket], row)["id"]
            e = by_id.get(event_id)
        else:
            e = _match_alert(a, by_id, by_title, by_url, by_record)
        if e:
            # A scheme name embedded in a certificate number is not by itself a priority signal.
            if (e["source"] == "CC Portal Products" and "cisco" not in e["tags"]
                    and set(a.get("matched_keywords", [])) <= {"EUCC", "ENISA"}):
                continue
            a.update(event_id=e["id"], url=e["url"] or a.get("url"), kind=e["kind"], date=e["date"])
            if e.get("product_id"):
                a["record_id"] = e["product_id"]
            if e["source"] == "CSfC APL":
                a.update(vendor=e["vendor"], role=e.get("role", ""))
                a["title"] = " · ".join(filter(None, (e["vendor"], e["title"], e.get("role"))))
            if e["before"] or e["after"] or e["source"] == "CSfC APL" or e.get("archive_timing"):
                a["detail"] = pe.describe(e)
            a["reason"] = "Cisco activity" if "cisco" in e["tags"] else (
                "Standards update" if "standards" in e["tags"] else "Matched watch terms")
        key = a.get("event_id") or (a["source"], a.get("record_id"), a["title"], a.get("url"))
        if key in unique:
            a["matched_keywords"] = sorted(set(a.get("matched_keywords", [])) | set(unique[key].get("matched_keywords", [])))
        unique[key] = a
    for e in entries:
        if "cisco" in e["tags"] and e["kind"] in CISCO_KINDS:
            if e["source"] == "NATO NIAPCL" and diff.get("nato", {}).get("baseline_reset"):
                continue
            unique.setdefault(e["id"], dict(source=e["source"], kind=e["kind"], title=e["title"],
                vendor=e["vendor"], role=e.get("role", ""),
                detail=pe.describe(e), url=e["url"], date=e["date"], event_id=e["id"], matched_keywords=["Cisco"],
                record_id=e.get("product_id", ""), tab="history", reason="Cisco listing changed"))
    labels = [*getattr(config, "CSFC_PQC_DOCUMENT_LABELS", {}).values(),
              *getattr(config, "CSFC_EXTRA_DOCUMENT_LABELS", {}).values()]
    alerts = group_csfc_revisions(list(unique.values()), labels)
    if vendors := getattr(config, "COMPETITOR_ALERT_VENDORS", ()):
        from competitor_alerts import candidates
        alerts.extend(candidates(entries, alerts, vendors))
    for alert in alerts:
        alert["category"] = classification(alert)
    diff["alerts"] = sorted(alerts, key=lambda a: (
        CATEGORIES.index(a["category"]), a["source"], a.get("kind", ""), a["title"]))


def weekly(as_of, snapshot, archive=None):
    monday = as_of - timedelta(days=as_of.weekday())
    start, end = str(monday - timedelta(days=7)), str(monday - timedelta(days=1))
    data = pe.view(snapshot, str(as_of), archive=archive)
    rows = [e for e in data["events"] if start <= e["date"] <= end]
    gaps, notes = [], []
    for n in range(7):
        day = str(date.fromisoformat(start) + timedelta(days=n))
        file = Path(config.DIFF_DIR) / f"{day}_diff.json"
        if day in data["gaps"] or day < data["history_start"]:
            gaps.append(day)
        elif file.exists():
            _, lines = health_lines(pe.read(file).get("source_health", {}))
            notes.extend(f"{day} · {line}" for line in lines)
    upcoming = [m for m in data["milestones"] if m["days"] <= 90]
    groups = {"Cisco activity": [], "Standards and policy": [], "Industry and other changes": []}
    for e in rows:
        group = "Cisco activity" if "cisco" in e["tags"] else (
            "Standards and policy" if "standards" in e["tags"] else "Industry and other changes")
        groups[group].append(e)
    history_url = f"{pe.DASHBOARD}?tab=history&period=custom&from={start}&to={end}"
    title = f"CC Pulse weekly · {start} to {end}"
    summary = (f'{len(rows)} recorded changes · {len(groups["Cisco activity"])} Cisco · '
               f'{len(groups["Standards and policy"])} standards and policy · '
               f'{len(groups["Industry and other changes"])} industry and other')
    body = f'<p>{esc(summary)}</p><p>{link(history_url, "Explore history")}</p>'
    body += "<h2>Coverage and source health</h2>"
    body += f"<p>{7 - len(gaps)} of 7 daily comparisons available.</p>"
    if gaps:
        body += "<p>Missing comparisons for " + esc(", ".join(gaps)) + ".</p>"
    body += _lines(notes)
    body += "<h2>Upcoming milestones</h2>" + (_deadlines(upcoming) or "<p>None within 90 days.</p>")
    body += "".join(f"<h2>{name}</h2>" + _event_list(items, True) for name, items in groups.items())
    message = [f"## {title}", summary]
    archived = [i for i in groups["Cisco activity"] if i["kind"] == "archived"]
    if archived:
        message.append(f"**Cisco archives** · [{len(archived)} listing(s)]({history_url}&tag=cisco&kind=archived)")
    for name, items in groups.items():
        if items:
            first = items[0]
            message.append(f'**{name}** · {pe.change_label(first)} · [{markdown(first["title"])[:220]}]({pe.permalink(first)})')
    for r in upcoming[:3]:
        message.append(f'{r["deadline"]} · {r["deadline_type"]} · {markdown(r["title"])[:175]}')
    message.append(f"[All changes]({history_url}) · [Upcoming dates]({pe.DASHBOARD}?tab=milestones)")
    return title, page(title, body), "\n\n".join(message)


def markdown(value):
    return re.sub(r"([\\\[\]*_<>])", r"\\\1", pe.clean(value))


def webex_preview(markdown_text):
    """Show the message as a readable card, with its exact Markdown available below."""
    def inline(text):
        text = re.sub(r"\\([\[\]*_<>])", r"\1", text)
        fragments, at = [], 0
        for match in re.finditer(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", text):
            fragments.append(esc(text[at:match.start()]))
            fragments.append(link(match[2], match[1]))
            at = match.end()
        fragments.append(esc(text[at:]))
        return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", "".join(fragments))
    result = []
    for line in markdown_text.splitlines():
        if line.startswith("![]("):
            continue
        if line.startswith("##"):
            result.append("<h3>" + inline(line.lstrip("# ")) + "</h3>")
        elif line == "---":
            result.append("<hr>")
        elif line.strip():
            result.append("<div>" + inline(line.strip("_")) + "</div>")
        else:
            result.append("<br>")
    return ('<article style="border:1px solid #312E81;border-radius:8px;padding:16px">'
            + "".join(result) + '<details><summary>Original message text</summary>'
            + f'<pre style="white-space:pre-wrap">{esc(markdown_text)}</pre></details></article>')
