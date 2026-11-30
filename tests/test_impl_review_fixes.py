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
    for unclear in (b"\xff\xfe", b"", b"mismatch: ", b"o"):  # cut off or unreadable: says nothing yet
        (tmp_path / "source_check.end").write_bytes(unclear)
        assert source_check(att) == "unverified"
    (tmp_path / "source_check.end").write_text("ok\n")
    assert source_check(att) == "ok"


def test_the_stop_hook_does_not_block_when_it_cannot_note_the_handover(monkeypatch):
    monkeypatch.setattr(hooks, "_untold", lambda event, **k: (object(), {"id": "SE-1"}, ["item"]))
    monkeypatch.setattr(sessions, "mark_told", lambda *a, **k: False)
    assert hooks.stop("claude", json.dumps({"cwd": "."})) == {}


def test_a_corrected_end_is_a_new_item_for_a_session_told_of_the_first(project, rl, tmp_path):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", "--record-id", "end-1",
          who=R))
    [first] = [i for i in flow.items(project, R) if i.type == "job-ended"]
    with project.write() as tx:  # the session was told of it, and nobody handled it
        tx.create("Session", {"id": tx.next_id("Session"), "name": R, "role": "researcher", "subject": "T-0002",
                              "host": "claude", "entry": "claude:x", "status": "open", "cwd": "."})
    with project.read() as tx:
        s = sessions.open_record(tx, R)
    assert sessions.mark_told(project, s["id"], [first], "test")
    fix = tmp_path / "fix.json"
    fix.write_text(json.dumps({"attempt_id": a, "execution_state": "running", "correction_of": "end-1",
                               "note": "the scheduler shows it running"}))
    ok(rl("run", "record", "--observation", f"@{fix}", who=R))
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    [second] = [i for i in flow.items(project, R) if i.type == "job-ended"]
    assert second.key() != first.key()
    with project.read() as tx:
        s = sessions.open_record(tx, R)
        untold = sessions.untold(tx, project.project.config, R, s, True)
    assert second.key() in [i.key() for i in untold]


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


# -- round 2 (09ce523) ---------------------------------------------------------------------------------------------

def test_a_resource_moved_to_another_server_keeps_the_recorded_one_and_its_git_remote(project, rl, tmp_path):
    flow.dispatched(project, rl)
    path = project.project.root / "smooth-research.yaml"

    def place(connect: str) -> None:
        config = yaml.safe_load(path.read_text())
        config["compute"] = {"default": "box", "resources": {"box": {
            "kind": "remote", "connect": connect, "host": "login", "jobs": "shell", "code": "git",
            "git_remote": "jobsrepo", "workspace": str(tmp_path / "ws")}}}
        path.write_text(yaml.safe_dump(config, sort_keys=False))
    place("pi-env-mcp:cluster-a")
    a = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "a", "--trial",
                         "--resource", "box", "--minutes", "5", who=R)))["attempt"]
    with project.read() as tx:
        assert tx.require(a, "Attempt")["resource"]["git_remote"] == "jobsrepo"
    place("pi-env-mcp:cluster-b")
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "names another place" in text and "cluster-a" in text and "cluster-b" not in text


def test_an_accepted_merge_whose_only_pass_loses_its_credit_is_owed_a_check(project, rl, tmp_path):
    from test_accept_merge import S as SCI
    from test_accept_merge import prep
    prep(project, rl)
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "shared", "tests": "job", "resources": {"shared": {
        "kind": "remote", "connect": "local", "jobs": "mcp:pbs", "workspace": str(tmp_path / "ws")}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    a = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "t", "--purpose",
                         "design-test", "--resource", "shared", "--minutes", "5", who=R)))["attempt"]
    with project.read() as tx:
        run_dir = Path(tx.require(a, "Attempt")["resource"]["run_dir"])
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", a, who=R))  # unverified: counts for now
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    ok(rl("task", "accept", "T-0002", who=SCI))
    assert "merge-check" not in flow.types(project, SCI)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.start").write_text("mismatch: HEAD is abc\n")
    out = ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", a, who=R))
    assert "no result counts" in out
    assert "merge-check" in flow.types(project, SCI)


