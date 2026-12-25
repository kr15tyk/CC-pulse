"""Record stage outcomes without storing message contents, addresses or credentials."""
from __future__ import annotations

import logging
import os
from pathlib import Path

import config
import emailer
from pulse_events import read, save

log = logging.getLogger(__name__)


class Delivery:
    def __init__(self, day, mode, *, resume=False, preview=False):
        self.path = Path(config.SNAPSHOT_DIR) / "delivery" / f"{day}-{mode}.json"
        self.preview = preview
        self.messages = {}
        self.data = {"date": str(day), "mode": mode, "stages": {}, "errors": [], "completed": False}
        if not preview:
            if config.DRY_RUN:
                raise ValueError("Use --preview for dry runs")
            if self.path.exists():
                self.data = read(self.path)
                if self.data["completed"]:
                    raise SystemExit(0)
                if not resume:
                    raise SystemExit("Incomplete delivery exists. Use resume for this date.")
            elif resume:
                raise SystemExit("No receipt for this date. Automatic resend is unsafe.")
            self.data.update(run_id=os.environ.get("GITHUB_RUN_ID", ""), errors=[])
            self.flush()

    @property
    def stages(self):
        return self.data["stages"]

    def flush(self):
        if not self.preview:
            save(self.path, self.data)

    def step(self, name, action, *, required=True, local=False):
        previous = self.stages.get(name)
        if previous in ("accepted", "skipped", "complete"):
            return
        if previous in ("unconfirmed", "started") and not local:
            self.stages[name] = "unconfirmed"
            self.flush()
            return
        self.stages[name] = "started"
        self.flush()
        try:
            result = action()
            if local:
                status = "complete"
            elif result is True:
                status = "accepted"
            elif result is None and not required:
                status = "skipped"
            else:
                status = "failed"
        except emailer.UnconfirmedDelivery:
            status = "unconfirmed"
        except Exception as exc:
            log.error("Stage %s failed (%s).", name, type(exc).__name__)
            status = "failed"
            if local:
                self.stages[name] = status
                self.flush()
                raise
        self.stages[name] = status
        self.flush()

    def send(self, name, message, channel):
        if self.preview:
            self.messages[name] = message
            self.stages[name] = "preview only"
            return
        if channel == "operator":
            self.step(name, lambda: emailer.send_operator_email(*message))
        elif channel == "email":
            self.step(name, lambda: emailer._send_email(*message))
        else:
            self.step(name, lambda: emailer.send_message(message, webhook=channel == "webhook"),
                      required=channel == "webex" and bool(config.WEBEX_BOT_TOKEN or config.WEBEX_ROOM_ID))

    def finish(self):
        self.data["errors"] = [key for key, value in self.stages.items()
                               if value in ("failed", "unconfirmed", "started")]
        self.data["completed"] = not self.data["errors"]
        self.flush()
        if not self.preview and (summary := os.getenv("GITHUB_STEP_SUMMARY")):
            with open(summary, "a", encoding="utf-8") as out:
                out.write("## CC Pulse stages\n\n")
                for key, status in self.stages.items():
                    out.write(f"- {key} — {status}\n")
                if "competitor_catalog_unavailable" in self.data.get("warnings", ()):
                    out.write("\n**Warning** · Competitor catalog unavailable. Recorded changes remain available.\n")
        if self.data["errors"]:
            raise RuntimeError("Incomplete stages: " + ", ".join(self.data["errors"]))
