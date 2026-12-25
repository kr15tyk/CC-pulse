"""Check the expected CC Pulse files and delivery receipts, without replaying them."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess


# Offsets from UTC midnight used by the production schedules.
DAILY = timedelta(hours=6, minutes=17)
WEEKLY = timedelta(hours=7)


def inspect_run(store: Path, day: date, mode: str) -> list[str]:
    issues = []
    if mode == "daily":
        for label, path in (
            ("snapshot", store / f"{day}.json"),
            ("daily changes", store / "diffs" / f"{day}_diff.json"),
        ):
            if not path.is_file() or path.stat().st_size == 0:
                issues.append(f"missing {label}")

    path = store / "delivery" / f"{day}-{mode}.json"
    if not path.is_file():
        issues.append("missing delivery receipt")
        return issues
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        issues.append("unreadable delivery receipt")
        return issues
    if not isinstance(receipt, dict) or not isinstance(receipt.get("stages"), dict):
        issues.append("invalid delivery receipt")
        return issues
    if receipt.get("date") != str(day) or receipt.get("mode") != mode:
        issues.append("receipt date or mode mismatch")
    stages = receipt["stages"]
    required = ({"snapshot": "complete", "comparison": "complete", "render": "complete",
                 "daily_status_email": "accepted"} if mode == "daily" else {"weekly_email": "accepted"})
    outcomes = stages.values()
    if (receipt.get("completed") is not True or receipt.get("errors")
            or any(stages.get(key) != expected for key, expected in required.items())
            or any(state not in ("accepted", "skipped", "complete") for state in outcomes)):
        issues.append("incomplete delivery")
    if any(state in ("unconfirmed", "started") for state in outcomes):
        issues.append("check the receipt and provider before retrying unconfirmed sends")
    elif "failed" in outcomes:
        issues.append("failed stage")
    return issues


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    # At 06:17 UTC the previous UTC date has had a full day since daily cron.
    # If the watcher itself is delayed past midnight, still check the date due.
    now = datetime.now(timezone.utc)
    day = args.date or (now - DAILY - timedelta(days=1)).date()
    store = Path(os.environ.get("CC_SNAPSHOT_DIR", "snapshot-store"))
    # A merge into the default branch starts coverage. Old runs had no receipts.
    introduced = subprocess.check_output([
        "git", "log", "--first-parent", "-1", "--diff-filter=A", "--format=%ct",
        "--", ".github/workflows/delivery_watch.yml",
    ], text=True).strip()
    if not introduced:
        raise SystemExit("Cannot determine first monitored run from main history")
    start = datetime.fromtimestamp(int(introduced), timezone.utc)

    report = []
    problems = []
    midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    for mode, offset in (("daily", DAILY), ("weekly", WEEKLY)):
        if mode == "weekly" and day.weekday() != 0:
            continue
        scheduled = midnight + offset
        if scheduled < start:
            report.append(f"{day} {mode} predates receipt monitoring.")
            continue
        issues = inspect_run(store, day, mode)
        line = f"{day} {mode} — " + (", ".join(issues) if issues else "complete")
        report.append(line)
        if issues:
            problems.append(line)

    # Never copy error bodies, captured records or private delivery details to logs.
    print("\n".join(report))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as out:
            out.write("## CC Pulse delivery check\n\n")
            out.writelines(f"- {line}\n" for line in report)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as out:
            out.write("overdue=" + ". ".join(problems) + "\n")
    if problems:
        raise SystemExit("Missing or incomplete CC Pulse output. Review the original run.")


if __name__ == "__main__":
    main()
