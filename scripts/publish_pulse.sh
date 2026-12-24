#!/usr/bin/env bash
# Production writer jobs share a concurrency group. Never force-push on conflict.
set -euo pipefail
if [[ "${GITHUB_REF:-}" != refs/heads/main ]]; then
  echo "::error::Production publication requires main"
  exit 1
fi

case "$1" in
  snapshots)
    cd snapshot-store
    branch=snapshots
    message="CC Pulse snapshot and delivery update"
    if [[ "${ISSUE_NUMBER:-}" =~ ^[1-9][0-9]*$ ]]; then
      message="NATO Cisco baseline update via issue #$ISSUE_NUMBER"
    fi
    # Include tracked deletions from rotation and ignored new records. Never
    # force-add a whole directory that may contain private diagnostics.
    day='[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    for pattern in "$day.json" "diffs/${day}_diff.json" "delivery/$day-"{daily,weekly}.json \
                   "events/$day.json" events/backfill.json "manual/$day-[0-9]*.json" links/nato.json; do
      spec=":(top,glob)$pattern"
      matches=$(git ls-files --cached --others -- "$spec")
      if [[ -n "$matches" ]]; then git add -f -A -- "$spec"; fi
    done
    ;;
  dashboard)
    branch=main
    message="CC Pulse dashboard update"
    # A failed email may follow a successful render. If rendering itself
    # failed, otherwise valid files from the checkout can mask a partial write.
    python - <<'PY'
import json
import os
from pathlib import Path
from xml.etree import ElementTree

if os.getenv("PROCESSING_OUTCOME") == "failure":
    receipts = Path("snapshot-store/delivery").glob("*-daily.json")
    completed = any(
        record.get("run_id") == os.environ["GITHUB_RUN_ID"]
        and record.get("stages", {}).get("render") == "complete"
        for record in (json.loads(path.read_text(encoding="utf-8")) for path in receipts)
    )
    if not completed:
        raise SystemExit("Current run did not confirm rendering. Previous dashboard retained.")

html = Path("docs/cc_dashboard.html").read_text(encoding="utf-8")
if not html.rstrip().endswith("</html>"):
    raise SystemExit("Incomplete dashboard output")
for suffix in ("", "_cisco", "_standards", "_international", "_industry"):
    feed = Path(f"docs/cc_pulse{suffix}.rss")
    if ElementTree.parse(feed).find("channel") is None:
        raise SystemExit(f"Missing RSS channel in {feed}")
PY
    git add -- docs/cc_dashboard.html docs/cc_pulse{,_cisco,_standards,_international,_industry}.rss
    ;;
  *) echo "Expected snapshots or dashboard" >&2; exit 2 ;;
esac

if git diff --cached --quiet; then
  echo "No changes to publish on $branch"
  exit 0
fi
git config user.name cc-pulse-bot
git config user.email cc-pulse-bot@users.noreply.github.com
git commit -m "chore: $message [skip ci]"
# A code push can advance main while the collectors are running.
git pull --rebase origin "$branch"
git push origin "HEAD:$branch"
