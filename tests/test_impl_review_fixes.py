"""Regressions for the implementation review of 010-012 at aa9f534 (design 2026-11-30 bugfix 010-012, 10.4)."""

from __future__ import annotations

import json
from pathlib import Path

import flow
import yaml
from flow import ok

from smooth_research import compute, hooks, observe, sessions, usage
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
    [item] = [i for i in flow.items(project, SCI) if i.type == "merge-check"]
    assert item.key().endswith(f"@{a}")  # due again because of that withdrawal: news even to one told before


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
    run_dir = project.project.root / "research" / "artifacts" / c

    def run() -> subprocess.CompletedProcess:
        return subprocess.run(["sh", "-s"], input=script, text=True, capture_output=True, cwd=elsewhere,
                              env={"PATH": "/usr/bin:/bin"})
    refused = run()  # the checkout is not at the commit the attempt was registered for: not run, and said so
    assert refused.returncode == 1 and "not run" in refused.stderr
    assert json.loads((run_dir / "end.observation.json").read_text())["outcome"] == "failed"
    from conftest import git
    with project.read() as tx:
        sha = tx.require(tx.require(c, "Attempt")["run_id"], "Run")["code_commit"]
    git(project.project.root, "checkout", "-q", "--detach", sha)
    done = run()
    assert done.returncode == 0, done.stderr
    # the checkout's smooth-research.yaml was changed above: run, but its source check says so and it never counts
    assert "counts for no commit" in done.stderr
    assert (run_dir / "source_check.start").read_text().startswith("mismatch: uncommitted changes")
    with project.read() as tx:
        from smooth_research.tasks import source_check
        assert source_check(tx.require(c, "Attempt"), project.project.root).startswith("mismatch")
    assert "not recorded: rl run record --observation" in done.stderr  # no rl here: it says how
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


# -- round 3 (39fbcbc) ---------------------------------------------------------------------------------------------

def _box(project, **res) -> None:
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "box", "resources": {"box": {
        "kind": "remote", "host": "login", "jobs": "shell", "workspace": "/ws", **res}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))


def _attempt(rl, rid: str) -> str:
    return json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", rid, "--trial",
                            "--resource", "box", "--minutes", "5", who=R)))["attempt"]


def test_the_default_mcp_server_is_a_place_like_any_other(project, rl):
    flow.dispatched(project, rl)
    _box(project, connect="pi-env-mcp", code="archive")
    a = _attempt(rl, "a")
    _box(project, connect="pi-env-mcp:pi-env-mcp", code="archive")  # the same place, spelt out
    assert "names another place" not in ok(rl("compute", "steps", "--attempt", a, who=R))
    _box(project, connect="pi-env-mcp:replacement", code="archive")
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "names another place" in text and "replacement" not in text


def test_a_changed_git_remote_keeps_the_recorded_one_and_no_credential_is_recorded(project, rl):
    flow.dispatched(project, rl)
    _box(project, connect="ssh", code="git", git_remote="jobsrepo",
         git_url="https://user:pw@example.invalid/r.git?access_token=SECRET#x")
    a = _attempt(rl, "a")
    with project.read() as tx:
        res = tx.require(a, "Attempt")["resource"]
    assert res["git_url"] == "https://example.invalid/r.git" and "SECRET" not in json.dumps(res)
    _box(project, connect="ssh", code="git", git_remote="other", git_url="https://example.invalid/other.git")
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "names another place" in text and "git push jobsrepo" in text and "other.git" not in text


def test_an_empty_reason_mismatch_is_not_a_conclusion():
    from smooth_research.tasks import conclusive, refuted
    assert refuted("mismatch: HEAD is abc") and not refuted("mismatch: ") and not refuted("mismatch:")
    assert conclusive("ok") and not conclusive("mismatch: ") and not conclusive("unverified")


