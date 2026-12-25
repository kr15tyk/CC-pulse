"""Daily and weekly communication. All formatting is independent of delivery."""
from __future__ import annotations

import html
import os
import re
from datetime import date, timedelta
from pathlib import Path

import config
import pulse_events as pe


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


def health_lines(health):
    lines, degraded = [], 0
    for domain, h in sorted(health.items()):
        name = h.get("label", domain)
        if h.get("capture_overdue") and h.get("status") == "healthy":
            lines.append(f'{name} · Weekly check overdue. Last manual capture {h["captured_at"]}. '
                         'Submit the NATO Cisco Baseline Update form even if the list is unchanged.')
        # Current feeds carry the agency's own label. Older receipts may
        # have only the collector and the feed key.
        feeds = [(v.get("label") or f"{name} feed: {k}", v) for k, v in h.get("feeds", {}).items()]
        for label, obj in [(name, h)] + feeds:
            if obj.get("status") in ("stale", "failed", "pending"):
                degraded += 1
                status = "partial coverage" if obj.get("partial") else obj["status"]
                lines.append(f'{label} — {status} · {obj.get("detail", "")}')
                if obj.get("last_success_at"):
                    lines.append(f'Last successful check for {label} was {obj["last_success_at"][:10]}.')
        for r in h.get("recovered", []):
            lines.append(f"{name} recovered · {r}")
        for r in h.get("released", []):
            lines.append(f"{name} review approved · {r}")
        for r in h.get("retries", []):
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
    return "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in lines) + "</ul>" if lines else ""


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
    if run:
        links += " · " + link(f"https://github.com/kr15tyk/CC-pulse/actions/runs/{run}", "View run")
    body = f"<p>{links}</p>"
    if catalog_unavailable:
        body += ("<p><strong>Competitor catalog unavailable.</strong> Recorded changes remain available. "
                 "Current products, Protection Profiles and upcoming dates are unavailable in Competitors. "
                 "Check the dashboard render in Actions and rebuild the page after resolving the issue.</p>")
    if data.get("gaps") and (day_before := str(date.fromisoformat(day) - timedelta(days=1))) in data["gaps"]:
        body += f"<p>There was no saved comparison on {day_before}. Check History for coverage gaps.</p>"
    if notes:
        body += "<h2>Collection and recovery</h2>" + _lines(notes)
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
            body += f'<p>{link(a.get("url") or pe.DASHBOARD, a["title"])} · {esc(a.get("reason") or ", ".join(a.get("matched_keywords", [])))}</p>'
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


def prioritize(diff, entries):
    """Connect alerts to matching records without merging unrelated items on a shared landing page."""
    unique = {}
    by_title, by_url = {}, {}
    by_id = {e["id"]: e for e in entries}
    apl = diff.get("csfc", {}).get("pages", {}).get("apl", {})
    for e in entries:
        by_title.setdefault(e["title"].casefold(), []).append(e)
        if e["url"]:
            by_url.setdefault(e["url"], []).append(e)
    for raw in diff.get("alerts", []):
        a = dict(raw)
        ref = a.pop("component_ref", None)
        if ref and entries:
            # Use exactly the same projection as History, before truncating a
            # title or substituting a link shared by several roles.
            bucket, index = ref
            row = apl[bucket][index]
            event_id = pe.record(entries[0]["date"], "CSfC APL", pe.KIND[bucket], row)["id"]
            matches = [by_id[event_id]] if event_id in by_id else []
        else:
            matches = by_title.get(pe.clean(a.get("title")).casefold(), []) or by_url.get(a.get("url"), [])
        if len(matches) > 1:
            matches = [e for e in matches if e["source"] == a.get("source")]
        if len(matches) == 1:
            e = matches[0]
            # A scheme name embedded in a certificate number is not by itself a priority signal.
            if (e["source"] == "CC Portal Products" and "cisco" not in e["tags"]
                    and set(a.get("matched_keywords", [])) <= {"EUCC", "ENISA"}):
                continue
            a.update(event_id=e["id"], url=e["url"] or a.get("url"), kind=e["kind"], date=e["date"])
            if e["source"] == "CSfC APL":
                a.update(vendor=e["vendor"], role=e.get("role", ""))
                a["title"] = " · ".join(filter(None, (e["vendor"], e["title"], e.get("role"))))
            if e["before"] or e["after"] or e["source"] == "CSfC APL" or e.get("archive_timing"):
                a["detail"] = pe.describe(e)
            a["reason"] = "Cisco activity" if "cisco" in e["tags"] else (
                "Standards update" if "standards" in e["tags"] else "Matched watch terms")
        key = a.get("event_id") or (a["source"], a["title"], a.get("url"))
        if key in unique:
            a["matched_keywords"] = sorted(set(a.get("matched_keywords", [])) | set(unique[key].get("matched_keywords", [])))
        unique[key] = a
    for e in entries:
        if "cisco" in e["tags"] and e["kind"] in ("archived", "removed", "left evaluation", "updated",
                                                         "evaluation", "new", "certified"):
            if e["source"] == "NATO NIAPCL" and diff.get("nato", {}).get("baseline_reset"):
                continue
            unique.setdefault(e["id"], dict(source=e["source"], kind=e["kind"], title=e["title"],
                vendor=e["vendor"], role=e.get("role", ""),
                detail=pe.describe(e), url=e["url"], date=e["date"], event_id=e["id"], matched_keywords=["Cisco"],
                tab="history", reason="Cisco listing changed"))
    diff["alerts"] = sorted(unique.values(), key=lambda a: (
        0 if a.get("reason", "").startswith("Cisco") else 1 if a.get("reason") == "Standards update" else 2,
        a["source"], a.get("kind", ""), a["title"]))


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
