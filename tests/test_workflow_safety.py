"""Exercise the real workflow commands using only synthetic files and local Git indexes."""
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from unittest.mock import Mock

import pytest

from scripts import check_delivery
from scripts.check_delivery import inspect_run

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {p.stem: yaml.safe_load(p.read_text()) for p in (ROOT / ".github/workflows").glob("*.yml")}
PULSE = WORKFLOWS["cc_pulse"]["jobs"]
DAY = date(2026, 12, 21)


def test_only_production_writers_share_a_queue_and_can_modify_branches():
    writers = set()
    for name, workflow in WORKFLOWS.items():
        assert workflow["permissions"] == {"contents": "read"}
        for job_id, job in workflow["jobs"].items():
            if job.get("permissions", {}).get("contents") == "write":
                writers.add((name, job_id))
                assert "github.ref == 'refs/heads/main'" in job["if"]
                assert job["concurrency"] == {"group": "cc-pulse-production-writers", "queue": "max"}
                assert job["steps"][0]["with"]["fetch-depth"] == 0
            for step in job["steps"]:
                if "uses" in step:
                    assert re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", step["uses"])
    assert writers == {("cc_pulse", "merge-and-notify"), ("nato_issue_intake", "process")}


def test_csfc_prior_is_optional_read_only_and_outside_the_artifact():
    steps = PULSE["collect"]["steps"]
    prior = next(step for step in steps if "GH_TOKEN" in step.get("env", {}))
    collect = next(step for step in steps if step.get("name") == "Collect domain")
    assert steps.index(prior) < steps.index(collect)
    assert prior["if"] == "matrix.domain == 'csfc'" and prior["continue-on-error"] is True
    assert prior["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "git/trees/snapshots" in prior["run"] and "?ref=snapshots" in prior["run"]
    assert '"$RUNNER_TEMP/csfc-prior.json"' in prior["run"]
    assert collect["env"] == {"CC_CSFC_PRIOR": "${{ runner.temp }}/csfc-prior.json"}
    assert steps[-1]["with"]["path"] == "snapshots/partial/${{ matrix.domain }}.json"
    assert PULSE["collect"]["if"] == "needs.resolve-mode.outputs.mode == 'daily'"


def test_previews_and_collectors_cannot_deliver_or_publish():
    inputs = WORKFLOWS["cc_pulse"][True]["workflow_dispatch"]["inputs"]
    assert inputs["mode"]["default"] == "preview"
    for job in ("preview", "collect"):
        assert "secrets." not in str(PULSE[job])
        assert PULSE[job]["steps"][0]["with"]["persist-credentials"] is False
    assert "outputs.mode != 'preview'" in PULSE["merge-and-notify"]["if"]
    artifact = PULSE["preview"]["steps"][-1]["with"]
    assert set(artifact["path"].splitlines()) == {
        "preview/cc_dashboard.html", "preview/cc_pulse*.rss",
        "preview/webex-preview.html", "preview/daily-summary.html",
    }
    for name in ("repost_missed_alerts", "send_filtered_stored_alert", "delete_webex_msg"):
        assert WORKFLOWS[name][True]["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True


@pytest.mark.parametrize(("mode", "kwargs", "expected"), [
    ("", {}, "preview"),
    ("weekly", {"PREVIEW": "true", "GITHUB_REF": "refs/heads/topic"}, "preview"),
    ("resume-daily", {"REQUEST_DATE": str(DAY)}, "resume-daily"),
    ("resume-weekly", {"REQUEST_DATE": str(DAY)}, "resume-weekly"),
    ("resume-daily", {}, None),
    ("resume-weekly", {"REQUEST_DATE": "2026-02-29"}, None),
    ("daily", {"REQUEST_DATE": str(DAY)}, None),
    ("daily", {"APPROVALS": "abc,def"}, "daily"),
    ("weekly", {"APPROVALS": "abc"}, None),
    ("redash", {"GITHUB_REF": "refs/heads/topic"}, None),
    ("unknown", {}, None),
    ("", {"EVENT_NAME": "schedule", "EVENT_SCHEDULE": "unexpected"}, None),
])
def test_resolve_dispatch(tmp_path, mode, kwargs, expected):
    (tmp_path / "python").symlink_to(sys.executable)
    output = tmp_path / "output"
    result = subprocess.run(["bash", "-e", "-c", PULSE["resolve-mode"]["steps"][0]["run"]],
                            cwd=tmp_path, env={
                                "PATH": f"{tmp_path}:{os.environ['PATH']}",
                                "GITHUB_OUTPUT": str(output), "GITHUB_REF": "refs/heads/main",
                                "EVENT_NAME": "workflow_dispatch", "INPUT_MODE": mode, **kwargs,
                            })
    if expected is None:
        assert result.returncode != 0 and not output.exists()
    else:
        assert result.returncode == 0 and output.read_text().strip() == f"mode={expected}"


@pytest.mark.parametrize(("time", "due", "modes"), [
    ("06:16:59", "2026-12-27", ["daily"]),
    ("06:17:00", "2026-12-28", ["daily", "weekly"]),
    ("06:37:00", "2026-12-28", ["daily", "weekly"]),
])
def test_watch_waits_a_full_day_after_daily_cron(monkeypatch, time, due, modes):
    assert WORKFLOWS["delivery_watch"][True]["schedule"] == [{"cron": "37 6 * * *"}]
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime.fromisoformat(f"2026-12-29T{time}+00:00")
    monkeypatch.setattr(check_delivery, "datetime", clock)
    monkeypatch.setattr(sys, "argv", ["check_delivery.py"])
    for key in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"):
        monkeypatch.delenv(key, raising=False)
    # Monitoring began before both dates. No Git checkout or receipts are needed.
    monkeypatch.setattr(check_delivery.subprocess, "check_output", lambda *args, **kwargs: "1")
    inspect = Mock(return_value=[])
    monkeypatch.setattr(check_delivery, "inspect_run", inspect)
    check_delivery.main()
    clock.now.assert_called_once_with(timezone.utc)
    assert [call.args[1:] for call in inspect.call_args_list] == [(date.fromisoformat(due), mode) for mode in modes]


def test_watch_requires_matching_complete_receipts_and_handles_uncertainty(tmp_path):
    assert len(inspect_run(tmp_path, DAY, "daily")) == 3
    (tmp_path / f"{DAY}.json").write_text("{}")
    (tmp_path / "diffs").mkdir()
    (tmp_path / "diffs" / f"{DAY}_diff.json").write_text("{}")
    (tmp_path / "delivery").mkdir()
    for mode, stages in [
        ("daily", {"snapshot": "complete", "comparison": "complete",
                   "render": "complete", "daily_status_email": "accepted"}),
        ("weekly", {"weekly_email": "accepted", "weekly_webex": "skipped"}),
    ]:
        receipt = tmp_path / "delivery" / f"{DAY}-{mode}.json"
        data = dict(date=str(DAY), mode=mode, completed=True, stages=stages, errors=[])
        receipt.write_text(json.dumps(data))
        assert inspect_run(tmp_path, DAY, mode) == []
        receipt.write_text(json.dumps({**data, "date": "2026-12-20"}))
        assert inspect_run(tmp_path, DAY, mode)
        for value in ("started", "unconfirmed", "failed", "unknown"):
            stages["extra"] = value
            receipt.write_text(json.dumps(data))
            issues = inspect_run(tmp_path, DAY, mode)
            assert "incomplete delivery" in issues
            if value in ("unconfirmed", "started"):
                assert any("provider" in issue for issue in issues)


@pytest.fixture
def publish(tmp_path):
    """Allow local staging only. Record all commit and network commands without executing them."""
    git = shutil.which("git")
    env = {"HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}", "REAL_GIT": git,
           "GITHUB_REF": "refs/heads/main", "GITHUB_RUN_ID": "88", "GIT_CONFIG_NOSYSTEM": "1"}
    (tmp_path / "python").symlink_to(sys.executable)
    stub = tmp_path / "git"
    stub.write_text("""#!/bin/sh
case "$1" in
  ls-files|add|diff) exec "$REAL_GIT" "$@" ;;
  config|commit|pull|push) echo "$*" >> "$HOME/commands" ;;
  *) exit 99 ;;
esac
""")
    stub.chmod(0o700)
    store = tmp_path / "snapshot-store"
    store.mkdir()
    for repo in (tmp_path, store):
        subprocess.run([git, "init", "-q"], cwd=repo, env=env, check=True)

    def invoke(mode, **extra):
        return subprocess.run(["bash", ROOT / "scripts/publish_pulse.sh", mode],
                              cwd=tmp_path, env={**env, **extra}).returncode
    return invoke


def test_snapshot_publication_includes_only_data_files(tmp_path, publish):
    store = tmp_path / "snapshot-store"
    allowed = {f"{DAY}.json", f"diffs/{DAY}_diff.json", f"delivery/{DAY}-daily.json",
               f"delivery/{DAY}-weekly.json", "events/backfill.json", f"events/{DAY}.json",
               f"manual/{DAY}-123.json"}
    (store / ".gitignore").write_text("*.json\n")
    for name in allowed | {"operations.html", "delivery/private.html", "diffs/log.json", "fixture.json"}:
        path = store / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("{}")
    assert publish("snapshots", GITHUB_REF="refs/heads/feature") != 0
    assert not (tmp_path / "commands").exists()
    assert publish("snapshots") == 0
    staged = subprocess.check_output(["git", "ls-files"], cwd=store, text=True)
    assert set(staged.splitlines()) == allowed
    assert (tmp_path / "commands").read_text().splitlines()[-1] == "push origin HEAD:snapshots"


def test_partial_render_cannot_publish_old_feeds_with_new_html(tmp_path, publish):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "cc_dashboard.html").write_text("<html>new</html>")
    for suffix in ("", "_cisco", "_industry", "_standards", "_international"):
        (docs / f"cc_pulse{suffix}.rss").write_text("<rss><channel/></rss>")
    (docs / "private.html").write_text("private")
    assert publish("dashboard", PROCESSING_OUTCOME="failure") != 0
    assert not (tmp_path / "commands").exists()
    delivery = tmp_path / "snapshot-store/delivery"
    delivery.mkdir()
    (delivery / f"{DAY}-daily.json").write_text(json.dumps({
        "run_id": "88", "stages": {"render": "complete", "daily_status_email": "failed"},
    }))
    assert publish("dashboard", PROCESSING_OUTCOME="failure") == 0
    staged = subprocess.check_output(["git", "ls-files"], cwd=tmp_path, text=True).splitlines()
    assert len(staged) == 6 and "docs/private.html" not in staged
    assert (tmp_path / "commands").read_text().splitlines()[-1] == "push origin HEAD:main"
    (docs / "cc_pulse.rss").write_text("<rss>")
    assert publish("dashboard") != 0