def test_a_migration_with_an_observation_it_cannot_place_infers_no_start(tmp_path):
    import shutil
    from smooth_research import snapshot
    from smooth_research.project import find_project
    from smooth_research.store import Store
    from test_upgrade import FROZEN
    src = tmp_path / "schema-7"
    shutil.copytree(FROZEN / "schema-7", src)
    data = json.loads((src / "snapshot.json").read_text())
    nodes = data["nodes"]
    stamp = {"created_at": "2026-11-30T04:50:00+00:00", "updated_at": "2026-11-30T04:50:00+00:00"}
    for i, (oid, at, logged) in enumerate([("x" * 600 + "1", "10:01", False), ("x" * 600 + "2", "10:02", False),
                                           ("short", "10:03", True)]):
        nodes["Observation"].append({**stamp, "id": oid, "attempt_id": "ATT-0001-1", "source": "pbs",
                                     "observed_at": f"2026-11-30T{at}:00+00:00", "execution_state": "running",
                                     "outcome": "unknown", "received_at": "2026-11-30T10:05:00+00:00",
                                     "content_digest": str(i), "effect": "applied"})
        nodes["Event"].append({**stamp, "id": f"EVT-{70 + i:06d}", "seq": 70 + i, "type": "run.record",
                               "entity_id": "ATT-0001-1", "actor": R,
                               "summary": f"{oid} running/unknown -> applied"[:500]})
    (src / "snapshot.json").write_text(json.dumps(data))
    assert snapshot.restore(str(src), str(tmp_path / "project"))["problems"] == []
    with Store(find_project(str(tmp_path / "project")), "test").read() as tx:
        assert not tx.require("ATT-0001-1", "Attempt").get("started_at")


def test_work_seen_first_ends_an_episode_and_its_banner_is_no_new_one(project, rl, monkeypatch):
    from smooth_research import herdr, launch
    flow.approved(project, rl)
    s = {"id": "SE-0009", "name": "scientist-H1", "host": "claude", "status": "open", "herdr_pane": "w1:p1"}
    state = {"scientist-H1": {"host": "claude", "excerpt": "You've hit your session limit", "zero": [],
                              "seen_since": "2026-11-30T00:00:00+00:00"}}
    recovered: dict = {}
    monkeypatch.setattr(launch, "bound", lambda store, rec: ("w1:p1", {"agent_status": "working"}))
    assert "working again" in observe._limit_one(project, s, state, recovered, [])
    monkeypatch.setattr(launch, "bound", lambda store, rec: ("w1:p1", {"agent_status": "idle"}))
    monkeypatch.setattr(herdr, "read", lambda pane: "You've hit your session limit")
    monkeypatch.setattr(launch, "limited", lambda host, screen: "You've hit your session limit")
    assert observe._limit_one(project, s, state, recovered, []) is None and "scientist-H1" not in state


# -- new series, round 1 (8cffe0f) ---------------------------------------------------------------------------------

def test_the_wrapper_records_as_no_session_and_batched_ends_tell_their_submitters(project, rl, tmp_path):
    from smooth_research import compute
    assert "env -u SMOOTH_RESEARCH_SESSION" in compute.end_wrapper("ATT-1", "/r", "pbs", "/p")
    flow.dispatched(project, rl)
    a, b = register(rl, "a", 10), register(rl, "b", 10)
    f = tmp_path / "ends.json"
    f.write_text(json.dumps([{"attempt_id": x, "execution_state": "ended", "outcome": "success",
                              "record_id": f"end-{x}"} for x in (a, b)]))
    out = json.loads(ok(rl("--json", "run", "record", "--observation", f"@{f}", who="coordinator")))
    assert out["wake"] == [R]


def test_no_credential_of_a_git_url_reaches_records_or_steps(project, rl):
    flow.dispatched(project, rl)
    _box(project, connect="ssh", code="git", git_url="HTTPS://u:SECRET1@example.invalid/r.git?t=SECRET2")
    a = _attempt(rl, "a")
    with project.read() as tx:
        assert "SECRET" not in json.dumps(tx.require(a, "Attempt")["resource"])
    for text in (ok(rl("compute", who=R)), ok(rl("compute", "steps", "--attempt", a, who=R))):
        assert "SECRET" not in text


def test_the_url_of_the_git_remote_at_registration_is_the_one_kept(project, rl, tmp_path):
    from conftest import git
    flow.dispatched(project, rl)
    root = project.project.root
    git(root, "remote", "add", "jobsrepo", str(tmp_path / "A.git"))
    _box(project, connect="ssh", code="git", git_remote="jobsrepo")
    a = _attempt(rl, "a")
    git(root, "remote", "set-url", "jobsrepo", str(tmp_path / "B.git"))
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "names another place" in text and "A.git" in text and "B.git" not in text


