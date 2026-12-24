"""Deliver a committed NATO capture. Each channel has its own durable status."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

import config
import emailer
import pulse_events as pe


def _checkpoint(path, record):
    pe.save(path, record)
    # Under the shared writer lock, push the state before proceeding. If
    # confirmation cannot be persisted, the durable "started" blocks replay.
    subprocess.run(["bash", "scripts/publish_pulse.sh", "snapshots"], check=True)


def _send(channel, record):
    additions = record["additions"]
    if channel == "webex":
        return emailer.send_cisco_cert_celebration(additions, source="nato")
    subject, body = emailer.build_cisco_cert_email(additions, source="nato", day=record["captured_at"])
    return emailer._send_email(subject, body)


def deliver(path, *, checkpoint, send, review="none"):
    record = pe.read(path)
    states = record["delivery"]
    if not isinstance(states, dict) or set(states) != ({"webex", "email"} if record["additions"] else set()):
        raise ValueError("Capture has no valid delivery record")
    if review != "none":
        channel, decision = review.split("-", 1)
        if decision not in ("confirmed", "missing") or states.get(channel) not in ("started", "unconfirmed"):
            raise ValueError("Only an uncertain delivery can be resolved after checking the provider")
        states[channel] = "accepted" if decision == "confirmed" else "pending"
        checkpoint(path, record)

    for channel in states:
        if states[channel] not in ("pending", "failed"):
            continue
        states[channel] = "started"
        checkpoint(path, record)
        try:
            accepted = send(channel, record)
            status = "accepted" if accepted is True else "failed"
        except Exception:
            # A lost provider response can follow acceptance. Never automatically
            # repeat an ambiguous send, even if the other channel succeeds.
            status = "unconfirmed"
        states[channel] = status
        checkpoint(path, record)
    return states


def main():
    if config.DRY_RUN or os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("GITHUB_REF") != "refs/heads/main":
        raise SystemExit("This delivery requires the production NATO intake workflow")
    issue = os.environ["ISSUE_NUMBER"]
    if not re.fullmatch(r"[1-9][0-9]*", issue):
        raise SystemExit("Invalid issue number")
    paths = list((Path(config.SNAPSHOT_DIR) / "manual").glob(f"????-??-??-{issue}.json"))
    if len(paths) != 1:
        raise SystemExit("Expected exactly one saved capture")
    review = os.getenv("NATO_DELIVERY_REVIEW") or "none"
    if review != "none" and os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch":
        raise SystemExit("Provider review requires maintainer dispatch")
    states = deliver(paths[0], checkpoint=_checkpoint, send=_send, review=review)
    confirmed = all(state == "accepted" for state in states.values())
    with open("nato_issue_summary.txt", "a", encoding="utf-8") as out:
        summary = ", ".join(f"{key} {value}" for key, value in states.items())
        out.write("\n\n" + (summary or "No new-listing notifications needed.") + "\n")
        if not confirmed:
            out.write("\nThe baseline is saved. Run NATO Cisco Issue Intake again with this issue number "
                      "to retry failed channels. Check provider records for started or unconfirmed sends "
                      "before selecting confirmed or missing under delivery_review. "
                      "Selecting missing sends that channel again.\n")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write("delivered=" + str(confirmed).lower() + "\n")


if __name__ == "__main__":
    main()