def test_a_local_shell_job_starts_in_the_checkout_and_writes_its_end_there(project, rl, tmp_path):
    import subprocess
    flow.dispatched(project, rl)
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "here", "resources": {"here": {"kind": "local", "jobs": "shell"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    c = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "c", "--trial",
                         "--resource", "here", "--minutes", "5", who=R)))["attempt"]
    text = ok(rl("compute", "steps", "--attempt", c, who=R))
    body = text.split("even if no one watches:\n", 1)[1].split("<your program>", 1)[0]
    script = "\n".join(x[3:] for x in body.splitlines()) + "\npwd > where; cd /\n"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    done = subprocess.run(["sh", "-s"], input=script, text=True, capture_output=True, cwd=elsewhere,
                          env={"PATH": "/usr/bin:/bin"})
    assert done.returncode == 0, done.stderr
    assert "not recorded: rl run record --observation" in done.stderr  # no rl here: it says how
    run_dir = project.project.root / "research" / "artifacts" / c
    assert (run_dir / "end.observation.json").is_file() and not (elsewhere / "research").exists()
    assert not (elsewhere / "where").exists()


def test_old_negative_git_facts_on_disk_are_not_believed(project):
    from smooth_research import gitops
    from conftest import git
    head = git(project.project.root, "rev-parse", "HEAD")
    first = git(project.project.root, "rev-list", "--max-parents=0", "HEAD")
    (project.project.state_dir / "git-facts.json").write_text(json.dumps({f"contains {head} {first}": False}))
    gitops._known.clear()
    gitops._answered.clear()
    assert gitops.contains(project.project, first, head) is True


def test_a_recovered_banner_is_remembered_across_a_working_interval(monkeypatch):
    rec = {"_recovered": {"S": {"text": "limit", "at": "2026-11-30T06:00:00+00:00"}}}
    monkeypatch.setattr(usage, "reading", lambda host: {"at": "2026-11-30T07:00:00+00:00",
                                                        "windows": [{"name": "5h", "used": 5.0}]})
    assert not observe._exhausted_since("claude", rec["_recovered"]["S"]["at"])
    monkeypatch.setattr(usage, "reading", lambda host: {"at": "2026-11-30T07:00:00+00:00",
                                                        "windows": [{"name": "5h", "used": 100.0}]})
    assert observe._exhausted_since("claude", rec["_recovered"]["S"]["at"])


def test_the_stop_hook_gives_up_within_its_budget_while_the_store_is_held(project, rl, monkeypatch):
    import fcntl
    import os
    import time
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    with project.write() as tx:
        tx.create("Session", {"id": tx.next_id("Session"), "name": R, "role": "researcher", "subject": "T-0002",
                              "host": "claude", "entry": "claude:x", "status": "open", "cwd": "."})
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", R)
    monkeypatch.setattr(hooks, "HOOK_BUDGET_S", 0.5)
    fd = os.open(project.project.lock_path, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)  # another writer holds the store
    try:
        began = time.monotonic()
        said = hooks.stop("claude", json.dumps({"cwd": str(project.project.root), "stop_hook_active": False}))
        assert said == {} and time.monotonic() - began < 5
    finally:
        os.close(fd)
    assert hooks.stop("claude", json.dumps({"cwd": str(project.project.root)})).get("decision") == "block"


def test_a_session_bound_again_while_it_was_judged_gone_is_the_one_returned(project, rl, monkeypatch):
    from smooth_research import launch
    flow.dispatched(project, rl)
    with project.write() as tx:
        sid = tx.next_id("Session")
        tx.create("Session", {"id": sid, "name": R, "role": "researcher", "subject": "T-0002", "host": "claude",
                              "entry": "claude:x", "status": "open", "cwd": ".", "herdr_pane": "w1:p1",
                              "herdr_tab": "w1:t1"})

    def bound(store, s):
        return (s.get("herdr_pane"), {"agent_status": "idle"}) if s.get("herdr_pane") == "w1:p2" else (None, None)

    def rebind(store, name):  # another lookup binds it to its real pane just after this one missed it
        with store.write() as tx:
            tx.update(sid, {"herdr_pane": "w1:p2"})
        return None
    monkeypatch.setattr(launch, "bound", bound)
    monkeypatch.setattr(sessions, "rebind", rebind)
    s, pane, info = sessions.live(project, R)
    assert pane == "w1:p2" and s["status"] == "open"
    with project.read() as tx:
        assert tx.require(sid, "Session")["status"] == "open"