def test_a_url_that_does_not_parse_does_not_undo_a_disposal(project, rl):
    flow.dispatched(project, rl)
    _box(project, connect="ssh", code="git", git_url="https://example.invalid/r.git")
    a = _attempt(rl, "a")
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    _box(project, connect="ssh", code="git", git_url="https://[broken/r.git")
    ok(rl("run", "handled", a, "--note", "done", who=R))
    with project.read() as tx:
        assert tx.require(a, "Attempt").get("disposed_of")


def test_an_episode_seen_before_any_reading_learns_its_windows_later(project, monkeypatch):
    from smooth_research import herdr, launch
    s = {"id": "SE-0009", "name": "scientist-H1", "host": "claude", "status": "open", "herdr_pane": "w1:p1"}
    state = {"scientist-H1": {"host": "claude", "excerpt": "limit", "zero": [], "resets_at": None,
                              "seen_since": "2026-11-30T00:00:00+00:00"}}
    monkeypatch.setattr(launch, "bound", lambda store, rec: ("w1:p1", {"agent_status": "idle"}))
    monkeypatch.setattr(herdr, "read", lambda pane: "limit")
    monkeypatch.setattr(launch, "limited", lambda host, screen: "limit")
    monkeypatch.setattr(usage, "reading", lambda host: {"at": "2026-11-30T01:00:00+00:00", "windows": [
        {"name": "5h", "used": 100.0, "resets_at": 5.0}]})
    observe._limit_one(project, s, state, {}, [])
    assert state["scientist-H1"]["zero"] == ["5h"] and state["scientist-H1"]["resets_at"] == 5.0


# -- new series, round 2 (1eb8370) ---------------------------------------------------------------------------------

def test_a_result_whose_run_ran_other_code_is_kept_but_not_usable(project, rl):
    import subprocess
    flow.dispatched(project, rl)
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "r", "--arm", "mean3",
                           "--seed", "0", "--config", json.dumps({"k": 3}), "--minutes", "1", who=R)))["attempt"]
    run_dir = project.project.root / "research" / "artifacts" / att  # placed on no resource: the wrapper's files
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.start").write_text("mismatch: uncommitted changes\n")
    wt = flow.worktree(project, "T-0002")
    out_file = wt / "research" / "work" / "T-0002" / "mean3-0.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["python3", "sim.py", "--arm", "mean3", "--seed", "0", "--out", str(out_file)],
                   cwd=wt / "src" / "avg", check=True)
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
    out = ok(rl("run", "import-result", "--attempt", att, "--request-id", "i", "--manifest", out_file.read_text(),
                who=R))
    assert "not usable as evidence" in out
    with project.read() as tx:
        [res] = tx.all("Result", attempt_id=att)
        assert res["usable"] is False and [m["field"] for m in res["mismatches"]] == ["source"]


def test_a_remote_that_pushes_elsewhere_now_gets_the_recorded_push(project, rl, tmp_path):
    from conftest import git
    flow.dispatched(project, rl)
    root = project.project.root
    git(root, "remote", "add", "jobsrepo", str(tmp_path / "A.git"))
    _box(project, connect="ssh", code="git", git_remote="jobsrepo")
    a = _attempt(rl, "a")
    git(root, "remote", "set-url", "--push", "jobsrepo", str(tmp_path / "B.git"))
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "pushes elsewhere now" in text and f"git push {tmp_path / 'A.git'}" in text
    assert "B.git" not in text.split("pushes elsewhere now", 1)[1]


def test_credentials_in_ssh_and_odd_query_urls_never_print(project, rl):
    flow.dispatched(project, rl)
    for url in ("ssh://git:SECRET1@example.invalid/r.git", "https://example.invalid/r.git?a=b'c&token=SECRET2"):
        _box(project, connect="ssh", code="git", git_url=url)
        a = _attempt(rl, url[:5])
        for text in (ok(rl("compute", who=R)), ok(rl("compute", "steps", "--attempt", a, who=R))):
            assert "SECRET" not in text


