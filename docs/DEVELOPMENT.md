# Development

## Setup

Use Python 3.10 or newer. Check `python3 --version` before creating the virtual environment. The Tests workflow uses Python 3.11 and Node.js 24.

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

Follow the [browser check instructions](OPERATIONS.md#dashboard-checks) to run both Playwright checks used by CI. One builds a fresh dashboard with test data and the other checks the published copy in `docs/`. Set `CHROME_CHANNEL=chrome` to use an installed Google Chrome. The tests block external page requests and exercise all four views, older links, filters and mobile widths. The scheduled jobs do not need Playwright.

## Architecture

- `collector.py` retrieves and normalizes source data.
- `csfc_http.py` handles NSA pacing and PDF validators. Only the daily CSfC job reads the latest dated snapshot from the snapshots branch into a temporary file (`CC_CSFC_PRIOR`). The read is optional and uses the job's read-only GitHub token. The collector gets no token. Local collections use the latest dated file in `CC_SNAPSHOT_DIR` by default. Weekly reports use stored comparisons.
- `main.py` applies health policy, stores snapshots, orchestrates diffs, and routes notifications.
- `differ.py` computes structured changes and candidate alerts. `priority_terms.py` handles spelling variants shared with the government news collector.
- `reports.prioritize` links alerts to Activity records and combines matches. `alert_rules.py` classifies alerts and groups versioned CSfC changes. `alert_routing.py` checks which records already have a dedicated message.
- `competitor_alerts.py` selects optional vendor milestones. [Preview the impact](OPERATIONS.md#preview-competitor-alerts) with the current data checkout.
- `source_health.py` checks individual source pages and retains the last usable records when needed.
- `pulse_events.py` builds dated records, historical coverage, inventory, milestones and RSS.
- `competitor_data.py` builds the current product, Protection Profile and upcoming date comparisons.
- `dashboard.py` and `dashboard_templates/` render the standalone dashboard.
- `reports.py` formats the daily email, weekly digest and team recap.
- `delivery.py` tracks completed and uncertain stages so a retry can avoid duplicate delivery.
- `emailer.py` renders and sends email, Webex, and webhook messages.
- `config.py` defines endpoints, thresholds, keywords, and environment-backed settings.

## Safe change workflow

1. Add or update collector fixtures before changing comparison behavior.
2. Keep fetch-success metadata separate from returned records so valid empty results can be distinguished from failures.
3. Limit fallback to the affected pages so healthy domains can still report changes.
4. Baseline a newly introduced source once without alerts.
5. Test generated dashboard, RSS, email, and Webex payloads without sending them.
6. Finish with a live read-only collection in dry-run mode.

## Replay an existing date

Follow [Preview locally, including email](OPERATIONS.md#preview-locally-including-email) to connect the snapshots branch and replay the latest stored date. Keep a full data checkout outside the source directory so pytest won't collect older tests from that branch.

Open `preview/index.html` for the dashboard, production comparison, available emails and Webex preview. The Actions preview artifact excludes email previews. A replay uses the accepted snapshots and cannot reproduce the original network failures. The earliest day may have only a saved comparison.

For just the dashboard and five RSS feeds, use `python main.py --staging`. It reads the latest stored comparison and writes to the ignored `preview/staging/` folder. The former public staging URL redirects readers to the live dashboard. The separate `--redash` command writes to `docs/` for publication.

## History recovery

Keep the snapshot checkout's Git history and its `events/`, `manual/` and `delivery/` directories when rotating data. Version 2 of the history import uses `git log --no-renames` to find dated comparisons even when two quiet days have identical contents. A missing or older `events/backfill.json` triggers recovery. The next persistent build saves the recovered days and updates the marker automatically. Leave the marker and existing records in place.

A recovered comparison with zero changes counts as a covered day. A day without a comparison stays a gap. Recovery does not send historical alerts or reset delivery receipts. Run `python -m pytest -q tests/test_history_backfill.py` after changing this logic.
