"""Regressions for the implementation review of 010-012 at aa9f534 (design 2026-11-30 bugfix 010-012, 10.4)."""

from __future__ import annotations

import json
from pathlib import Path

import flow
import yaml
from flow import ok

from smooth_research import hooks, observe, sessions, usage
from smooth_research.tasks import source_check
from test_attempt_clock import R, register


def test_a_known_mismatch_decides_even_when_the_other_check_is_missing_or_unreadable(tmp_path):
    att = {"resource": {"layout": "task-worktree", "run_dir": str(tmp_path)}}
    (tmp_path / "source_check.start").write_text("mismatch: HEAD is abc\n")
    assert source_check(att) == "mismatch: HEAD is abc"
    (tmp_path / "source_check.start").write_text("ok\n")
    assert source_check(att) == "unverified"
    (tmp_path / "source_check.end").write_bytes(b"\xff\xfe")
    assert source_check(att).startswith("mismatch")
    (tmp_path / "source_check.end").write_text("ok\n")
    assert source_check(att) == "ok"


def test_the_stop_hook_does_not_block_when_it_cannot_note_the_handover(monkeypatch):
    monkeypatch.setattr(hooks, "_untold", lambda event: (object(), {"id": "SE-1"}, ["item"]))
    monkeypatch.setattr(sessions, "mark_told", lambda *a, **k: False)
    assert hooks.stop("claude", json.dumps({"cwd": "."})) == {}


def test_a_corrected_end_is_a_new_item_for_a_session_told_of_the_first(project, rl, tmp_path):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", "--record-id", "end-1",
          who=R))
    [first] = [i.key for i in flow.items(project, R) if i.type == "job-ended"]
    ok(rl("run", "handled", a, "--note", "nothing to import", who=R))
    fix = tmp_path / "fix.json"
    fix.write_text(json.dumps({"attempt_id": a, "execution_state": "running", "correction_of": "end-1",
                               "note": "the scheduler shows it running"}))
    ok(rl("run", "record", "--observation", f"@{fix}", who=R))
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    [second] = [i.key for i in flow.items(project, R) if i.type == "job-ended"]
    assert second != first


def test_room_again_needs_every_window_of_the_new_reading(monkeypatch):
    rec = {"zero": ["5h"], "seen_since": "2026-11-30T00:00:00+00:00"}
    reading = {"at": "2026-11-30T06:00:00+00:00", "windows": [{"name": "5h", "used": 2.0},
                                                               {"name": "week", "used": 100.0}]}
    monkeypatch.setattr(usage, "reading", lambda host: reading)
    assert not observe._room_again("claude", rec)
    reading["windows"][1]["used"] = 50.0
    assert observe._room_again("claude", rec)


def test_a_reconfigured_resource_keeps_the_recorded_place_of_its_attempts(project, rl, tmp_path):
    flow.dispatched(project, rl)
    path = project.project.root / "smooth-research.yaml"

    def place(host: str, ws: str) -> None:
        config = yaml.safe_load(path.read_text())
        config["compute"] = {"default": "box", "resources": {"box": {
            "kind": "remote", "connect": "ssh", "host": host, "jobs": "shell", "code": "archive", "workspace": ws}}}
        path.write_text(yaml.safe_dump(config, sort_keys=False))
    place("oldbox", str(tmp_path / "old"))
    a = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "a", "--trial",
                         "--resource", "box", "--minutes", "5", who=R)))["attempt"]
    place("newbox", str(tmp_path / "new"))
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "names another place" in text and "oldbox" in text and "newbox" not in text
    assert str(tmp_path / "new") not in text


def test_an_accepted_hypothesis_tasks_worktree_is_reported_too(project, rl):
    flow.concluded(project, rl)
    ok(rl("task", "accept", "T-0001", who="coordinator"))
    assert Path(flow.worktree(project, "T-0001")).exists()
    subjects = [i.subject for i in flow.items(project, "coordinator", reports=True) if i.type == "cleanup-worktree"]
    assert "T-0001" in subjects
