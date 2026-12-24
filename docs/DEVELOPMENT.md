# Development

## Setup

Requires Python 3.10 or newer. The macOS system `python3` is 3.9 and will fail at import on the `X | None` type syntax; build the venv from a newer interpreter (e.g. `brew install python@3.12`).

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

## Tests

```bash
python -m pytest -q
```

The suite covers collectors, source-health fallback, diff behavior, notification routing, weekly merging, and dashboard/RSS rendering. New collectors should include tests for:

- A normal non-empty response
- An empty or malformed response
- A partially failed paginated response
- Last-known-good retention
- Initial baseline behavior
- Additions, revisions, removals, and relevant status transitions
- Presentation and notification routing

Run syntax and patch checks before handing off changes:

```bash
python -m py_compile *.py scripts/*.py scripts/webex/*.py
node --check dashboard_templates/explorer.js
node --check dashboard_templates/competitors.js
git diff --check
```

For optional browser checks, use a local installation of Playwright with Chromium. Run `node tests/dashboard_browser.cjs docs/cc_dashboard.html` or pass the path to a replayed dashboard. Set `CHROME_CHANNEL=chrome` to use installed Google Chrome. The test blocks external page requests, reads counts from the generated page and exercises the four views, older links, region filters and mobile widths. Playwright is not required by the scheduled workflows.

## Architecture

- `collector.py` retrieves and normalizes source data.
- `main.py` applies health policy, stores snapshots, orchestrates diffs, and routes notifications.
- `differ.py` computes structured changes and keyword alerts.
- `source_health.py` checks individual source pages and retains the last usable records when needed.
- `pulse_events.py` builds dated records, historical coverage, inventory, milestones and RSS.
- `dashboard.py` and `dashboard_templates/` render the standalone dashboard.
- `reports.py` formats the daily email, weekly digest and team recap.
- `delivery.py` tracks completed and uncertain stages so a retry can avoid duplicate delivery.
- `emailer.py` renders and sends email, Webex, and webhook messages.
- `config.py` defines endpoints, thresholds, keywords, and environment-backed settings.

## Safe change workflow

1. Add or update collector fixtures before changing comparison behavior.
2. Keep fetch-success metadata separate from returned records so valid empty results can be distinguished from failures.
3. Apply fallback at the narrowest safe scope; do not block healthy domains.
4. Baseline a newly introduced source once without alerts.
5. Test generated dashboard, RSS, email, and Webex payloads without sending them.
6. Finish with a live read-only collection in dry-run mode.

## Replay an existing date

From a checkout with a separate snapshot-store worktree, choose a retained date and run the preview command. Replace the sample date with a date in that store.

```bash
python main.py --preview --date 2026-12-24 --output-dir preview
```

Open the generated index locally. It links to the dashboard, production comparison, available emails and Webex preview. Historical replay uses saved accepted snapshots and cannot reproduce the original network failures. The earliest stored day may have only a saved comparison. The public Actions artifact excludes operator mail. The first history build reads older dated changes from Git and enriches recent comparisons when a matching snapshot pair exists. Historical recovery never schedules alerts. Keep the events, manual and delivery folders when rotating snapshots.