def test_a_batch_that_fails_halfway_still_tells_of_the_ends_it_recorded(project, rl, tmp_path, monkeypatch):
    from smooth_research import cli
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    told: list = []
    monkeypatch.setattr(cli, "handoff", lambda store, args, result: told.append(result["wake"]) or ["sent"])
    f = tmp_path / "ends.json"
    f.write_text(json.dumps([{"attempt_id": a, "execution_state": "ended", "outcome": "success", "record_id": "e1"},
                             {"attempt_id": "ATT-9999-1", "execution_state": "ended", "outcome": "success"}]))
    code, out, err = rl("run", "record", "--observation", f"@{f}", who="coordinator")
    assert code != 0 and told == [[R]] and "notice: sent" in err


def test_a_later_reading_fills_a_reset_the_first_did_not_give(project, monkeypatch):
    from smooth_research import herdr, launch
    s = {"id": "SE-0009", "name": "scientist-H1", "host": "claude", "status": "open", "herdr_pane": "w1:p1"}
    state = {"scientist-H1": {"host": "claude", "excerpt": "limit", "zero": ["5h"], "resets_at": None,
                              "seen_since": "2026-11-30T00:00:00+00:00"}}
    monkeypatch.setattr(launch, "bound", lambda store, rec: ("w1:p1", {"agent_status": "idle"}))
    monkeypatch.setattr(herdr, "read", lambda pane: "limit")
    monkeypatch.setattr(launch, "limited", lambda host, screen: "limit")
    monkeypatch.setattr(usage, "reading", lambda host: {"at": "2026-11-30T01:00:00+00:00", "windows": [
        {"name": "5h", "used": 100.0, "resets_at": 7.0}]})
    observe._limit_one(project, s, state, {}, [])
    assert state["scientist-H1"]["resets_at"] == 7.0


# -- series 3 (bca485d): the three consolidations ------------------------------------------------------------------

def _evidence_attempt(project, rl, rid: str, run: str | None = None) -> tuple[str, Path]:
    import subprocess
    args = ["--arm", "mean3", "--seed", "0", "--config", json.dumps({"k": 3})] + (["--run", run] if run else [])
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", rid, *args,
                           "--minutes", "1", who=R)))["attempt"]
    wt = flow.worktree(project, "T-0002")
    out_file = wt / "research" / "work" / "T-0002" / f"{rid}.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["python3", "sim.py", "--arm", "mean3", "--seed", "0", "--out", str(out_file)],
                   cwd=wt / "src" / "avg", check=True)
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
    return att, out_file


def test_a_mismatch_learnt_after_the_import_takes_the_result_out_and_spares_a_clean_retry(project, rl):
    flow.dispatched(project, rl)
    a, manifest = _evidence_attempt(project, rl, "r1")
    ok(rl("run", "import-result", "--attempt", a, "--request-id", "i1", "--manifest", manifest.read_text(), who=R))
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.end").write_text("mismatch: uncommitted changes\n")  # learnt late
    out = ok(rl("run", "import-result", "--attempt", a, "--request-id", "i1", "--manifest", manifest.read_text(),
                who=R))
    assert "not usable as evidence" in out
    with project.read() as tx:
        [res] = tx.all("Result", attempt_id=a)
        run_id = tx.require(a, "Attempt")["run_id"]
        assert res["usable"] is False and not tx.require(run_id, "Run").get("deviates")
    b, manifest_b = _evidence_attempt(project, rl, "r2", run=run_id)  # a clean retry of the same run
    ok(rl("run", "import-result", "--attempt", b, "--request-id", "i2", "--manifest", manifest_b.read_text(), who=R))
    with project.read() as tx:
        [clean] = tx.all("Result", attempt_id=b)
        assert clean["usable"] is True


def test_a_mismatch_learnt_after_a_test_pass_was_recorded_takes_its_credit(project, rl):
    from smooth_research.tasks import _matching
    flow.dispatched(project, rl)
    a = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "t", "--purpose",
                         "design-test", "--minutes", "5", who=R)))["attempt"]
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", a, who=R))
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.start").write_text("mismatch: uncommitted changes\n")
    out = ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", a, who=R))
    assert "no longer counts" in out
    with project.read() as tx:
        t = tx.require("T-0002")
        assert not [x for x in _matching(tx, t) if x.get("attempt") == a]


