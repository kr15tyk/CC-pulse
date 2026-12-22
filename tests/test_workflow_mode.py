"""Run-mode resolution in the scheduled workflow."""
import os
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

_WORKFLOW = Path(__file__).resolve().parent.parent / ".github/workflows/cc_pulse.yml"
_DATA = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))


def _resolve(tmp_path, **env):
    step = next(
        s for s in _DATA["jobs"]["resolve-mode"]["steps"] if s.get("id") == "mode"
    )
    output = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env={"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(output),
             "EVENT_NAME": "schedule", "INPUT_MODE": "", "EVENT_SCHEDULE": "", **env},
        check=True,
    )
    return output.read_text().strip()


def test_each_cron_maps_to_its_mode_regardless_of_start_time(tmp_path):
    # PyYAML parses the bare key "on" as True.
    crons = [entry["cron"] for entry in _DATA[True]["schedule"]]
    modes = {}
    for index, cron in enumerate(crons):
        run_dir = tmp_path / str(index)
        run_dir.mkdir()
        modes[cron] = _resolve(run_dir, EVENT_SCHEDULE=cron)
    assert modes == {"0 6 * * *": "mode=daily", "0 7 * * 1": "mode=weekly"}


def test_manual_mode_is_respected(tmp_path):
    assert _resolve(
        tmp_path, EVENT_NAME="workflow_dispatch", INPUT_MODE="redash"
    ) == "mode=redash"
