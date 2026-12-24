"""Validate a manually copied NATO NIAPCL capture and prepare its delivery record.

No network calls are made here. The workflow publishes the snapshot and
the delivery record together before running scripts.nato_delivery.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# Running as `python scripts/nato_issue_intake.py` only puts this file's own
# directory (scripts/) on sys.path, not the repo root -- add the root
# explicitly so `import config`/`differ`/`emailer` (which live at the repo
# root) work.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import differ
import emailer  # Retained for callers that replace the original intake senders.
import pulse_events as pe
from scripts import nato_links

DOMAIN_KEY = "nato"

def _parse_issue_body(body: str) -> dict:
    """Split a GitHub Issue Form body into {field_label: value} pairs."""
    fields = {}
    current = None
    buf = []
    for line in body.splitlines():
        if line.startswith("### "):
            if current is not None:
                fields[current] = "\n".join(buf).strip()
            current = line[4:].strip()
            buf = []
        else:
            buf.append(line)
    if current is not None:
        fields[current] = "\n".join(buf).strip()
    return fields

def _clean(value: str) -> str:
    value = value.strip()
    if value in ("", "_No response_"):
        return ""
    if value.startswith("```"):
        # GitHub Issue Forms wraps "render"-style textarea fields in a
        # fenced code block (e.g. ```text ... ```). Strip that wrapper
        # so it doesn't get parsed as if it were pasted product text.
        lines = value.split("\n")
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    return value

_FIELD_LABELS = (
    "Manufacturer",
    "Categories",
    "Security Mechanism Groups",
    "Classification",
    "Country",
)


def _field(line: str):
    """Return (label, value) if line is a NIAPCL field line, else None."""
    for label in _FIELD_LABELS:
        if line.startswith(label):
            rest = line[len(label):].lstrip()
            if rest.startswith(":"):
                return label, rest[1:].strip()
    return None


# Only NIAPCL product pages are accepted: the pasted text ends up as links in
# Webex and email.
_PRODUCT_URL = nato_links.PRODUCT_URL
_MARKDOWN_LINK_RE = re.compile(rf"^\[(.+)\]\(({_PRODUCT_URL})\)$", re.IGNORECASE)
_URL_LINE_RE = re.compile(rf"^<?({_PRODUCT_URL})>?$", re.IGNORECASE)


def _extract_links(lines: list) -> tuple[list, dict]:
    """Strip product URLs from lines; return (lines, {line index: url}).

    Accepts "[name](url)" or a product URL on the line after the name.
    """
    kept, links = [], {}
    for line in lines:
        markdown = _MARKDOWN_LINK_RE.match(line)
        bare = _URL_LINE_RE.match(line)
        if markdown:
            links[len(kept)] = markdown.group(2)
            kept.append(markdown.group(1).strip())
        elif bare:
            if kept:
                links[len(kept) - 1] = bare.group(1)
        else:
            kept.append(line)
    return kept, links


def _parse_product_text(text: str) -> list:
    """Parse select-all-and-copy text from the Cisco NIAPCL search results.

    A product is a name line immediately followed by its "Manufacturer :"
    line; the field lines after that (Categories, Security Mechanism
    Groups, Classification, Country) belong to it. Requiring the
    Manufacturer line means page chrome copied along with the results
    (headings, filters, pager, footer) is ignored instead of becoming bogus
    products, which is what rejected the first two attempts in #55.
    Text from several result pages can be pasted together.
    """
    lines, links = _extract_links(
        [ln.strip() for ln in text.splitlines() if ln.strip()])
    products = []
    current = None
    for index, line in enumerate(lines):
        parsed = _field(line)
        if parsed:
            label, value = parsed
            if current is not None:
                if label == "Manufacturer":
                    current["manufacturer"] = value
                elif label == "Categories":
                    current["category"] = value
            continue
        following = _field(lines[index + 1]) if index + 1 < len(lines) else None
        if following and following[0] == "Manufacturer":
            current = {
                "name": line,
                "manufacturer": "",
                "category": "",
                "link": links.get(index),
                "raw_text": line,
            }
            products.append(current)
        else:
            current = None  # page chrome between products
    # The same product can be pasted twice when pages overlap.
    unique, seen = [], set()
    for product in products:
        key = nato_links.name_key(product)
        if key not in seen:
            seen.add(key)
            unique.append(product)
    return unique


def _capture_date(value: str) -> str:
    """Validate a YYYY-MM-DD capture date; default to today (UTC)."""
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _load_latest_snapshot(snapshot_dir: str):
    files = sorted(Path(snapshot_dir).glob("????-??-??.json"))
    if not files:
        raise SystemExit(f"No snapshot files found in {snapshot_dir}")
    path = files[-1]
    with open(path, encoding="utf-8") as f:
        return path, json.load(f)

def _write_outputs(applied: bool, summary: str) -> None:
    with open("nato_issue_summary.txt", "w", encoding="utf-8") as f:
        f.write(summary + "\n")
    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as f:
            flag = "true" if applied else "false"
            f.write(f"applied={flag}\n")
    print(summary)

def _remember_links(links, products):
    for row in products:
        if nato_links.valid_link(row.get("link")):
            links[nato_links.name_key(row)] = row["link"]


def main() -> None:
    issue_body = os.environ["ISSUE_BODY"]
    fields = _parse_issue_body(issue_body)

    # Current form: one box for all pages. Older issues used one box per page.
    pasted = "\n".join(filter(None, (
        _clean(fields.get("Product text (all pages)", "")),
        _clean(fields.get("Page 1 product text", "")),
        _clean(fields.get("Page 2 product text (if applicable)", "")),
    )))
    reported_total = _clean(fields.get("Total product count shown on site", ""))
    issue = os.environ.get("ISSUE_NUMBER", "")
    capture = _clean(fields.get("Capture date", ""))
    captured_at = _capture_date(capture)
    if issue and not re.fullmatch(r"[1-9][0-9]*", issue):
        raise SystemExit("Invalid capture issue number")
    if (issue or capture) and (capture != captured_at or captured_at > datetime.now(timezone.utc).date().isoformat()):
        _write_outputs(False, "Enter the actual capture date in YYYY-MM-DD format, up to today in UTC.")
        return

    # A committed capture is immutable. Resume its original messages even
    # after a newer capture supersedes it or the source snapshot rotates out.
    store = Path(config.SNAPSHOT_DIR)
    fingerprint = pe.identifier(issue, issue_body.strip())
    if issue:
        prior = list((store / "manual").glob(f"????-??-??-{issue}.json"))
        if prior:
            saved = pe.read(prior[0])
            if len(prior) != 1 or saved.get("submission") != fingerprint:
                _write_outputs(False, "This issue already has a saved capture. Restore its original text to "
                               "finish delivery, or use a new issue for a correction.")
                return
            _write_outputs(True, saved["summary"] + "\n\nResuming the saved capture.")
            return

    parsed = _parse_product_text(pasted)

    summary_lines = [f"Parsed **{len(parsed)}** product(s) from the pasted text."]

    snapshot_dir = config.SNAPSHOT_DIR
    snap_path, full_snapshot = _load_latest_snapshot(snapshot_dir)
    old_nato = full_snapshot.get(DOMAIN_KEY, {"pages": {}, "cisco_products": []})
    stored_count = len(old_nato.get("cisco_products", []))

    if captured_at < (old_nato.get("captured_at") or "")[:10]:
        _write_outputs(False, "A newer capture is already stored. The baseline was retained.")
        return
    if not parsed:
        _write_outputs(False, f"Parsed {len(parsed)} listings against {stored_count} stored. Check all pages.")
        return
    if (issue or reported_total) and reported_total != str(len(parsed)):
        _write_outputs(False, f"Parsed {len(parsed)} distinct listings. Check the total and paste all result pages.")
        return
    if any(not re.search(r"\bcisco\b", item.get("manufacturer", ""), re.I) for item in parsed):
        _write_outputs(False, "The listing must contain only Cisco results. Check the manufacturer filter.")
        return
    pasted_links = sum(bool(p.get("link")) for p in parsed)
    if pasted_links != len({p["link"].casefold() for p in parsed if p.get("link")}):
        _write_outputs(False, "Multiple products use the same catalogue URL. Check the pasted links.")
        return
    links = nato_links.catalogue(store)
    previous = old_nato.get("cisco_products", [])
    _remember_links(links, previous)
    nato_links.fill_missing(previous, links)
    nato_links.fill_missing(parsed, links)
    new_nato = {
        "pages": {"cisco_products": parsed},
        "cisco_products": parsed,
        "captured_at": captured_at,
    }
    diff = differ.diff_nato(old_nato, new_nato)
    added, removed = diff["cisco_added"], diff["cisco_removed"]
    renamed, updated = diff["cisco_renamed"], diff.get("cisco_updated", [])
    for pair in renamed:
        if nato_links.valid_link(pair["old"].get("link")):
            links[nato_links.name_key(pair["new"])] = pair["old"]["link"]
    for row in updated:
        prior_url = links.get(nato_links.name_key(row.get("old_values", {})))
        if prior_url:
            links[nato_links.name_key(row)] = prior_url
    nato_links.fill_missing(parsed, links)
    _remember_links(links, parsed)
    nato_links.fill_missing(updated, links)
    reset = bool(diff["baseline_reset"] or not stored_count)
    summary_lines.append(f"Stored count {stored_count} → {len(parsed)}. Capture {captured_at}. "
                         f"New {len(added)}, removed {len(removed)}, renamed {len(renamed)}, updated {len(updated)}.")
    if reset:
        summary_lines.append("This would set a new baseline. No new-listing alerts will be sent.")
    for heading, rows in (("New Cisco NATO NIAPCL listings", added),
                          ("Removed since last baseline", removed), ("Updated listings", updated)):
        if rows:
            summary_lines.append(heading + "\n" + "\n".join(
                f"- {row.get('old_values', {}).get('name') + ' → ' if row.get('old_values', {}).get('name') else ''}"
                f"{row['name']} ({row.get('category', '')})" for row in rows))
    if renamed:
        summary_lines.append("Likely renames, not announced as new.\n" + "\n".join(
            f"- {pair['old']['name']} → {pair['new']['name']}" for pair in renamed))
    if not (added or removed or renamed or updated):
        summary_lines.append("No changes from the current stored baseline.")
    total_links = sum(bool(row.get("link")) for row in parsed)
    if not pasted_links:
        summary_lines.append(f"The paste had no product URLs. {total_links} of {len(parsed)} links "
                             "were recovered from previous captures.")
    else:
        summary_lines.append(f"Catalogue URLs available for {total_links} of {len(parsed)} listings.")

    # A self-reported total alone cannot distinguish a truncated paste from
    # genuine removals. Require a separate review of this exact old/new pair.
    large = len(removed) >= 10 or len(added) >= 10 or (
        stored_count >= 5 and (5 * len(removed) >= stored_count or 2 * len(added) >= stored_count))
    if reset or large:
        token = pe.identifier("nato-review", fingerprint, previous, old_nato.get("captured_at"), parsed)
        approved = (issue and os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
                    and os.getenv("NATO_APPROVAL_TOKEN") == token)
        if not approved:
            summary_lines.append("**Review required.** The stored baseline was retained. Check all pages and "
                                 "the count. If this change is genuine, a maintainer can run NATO Cisco Issue "
                                 f"Intake with this issue number and approval_token `{token}`.")
            _write_outputs(False, "\n\n".join(summary_lines))
            return

    summary = "\n\n".join(summary_lines)
    if issue:
        new_nato.update(issue=int(issue), reported_total=len(parsed))
        alerts = [] if reset else added
        delivery = {"webex": "pending", "email": "pending"} if alerts else {}
        ledger = store / "manual" / f"{captured_at}-{issue}.json"
        pe.save(ledger, {"issue": issue, "captured_at": captured_at, "count": len(parsed),
                         "previous": stored_count, "baseline_reset": reset, "submission": fingerprint,
                         "summary": summary, "delivery": delivery, "additions": alerts,
                         "events": [] if reset else pe.events({"nato": diff}, captured_at)})
        pe.save(store / nato_links.INDEX, links)

    # Update in place so a capture cannot suppress today's scheduled collection.
    # The workflow publishes this baseline and the pending delivery before sending.
    full_snapshot[DOMAIN_KEY] = new_nato
    pe.save(snap_path, full_snapshot)
    _write_outputs(True, summary)


if __name__ == "__main__":
    main()