def test_an_attempt_without_recorded_push_places_asks_to_check_them(project, rl, tmp_path):
    flow.dispatched(project, rl)
    _box(project, connect="ssh", code="git", git_remote="later", git_url=str(tmp_path / "A.git"))
    a = _attempt(rl, "a")  # the remote "later" does not exist yet: nothing to record about pushes
    from conftest import git
    git(project.project.root, "remote", "add", "later", str(tmp_path / "B.git"))
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "does not say where a push" in text and "git remote get-url --push later" in text


def test_a_failed_git_call_never_echoes_its_url(monkeypatch, tmp_path):
    import subprocess
    from smooth_research import compute
    secret = "https://example.invalid/r.git?a=b'c&token=SECRET"

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd=["git", "ls-remote", secret], timeout=1)
    monkeypatch.setattr(subprocess, "run", timeout)
    assert "SECRET" not in compute._call(tmp_path, "git", "ls-remote", secret)[1]
    assert "SECRET" not in compute._listed(tmp_path, secret, "refs/heads/")
    assert "SECRET" not in compute._said(f"fatal: '{secret}' does not appear to be a git repository", (secret,))


def test_a_batch_ended_by_a_malformed_entry_still_tells_of_its_recorded_ends(project, rl, tmp_path, monkeypatch):
    from smooth_research import cli
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    told: list = []
    monkeypatch.setattr(cli, "handoff", lambda store, args, result: told.append(result["wake"]) or ["sent"])
    f = tmp_path / "ends.json"
    f.write_text(json.dumps([{"attempt_id": a, "execution_state": "ended", "outcome": "success", "record_id": "e1"},
                             {"attempt_id": a, "execution_state": "running", "execution_ref": "job-1"}]))
    code, out, err = rl("run", "record", "--observation", f"@{f}", who="coordinator")
    assert code != 0 and "is a JSON object" in err and told == [[R]]


def test_every_window_seen_exhausted_must_have_room_again(project, monkeypatch):
    from smooth_research import herdr, launch
    s = {"id": "SE-0009", "name": "scientist-H1", "host": "claude", "status": "open", "herdr_pane": "w1:p1"}
    state = {"scientist-H1": {"host": "claude", "excerpt": "limit", "zero": ["5h"], "resets_at": 5.0,
                              "seen_since": "2026-11-30T00:00:00+00:00"}}
    monkeypatch.setattr(launch, "bound", lambda store, rec: ("w1:p1", {"agent_status": "idle"}))
    monkeypatch.setattr(herdr, "read", lambda pane: "limit")
    monkeypatch.setattr(launch, "limited", lambda host, screen: "limit")
    reading = {"at": "2026-11-30T01:00:00+00:00", "windows": [{"name": "5h", "used": 100.0, "resets_at": 5.0},
                                                               {"name": "week", "used": 100.0, "resets_at": 9e9}]}
    monkeypatch.setattr(usage, "reading", lambda host: reading)
    observe._limit_one(project, s, state, {}, [])
    assert state["scientist-H1"]["zero"] == ["5h", "week"] and state["scientist-H1"]["resets_at"] == 9e9
    reading.update(at="2026-11-30T09:00:00+00:00", windows=[{"name": "5h", "used": 1.0}])  # partial: week unknown
    observe._limit_one(project, s, state, {}, [])
    assert "scientist-H1" in state


def test_sync_says_where_its_push_went(project, rl, tmp_path):
    from conftest import git
    flow.dispatched(project, rl)
    root = project.project.root
    for name in ("A.git", "B.git"):
        git(tmp_path, "init", "-q", "--bare", str(tmp_path / name))
    git(root, "remote", "add", "jobsrepo", str(tmp_path / "A.git"))
    git(root, "remote", "set-url", "--push", "jobsrepo", str(tmp_path / "B.git"))
    _box(project, connect="ssh", code="git", git_remote="jobsrepo")
    out = json.loads(ok(rl("--json", "compute", "sync", who="coordinator")))
    assert [p["url"] for p in out["pushed"]] == [str(tmp_path / "B.git")]


# -- series 3 round 1 (b349e86) ------------------------------------------------------------------------------------

def _partial(manifest: Path) -> str:
    data = json.loads(manifest.read_text())
    data["status"] = "partial"
    return json.dumps(data)


