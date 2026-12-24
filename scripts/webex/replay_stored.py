"""Preview or explicitly backfill saved alerts to one destination.

Run from the repo root with python -m scripts.webex.replay_stored. Use resume
for interrupted production runs. Backfills deliberately resend selected items.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import config
import emailer
from scripts.webex.backfill_niap_news import (
    load_niap_news_record, positive_news_id, snapshot_date,
)


def select(day: str, source: str | None, title: str | None, destination: str) -> list:
    if source == "NIAP News ID":
        if destination != "webex":
            raise ValueError("A NIAP announcement ID can only be replayed to Webex")
        item = load_niap_news_record(config.SNAPSHOT_DIR, day, positive_news_id(title))
        return [("NIAP announcement", emailer.send_niap_news_webex, [item])]

    path = Path(config.DIFF_DIR) / f"{day}_diff.json"
    if not path.is_file():
        raise ValueError(f"No stored diff for {day}. Check dates and retention.")
    diff = json.loads(path.read_text(encoding="utf-8"))
    alerts = diff.get("alerts", [])
    if source:
        alerts = [
            item for item in alerts
            if item.get("source") == source and item.get("title") == title
        ]
        if len(alerts) != 1:
            raise ValueError(f"Expected one stored alert for {day}, found {len(alerts)}")

    selected = []
    # A whole-day replay also sends the dedicated NIAP TD announcement.
    if not source and destination == "webex":
        announced = {td.get("title") for td in diff.get("niap", {}).get("tds", {}).get("added", [])}
        alerts = [a for a in alerts if not (a.get("source") == "NIAP TD" and a.get("title") in announced)]
    if alerts:
        senders = {
            "webex": emailer.send_webex_alert,
            "webhook": emailer.send_webhook_alert,
            "email": emailer.send_alert_email,
        }
        selected.append(("keyword alerts", senders[destination], alerts))
    if not source and destination == "webex":
        decisions = diff.get("niap", {}).get("tds", {}).get("added", [])
        if decisions:
            selected.append(("NIAP TDs", emailer.send_new_tds_webex, decisions))
    return selected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dates", required=True, help="Comma-separated UTC dates")
    parser.add_argument("--source")
    parser.add_argument("--title")
    parser.add_argument("--destination", choices=("webex", "webhook", "email"), required=True)
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    if args.send and config.DRY_RUN:
        parser.error("Cannot send in dry-run mode")
    if args.source is not None or args.title is not None:
        if not args.source or not args.title:
            parser.error("A filtered replay requires both source and title")
    if not args.source and args.destination == "email":
        parser.error("Email replay requires one exact alert")

    # Resolve the entire request before making any outbound call.
    try:
        days = list(dict.fromkeys(snapshot_date(value.strip()) for value in args.dates.split(",")))
        if args.source and len(days) != 1:
            parser.error("A filtered replay requires one date")
        planned = []
        for day in days:
            selected = select(day, args.source, args.title, args.destination)
            if not selected:
                print(f"{day} has no matching stored alerts for {args.destination}.")
            for label, sender, items in selected:
                print(f"{day} • {args.destination} • {len(items)} {label}")
                messages = []
                for item in items:
                    title = item.get("title") or item.get("identifier") or label
                    print(f"  {title[:200]!r}")
                    messages.append({**item, "title": f"Backfill {day} — {title}"})
                planned.append((day, label, sender, messages))
    except (ValueError, argparse.ArgumentTypeError) as exc:
        parser.error(str(exc))

    if not args.send:
        print("Preview complete. No messages sent.")
        return
    for day, label, sender, items in planned:
        if sender(items) is not True:
            raise SystemExit(f"{day} {label} delivery to {args.destination} was not confirmed")
        print(f"{day} {label} accepted by {args.destination}.")


if __name__ == "__main__":
    main()
