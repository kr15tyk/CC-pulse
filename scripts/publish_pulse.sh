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
    # Keep old fixture trees and any local diagnostics out of the commit.
    git add -f -A -- ':(top,glob)????-??-??.json'
    for directory in diffs delivery events manual; do
      if [[ -d "$directory" ]]; then git add -f -A -- "$directory"; fi
    done
    ;;
  dashboard)
    branch=main
    message="CC Pulse dashboard update"
    # A render interrupted while writing either file must not replace the site.
    python - <<'PY'
from pathlib import Path
from xml.etree import ElementTree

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