def test_one_execution_has_one_source_assessment_for_all_its_results(project, rl):
    flow.dispatched(project, rl)
    a, manifest = _evidence_attempt(project, rl, "r1")
    ok(rl("run", "import-result", "--attempt", a, "--request-id", "p", "--manifest", _partial(manifest), who=R))
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.end").write_text("mismatch: uncommitted changes\n")
    ok(rl("run", "import-result", "--attempt", a, "--request-id", "c", "--manifest", manifest.read_text(), who=R))
    with project.read() as tx:
        assert [r["usable"] for r in tx.all("Result", attempt_id=a)] == [False, False]
    b, manifest_b = _evidence_attempt(project, rl, "r2")
    run_dir = project.project.root / "research" / "artifacts" / b
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.end").write_text("mismatch: uncommitted changes\n")
    ok(rl("run", "import-result", "--attempt", b, "--request-id", "p2", "--manifest", _partial(manifest_b), who=R))
    (run_dir / "source_check.end").unlink()  # the check file is gone: the recorded refutation still holds
    ok(rl("run", "import-result", "--attempt", b, "--request-id", "c2", "--manifest", manifest_b.read_text(), who=R))
    with project.read() as tx:
        assert [r["usable"] for r in tx.all("Result", attempt_id=b)] == [False, False]
    out = ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--attempts", b,
                who=R))
    assert "whose source check says mismatch" in out


def test_a_late_refutation_marks_what_rests_on_the_result_for_rechecking(project, rl):
    flow.delivered(project, rl)
    s = "scientist-H1"
    ok(rl("task", "accept", "T-0002", who=s))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=s))
    with project.read() as tx:
        res = next(r for r in tx.all("Result") if r["manifest"].get("arm") == "mean3")
        dec = next(d for d in tx.all("Decision") if d.get("kind") == "verdict")
    a = res["attempt_id"]
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.end").write_text("mismatch: uncommitted changes\n")
    out = ok(rl("run", "import-result", "--attempt", a, "--request-id", "i-mean3-0", "--manifest",
                json.dumps(res["manifest"]), who=R))
    assert "re-check" in out
    with project.read() as tx:
        assert tx.require(dec["id"]).get("needs_recheck") is True


def test_a_candidate_goes_through_sync_only_when_sync_pushes_where_the_attempt_does(project, rl, tmp_path):
    from conftest import git
    flow.dispatched(project, rl)
    root = project.project.root
    git(root, "remote", "add", "one", str(tmp_path / "A.git"))
    git(root, "remote", "add", "two", str(tmp_path / "B.git"))
    _box(project, connect="ssh", code="git", git_remote="one")
    a = _attempt(rl, "a")
    with project.read() as tx:
        rec = tx.require(a, "Attempt")["resource"]
    from smooth_research.project import find_project
    res = compute.resource(find_project(), "box")
    assert compute._sync_reaches(find_project(), res, rec)
    _box(project, connect="ssh", code="git", git_remote="two")  # the resource's remote is another one now
    assert not compute._sync_reaches(find_project(), res, rec)
    facts = {"branch": "sr-accept/T-0002", "commit": "c" * 40, "checkout": "/p", "sync_reaches": False}
    step = compute._push_step(facts, res)
    assert "rl compute sync" not in step and "--force-with-lease=refs/heads/sr-accept/T-0002:$old one" in step


def test_tracking_refs_of_another_repository_than_the_host_clones_do_not_skip_the_push():
    res = compute.Resource(name="box", kind="remote", host="h", jobs="shell", workspace="/ws", connect="ssh",
                           code="git", git_remote="jobsrepo")
    facts = {"branch": "main", "pushed": ["jobsrepo/main"], "checkout": "/p"}
    same = {"fetch_url": "/A.git", "url": "/A.git", "push_urls": ["/A.git"]}
    assert "Already on" in compute._push_step({**facts, **same}, res)
    assert "git push jobsrepo main" in compute._push_step({**facts, **same, "url": "/B.git"}, res)
    assert "git push jobsrepo main" in compute._push_step({**facts, **same, "push_urls": ["/B.git"]}, res)


def test_git_s_own_spelling_of_a_file_url_loses_its_query():
    url = "file:///srv/r.git?token=SECRET"
    assert "SECRET" not in compute._said("fatal: '/srv/r.git?token=SECRET' does not appear to be a git repository",
                                         (url,))


