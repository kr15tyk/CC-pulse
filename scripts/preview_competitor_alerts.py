"""Read-only replay of competitor rules over consecutive saved snapshot pairs.

Run from the project root with python -m scripts.preview_competitor_alerts.
"""

import argparse
import json
import logging
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import config
import main
import pulse_events as pe
from competitor_alerts import DEFAULT_VENDORS, brand, candidates


def replay(store, vendors):
    """Apply today's rules without collecting, persisting, or contacting a provider."""
    paths = sorted(Path(store).glob("????-??-??.json"))
    if len(paths) < 2:
        raise ValueError("Need at least two saved snapshots. Check CC_SNAPSHOT_DIR.")
    dates = {date.fromisoformat(p.stem) for p in paths}
    start, end = min(dates) + timedelta(days=1), max(dates)
    missing = [str(start + timedelta(days=i)) for i in range((end - start).days + 1)
               if start + timedelta(days=i) not in dates]
    vendors = {name.casefold(): name for name in map(brand, vendors)}
    prior = pe.read(paths[0])
    alerts = []
    overlap = 0
    for path in paths[1:]:
        snapshot = pe.read(path)
        diff = main._prepare_diff(prior, snapshot, path.stem)
        entries = pe.events(diff, path.stem)
        # The preview stays relative to ordinary alerts even on an opted-in host.
        ordinary = [a for a in diff["alerts"] if not a.get("competitor")]
        additional = candidates(entries, ordinary, vendors.values())
        overlap += len(candidates(entries, (), vendors.values())) - len(additional)
        alerts.extend(additional)
        prior = snapshot
    counts = Counter(a["competitor"].casefold() for a in alerts)
    return dict(
        baseline=paths[0].stem, first_comparison=paths[1].stem, through=paths[-1].stem,
        comparisons=len(paths) - 1, missing_dates=missing, additional_items=len(alerts),
        alert_dates=sorted({a["date"] for a in alerts}), already_flagged=overlap,
        by_vendor={label: counts[key] for key, label in vendors.items()},
        by_milestone=dict(Counter(a["reason"].removeprefix("Competitor · ") for a in alerts)),
        alerts=alerts,
    )


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", action="append",
                        help="Repeat for each vendor. Defaults to the four dashboard vendors.")
    parser.add_argument("--json", action="store_true", help="Print a machine-readable summary and matching alerts.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    try:
        summary = replay(config.SNAPSHOT_DIR, args.vendor or DEFAULT_VENDORS)
    except ValueError as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    print(f'{summary["first_comparison"]} to {summary["through"]} · {summary["comparisons"]} comparisons')
    if summary["missing_dates"]:
        print("Missing dates · " + ", ".join(summary["missing_dates"]))
    print(f'{summary["additional_items"]} additional priority items on {len(summary["alert_dates"])} dates'
          f' · {summary["already_flagged"]} already flagged · No messages sent')
    print(" · ".join(f"{v} {count}" for v, count in summary["by_vendor"].items()))
    for alert in summary["alerts"]:
        print(f'{alert["date"]} · {alert["reason"]} · {alert["title"]}')


if __name__ == "__main__":
    run()
