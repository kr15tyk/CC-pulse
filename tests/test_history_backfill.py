"""History recovery against synthetic rotated files, without commits or delivery."""
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest


@pytest.fixture
def history(tmp_path, monkeypatch):
    store = tmp_path / "store"
    (store / ".git").mkdir(parents=True)
    monkeypatch.setenv("CC_SNAPSHOT_DIR", str(store))
    monkeypatch.setenv("CC_DIFF_DIR", str(store / "diffs"))
    monkeypatch.setenv("CC_DRY_RUN", "true")
    # Several other test modules stub configuration during discovery.
    with patch.dict(sys.modules):
        for name in ("config", "source_health", "pulse_events"):
            sys.modules.pop(name, None)
        import pulse_events
        yield pulse_events, store


@pytest.mark.parametrize("directory", ["diffs", "snapshots/diffs"])
def test_rotated_identical_diffs_recover_changes_and_quiet_days(history, directory, tmp_path, monkeypatch):
    pe, store = history
    change = {"niap": {"news": {"added": [{"id": "1", "title": "Notice"}]}}}
    for tree, start in (("old", 1), ("new", 3)):
        pe.save(tmp_path / tree / directory / f"2026-01-0{start}_diff.json", change)
        pe.save(tmp_path / tree / directory / f"2026-01-0{start+1}_diff.json", {})

    # Run Git's actual rename detection on two file trees. Only the log
    # headers and blob lookup are simulated, so no repository is modified.
    def added(*options):
        result = subprocess.run(["git", "diff", "--no-index", "--find-renames", *options, "old", "new"],
                                cwd=tmp_path, capture_output=True, text=True)
        assert result.returncode in (0, 1), result.stderr
        return [str(Path(line).relative_to("new")) for line in result.stdout.splitlines()]

    assert not added("--name-only", "--diff-filter=AM")
    revisions = {"a" * 40: "old", "b" * 40: "new"}

    def git(root, action, *args):
        assert root == store
        if action == "show":
            rev, path = args[0].split(":")
            return (tmp_path / revisions[rev] / path).read_bytes()
        assert action == "log"
        if "*.json" in args:  # No manual NATO records.
            return b""
        assert f"{directory}/*_diff.json" in args
        options = [opt for opt in args if opt.startswith(("--diff-filter=", "--name-only", "--no-renames"))]
        original = sorted(str(p.relative_to(tmp_path / "old")) for p in (tmp_path / "old").rglob("*.json"))
        return "\n".join(["b" * 40, *added(*options), "a" * 40, *original]).encode()

    monkeypatch.setattr(pe, "_git", git)
    view = pe.view({}, "2026-01-05", persist=True)
    assert view["gaps"] == ["2026-01-05"]  # The truly missing comparison stays missing.
    assert [event["date"] for event in view["events"]] == ["2026-01-03", "2026-01-01"]
    assert pe.read(store / "events/2026-01-04.json") == []
    assert pe.read(store / "events/backfill.json") == {"version": 2, "through": "2026-01-05"}


@pytest.mark.parametrize("version", [None, 1])
def test_migration_fills_only_holes_once_without_enrichment_or_delivery(history, monkeypatch, version):
    pe, store = history
    marker = store / "events/backfill.json"
    old = {"through": "2026-01-03"}
    if version:
        old["version"] = version
    pe.save(marker, old)
    pe.save(store / "events/2026-01-01.json", [{"id": "original"}])
    pe.save(store / "events/2026-01-02.json", [])
    pe.save(store / "manual/2026-01-02-42.json", {"issue": "42", "events": [{"id": "manual"}]})
    pe.save(store / "delivery/2026-01-02-daily.json", {"completed": True})
    pe.save(store / "diffs/2026-01-04_diff.json", {})
    pe.save(store / "2026-01-04.json", {})
    before = {p: p.read_bytes() for p in store.rglob("*.json")}

    def git(root, action, *args):
        if action == "log":
            assert "--no-renames" in args and "*.json" not in args
            return ("c" * 40 + "\n" + "\n".join(f"diffs/2026-01-0{i}_diff.json" for i in range(1, 6))).encode()
        assert action == "show" and args == ("c" * 40 + ":diffs/2026-01-03_diff.json",)
        return b"{}"

    monkeypatch.setattr(pe, "_git", git)
    monkeypatch.setattr(pe, "_enrich_recent", lambda *args: pytest.fail("Repeated enrichment"))
    preview = pe.history("2026-01-04")
    assert {p: p.read_bytes() for p in store.rglob("*.json")} == before
    daily, manual = pe.history("2026-01-04", persist=True)
    assert (daily, manual) == preview
    assert daily == {"2026-01-01": [{"id": "original"}], "2026-01-02": [], "2026-01-03": [], "2026-01-04": []}
    assert manual == [{"id": "manual"}]
    assert pe.read(marker) == {"version": 2, "through": "2026-01-04"}
    assert all(p.read_bytes() == content for p, content in before.items() if p != marker)

    monkeypatch.setattr(pe, "_git", lambda *args: pytest.fail("Repeated Git recovery"))
    monkeypatch.setattr(pe, "save", lambda *args: pytest.fail("Repeated write"))
    assert pe.history("2026-01-04", persist=True) == preview


@pytest.mark.parametrize("raw", ["{", "null", '{"version":"old","through":null}'])
def test_unreadable_marker_allows_one_repair_without_losing_saved_data(history, monkeypatch, raw):
    pe, store = history
    marker = store / "events/backfill.json"
    pe.save(store / "events/2026-01-01.json", [{"id": "existing"}])
    marker.write_text(raw)
    monkeypatch.setattr(pe, "_git", lambda *args: b"")
    assert pe.history("2026-01-02", persist=True) == ({"2026-01-01": [{"id": "existing"}]}, [])
    assert pe.read(marker) == {"version": 2, "through": "2026-01-02"}


def test_incomplete_retry_does_not_advance_the_marker(history, monkeypatch):
    pe, store = history
    marker = store / "events/backfill.json"
    original = {"through": "2026-01-03"}
    pe.save(marker, original)
    monkeypatch.setattr(pe, "_git", lambda *args: b"")
    pe.history("2026-01-02", persist=True)
    assert pe.read(marker) == original

    def interrupted(*args):
        raise subprocess.CalledProcessError(1, "git log")

    monkeypatch.setattr(pe, "_git", interrupted)
    with pytest.raises(subprocess.CalledProcessError):
        pe.history("2026-01-04", persist=True)
    assert pe.read(marker) == original