def test_a_push_to_two_places_that_reaches_one_is_recorded(project, rl, tmp_path):
    from conftest import git
    flow.dispatched(project, rl)
    root = project.project.root
    for name in ("A.git", "B.git"):
        git(tmp_path, "init", "-q", "--bare", str(tmp_path / name))
    git(root, "remote", "add", "jobsrepo", str(tmp_path / "A.git"))
    git(root, "remote", "set-url", "--add", "--push", "jobsrepo", str(tmp_path / "A.git"))
    branch = git(root, "symbolic-ref", "--short", "HEAD").strip()
    git(root, "push", "-q", str(tmp_path / "A.git"), branch)
    git(root, "remote", "set-url", "--add", "--push", "jobsrepo", str(tmp_path / "B.git"))
    _box(project, connect="ssh", code="git", git_remote="jobsrepo")
    out = ok(rl("compute", "sync", who="coordinator"))
    assert f"to jobsrepo ({tmp_path / 'B.git'})" in out
    with project.read() as tx:
        assert any(str(tmp_path / "B.git") in e["summary"] for e in tx.all("Event") if e["type"] == "compute.push")


def test_a_local_path_keeps_every_character_of_its_name():
    from smooth_research.util import repository_identity
    assert repository_identity("/srv/runs#v2") == "/srv/runs#v2"
    assert repository_identity("git@host:r.git?token=x") == "git@host:r.git"


# -- series 3 round 2 (11fd37e) ------------------------------------------------------------------------------------

def test_a_candidate_left_to_sync_is_synced_to_its_own_resource_and_leased_where_it_is_pushed():
    res = compute.Resource(name="box", kind="remote", host="h", jobs="shell", workspace="/ws", connect="ssh",
                           code="git", git_remote="jobsrepo")
    facts = {"branch": "sr-accept/T-0002", "commit": "c" * 40, "checkout": "/p", "sync_reaches": True}
    assert "rl compute sync box " in compute._push_step(facts, res)
    split = {**facts, "sync_reaches": False, "fetch_url": "/A.git", "push_urls": ["/B.git"]}
    step = compute._push_step(split, res)
    assert "git ls-remote /B.git" in step and "jobsrepo" not in step


def test_the_first_result_that_refutes_its_code_marks_what_rests_on_the_attempt(project, rl):
    flow.dispatched(project, rl)
    a, manifest = _evidence_attempt(project, rl, "r1")
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--attempts", a, who=R))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "on EV", "--based-on", "EV-0001",
          who="scientist-H1"))
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.end").write_text("mismatch: uncommitted changes\n")
    out = ok(rl("run", "import-result", "--attempt", a, "--request-id", "i", "--manifest", manifest.read_text(),
                who=R))
    assert "re-check" in out
    with project.read() as tx:
        assert [d for d in tx.all("Decision") if d.get("needs_recheck")]


def test_a_push_refused_at_one_mirror_still_records_the_other(project, rl, tmp_path):
    from conftest import git
    flow.dispatched(project, rl)
    root = project.project.root
    for name in ("A.git", "B.git"):
        git(tmp_path, "init", "-q", "--bare", str(tmp_path / name))
    branch = git(root, "symbolic-ref", "--short", "HEAD").strip()
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "B.git"), str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "elsewhere")
    git(other, "push", "-q", "origin", f"HEAD:{branch}")  # B has a branch of that name that is not ours
    git(root, "remote", "add", "jobsrepo", str(tmp_path / "A.git"))
    git(root, "remote", "set-url", "--add", "--push", "jobsrepo", str(tmp_path / "A.git"))
    git(root, "remote", "set-url", "--add", "--push", "jobsrepo", str(tmp_path / "B.git"))
    _box(project, connect="ssh", code="git", git_remote="jobsrepo")
    out = json.loads(ok(rl("--json", "compute", "sync", who="coordinator")))
    assert out["problems"] and [p["url"] for p in out["pushed"]] == [str(tmp_path / "A.git")]
    with project.read() as tx:
        assert any(str(tmp_path / "A.git") in e["summary"] for e in tx.all("Event") if e["type"] == "compute.push")


def test_git_s_decoded_spelling_of_a_query_is_left_out_too():
    url = "file:///srv/r.git?token=SE%20CRET"
    assert "CRET" not in compute._said("fatal: '/srv/r.git?token=SE CRET' does not appear to be a git repository",
                                       (url,))
