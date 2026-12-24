# One-off processor for the "NATO Cisco Baseline Update" GitHub Issue Form
# (.github/ISSUE_TEMPLATE/nato-cisco-update.yml).
#
# Triggered by .github/workflows/nato_issue_intake.yml whenever a matching
# issue is opened. Parses the manually-copied NATO NIAPCL Cisco product text
# pasted by a human, diffs it against the currently-stored baseline using the
# existing differ.diff_nato() logic, fires the normal Cisco-celebration
# Webex/email alert for any genuinely new listings (reusing emailer.py
# unchanged), updates the stored snapshot, and reports back on the issue.
#
# This script never contacts ia.nato.int itself -- all NATO-site data enters
# the system only via a human manually pasting text they copied from their
# own browser session, per the standing "no automated NATO access" rule.
from __future__ import annotations

import glob
import json
import os
import re
import sys
from datetime import datetime, timezone

# Running as `python scripts/nato_issue_intake.py` only puts this file's own
# directory (scripts/) on sys.path, not the repo root -- add the root
# explicitly so `import config`/`differ`/`emailer` (which live at the repo
# root) work.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import differ
import emailer
import pulse_events as pe
from pathlib import Path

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
_PRODUCT_URL = r"https://www\.ia\.nato\.int/niapc/Product/[^\s()<>]+"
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


def _name_key(product: dict) -> str:
    return " ".join(str(product.get("name") or "").split()).casefold()


def _restore_links(products: list, snapshot_dir: str, renamed: list) -> int:
    """Fill missing links from stored snapshots; return how many were filled.

    Pasted text usually has no URLs, so without this each capture would drop
    the links already on record, along with the ability to match on them.
    """
    missing = {_name_key(p): p for p in products if not p.get("link")}
    aliases = {_name_key(pair["old"]): _name_key(pair["new"]) for pair in renamed}
    filled = 0
    for path in sorted(glob.glob(os.path.join(snapshot_dir, "*.json")), reverse=True):
        if not missing:
            break
        with open(path, encoding="utf-8") as f:
            stored = json.load(f).get(DOMAIN_KEY, {}).get("cisco_products", [])
        for item in stored:
            key = _name_key(item)
            product = missing.get(key) or missing.get(aliases.get(key, ""))
            if item.get("link") and product:
                product["link"] = item["link"]
                del missing[_name_key(product)]
                filled += 1
    return filled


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
        key = _name_key(product)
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
    files = sorted(glob.glob(os.path.join(snapshot_dir, "*.json")))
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

    parsed = _parse_product_text(pasted)

    summary_lines = [f"Parsed **{len(parsed)}** product(s) from the pasted text."]

    snapshot_dir = config.SNAPSHOT_DIR
    snap_path, full_snapshot = _load_latest_snapshot(snapshot_dir)
    old_nato = full_snapshot.get(DOMAIN_KEY, {"pages": {}, "cisco_products": []})
    stored_count = len(old_nato.get("cisco_products", []))

    if captured_at < (old_nato.get("captured_at") or "")[:10]:
        _write_outputs(False, "A newer capture is already stored. The baseline was retained.")
        return
    if not parsed or len(parsed) * 2 < stored_count:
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
    restored = _restore_links(parsed, snapshot_dir, [])
    # One list, stored once: the per-page copy kept for the old automated
    # scrape drifted from this list (30 vs 40 products) and would produce
    # false "new" items on the dashboard.
    new_nato = {
        "pages": {"cisco_products": parsed},
        "cisco_products": parsed,
        "captured_at": captured_at,
    }

    diff = differ.diff_nato(old_nato, new_nato)
    cisco_added = diff["cisco_added"]
    cisco_removed = diff["cisco_removed"]
    cisco_renamed = diff["cisco_renamed"]
    baseline_reset = diff["baseline_reset"]
    restored += _restore_links(parsed, snapshot_dir, cisco_renamed)
    summary_lines.append(f"Stored count {stored_count} → {len(parsed)}. Capture {captured_at}. "
                         f"New {len(cisco_added)}, removed {len(cisco_removed)}, renamed {len(cisco_renamed)}.")
    if issue:
        new_nato["issue"] = int(issue)
        new_nato["reported_total"] = len(parsed)
    accepted = []


    if cisco_added and baseline_reset:
        summary_lines.append(
            f"{len(cisco_added)} product(s) looked new, but this matches the "
            f"pattern of a baseline re-key rather than genuine new listings -- "
            f"celebration alert suppressed."
        )
    elif cisco_added:
        if not config.DRY_RUN:
            for channel, sender in (("Webex", emailer.send_cisco_cert_celebration),
                                    ("email", emailer.send_cisco_cert_email)):
                try:
                    status = sender(cisco_added, source="nato")
                    accepted.append(f"{channel} " + ("accepted" if status else "unconfirmed"))
                except Exception:
                    accepted.append(f"{channel} unconfirmed")
        summary_lines.append(", ".join(accepted) or "No messages sent in dry run.")
        added_lines = [f"- {p.get('name')} ({p.get('category')})" for p in cisco_added]
        summary_lines.append(
            "New Cisco NATO NIAPCL listings\n"
            + "\n".join(added_lines)
        )

    if cisco_removed:
        removed_lines = [f"- {p.get('name')}" for p in cisco_removed]
        summary_lines.append(
            "Removed since last baseline:\n" + "\n".join(removed_lines)
        )

    if cisco_renamed:
        renamed_lines = [
            f"- {pair['old'].get('name')} → {pair['new'].get('name')}"
            for pair in cisco_renamed
        ]
        summary_lines.append(
            "Likely renames, not announced as new. If one is really a different "
            "product, announce it by hand:\n" + "\n".join(renamed_lines)
        )

    if not cisco_added and not cisco_removed and not cisco_renamed:
        summary_lines.append("No changes from the current stored baseline.")
    summary_lines.append(f"Capture date recorded: {captured_at}.")

    if not pasted_links:
        summary_lines.append(
            f"Warning: the paste had no product URLs. {restored} of {len(parsed)} "
            f"link(s) were carried over from earlier snapshots; without a link, a "
            f"reworded listing can only be matched by name."
        )

    if issue:
        ledger = Path(snapshot_dir) / "manual" / f"{captured_at}-{issue}.json"
        if not ledger.exists():
            pe.save(ledger, {"issue": issue, "captured_at": captured_at, "count": len(parsed),
                             "previous": stored_count, "baseline_reset": baseline_reset,
                             "delivery": accepted, "events": pe.events({"nato": diff}, captured_at)})
        summary_lines.append(f"Catalogue URLs available for {pasted_links + restored} of {len(parsed)} listings.")
    full_snapshot[DOMAIN_KEY] = new_nato
    # Update the latest snapshot in place. Writing a new file dated today would
    # make that day's scheduled run see "today's snapshot already exists" and
    # skip all monitoring. The next run carries this baseline forward.
    out_path = snap_path
    pe.save(out_path, full_snapshot)

    summary_lines.append(
        f"Baseline updated: `{out_path}` now holds {len(parsed)} Cisco product(s)."
    )
    _write_outputs(applied=True, summary="\n\n".join(summary_lines))

if __name__ == "__main__":
    main()
