"""What a checkout holds that no commit does (design 12-01, D5): a test that may have used files git does not track
proves no commit; a run registration lists them; a test job in a checkout checks for them like one in a task worktree."""

from __future__ import annotations

import json

import flow
from conftest import git
from flow import ok

from smooth_research import compute, gitops, tasks

C = "coordinator"
R = "researcher-T-0001"


def test_the_source_state_of_a_checkout_says_head_tracked_changes_and_untracked_files(project):
    root = project.project.root
    head = git(root, "rev-parse", "HEAD")
    clean = gitops.source_state(root, head)
    assert clean.clean and clean.head == head and clean.dirty == [] and clean.untracked == []
    (root / "new.py").write_text("x\n")
    (root / "ignored.log").write_text("x\n")
    (root / ".gitignore").write_text("*.log\n")
    git(root, "add", ".gitignore")
    git(root, "commit", "-qm", "ignore logs")
    state = gitops.source_state(root, head)
    assert not state.at_commit and not state.clean  # HEAD moved on from the commit asked about
    assert state.untracked == ["new.py"]  # ignored files are not listed, tracked ones are not untracked
    (root / "plan.md").write_text("changed\n")
    assert gitops.source_state(root).dirty == ["plan.md"] and not gitops.source_state(root).clean
    assert gitops.untracked_text(["a", "b", "c", "d", "e", "f"]) == "a, b, c, d, e … (6 files)"


def test_a_test_that_uses_an_untracked_file_counts_for_no_commit_and_no_public_prep_is_accepted_on_it(project, rl):
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", "sh check.sh",
          who=C))
    ok(rl("task", "release", "T-0001", who=C))
    wt = flow.worktree(project, "T-0001")
    (wt / "f.txt").write_text("x")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "work")
    (wt / "check.sh").write_text("exit 0\n")  # the done check uses it; nobody committed it
    out = ok(rl("task", "test", "T-0001", who=R))
    assert "files git does not track were there (check.sh)" in out and "counts for no commit" in out
    assert "has to be committed" in out and "only files the run produces" in out
    head = flow.head(project, "T-0001")
    with project.read() as tx:
        t = tx.require("T-0001")
        assert t["tests"][-1]["outcome"] == "pass"  # what the command did, as it was
        assert t["tests"][-1]["source_check"] == "mismatch: untracked files: check.sh"
        assert tasks.test_state(tx, project.project, t, head).outcome == "none"  # and it proves nothing
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "made", "--limitations", "none", who=R))
    assert "not accepted on delivery" in out
    with project.read() as tx:
        t = tx.require("T-0001")
        assert t["state"] == "delivered" and any(f["code"] == "done-check" for f in t.get("flags") or [])
    # committed, and tested again: it counts, and the delivery that replaces the first is accepted on it
    git(wt, "add", "check.sh")
    git(wt, "commit", "-qm", "the check")
    ok(rl("task", "test", "T-0001", who=R))
    with project.read() as tx:
        assert tasks.test_state(tx, project.project, tx.require("T-0001"), flow.head(project, "T-0001")).outcome == "pass"
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "made", "--limitations", "none", who=R))
    assert "accepted and merged" in out
    with project.read() as tx:
        assert tx.require("T-0001")["state"] == "accepted"


def test_a_file_the_run_made_and_git_ignores_does_not_spoil_a_test(project, rl):
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check",
          "echo out > run.log && true", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    wt = flow.worktree(project, "T-0001")
    (wt / ".gitignore").write_text("*.log\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "ignore the logs")
    out = ok(rl("task", "test", "T-0001", who=R))
    assert "do not track" not in out and "counts for no commit" not in out
    with project.read() as tx:
        t = tx.require("T-0001")
        assert tasks.test_state(tx, project.project, t, flow.head(project, "T-0001")).outcome == "pass"


def test_a_run_registration_lists_the_files_it_may_use_that_no_commit_holds(project, rl):
    flow.dispatched(project, rl)
    wt = flow.worktree(project, "T-0002")
    (wt / "scratch.txt").write_text("x\n")
    out = ok(rl("run", "register", "--task", "T-0002", "--request-id", "r-1", "--arm", "single", "--seed", 0,
                "--config", json.dumps({"k": 1}), "--minutes", 1, who="researcher-T-0002"))
    assert "files git does not track in T-0002's worktree (scratch.txt)" in out and "commit them first" in out
    (wt / "src" / "avg" / "sim.py").write_text((wt / "src" / "avg" / "sim.py").read_text() + "\n# edit\n")
    code, _, err = rl("run", "register", "--task", "T-0002", "--request-id", "r-2", "--arm", "single", "--seed", 1,
                      "--config", json.dumps({"k": 1}), "--minutes", 1, who="researcher-T-0002")
    assert code == 1 and "uncommitted changes" in err  # tracked changes are still refused, as before


def test_a_test_job_in_a_checkout_checks_for_untracked_files_and_an_experiment_run_does_not(project):
    res = compute.resource(project.project, None)
    where = {"layout": "checkout", "checkout": "/c", "project": "/c", "run_dir": "/c/run"}
    sha = "a" * 40
    test_job = compute.job_wrapper(res, "ATT-1", where, sha, None, "local-shell", tests=True)
    experiment = compute.job_wrapper(res, "ATT-1", where, sha, None, "local-shell")
    assert "untracked=\n" in test_job and "or files git does not track" in test_job
    assert "untracked=--untracked-files=no" in experiment and "to tracked files" in experiment


# -- D6: a test command that runs too long ----------------------------------------------------------------------


def test_a_test_command_that_runs_too_long_is_killed_with_everything_it_started_and_its_output_is_kept(project):
    import subprocess
    import time
    started = time.monotonic()
    ok_, detail = tasks.run_check(project, "T-0001", "echo before; sleep 7731 & sleep 7731", cwd=project.project.root,
                                  timeout=1)
    assert not ok_ and "timed out after 1 second; its processes were killed" in detail and "before" in detail
    assert time.monotonic() - started < 15
    time.sleep(0.2)
    left = subprocess.run(["pgrep", "-f", "sleep 7731"], capture_output=True, text=True).stdout.split()
    assert left == []  # the background sleep went with the shell
    ok_, detail = tasks.run_check(project, "T-0001", "echo fine; exit 0", cwd=project.project.root)
    assert ok_ and detail == "fine"
    ok_, detail = tasks.run_check(project, "T-0001", "echo bad; exit 3", cwd=project.project.root)
    assert not ok_ and detail == "bad"


# -- E6: a run on this machine's resource is checked like one without a resource ---------------------------------


def test_a_run_on_a_resource_of_this_machine_with_a_commit_is_checked_for_changed_files_too(project, rl):
    import yaml
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "here", "resources": {"here": {"kind": "local"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    flow.dispatched(project, rl)
    wt = flow.worktree(project, "T-0002")
    head = flow.head(project, "T-0002")
    (wt / "src" / "avg" / "sim.py").write_text((wt / "src" / "avg" / "sim.py").read_text() + "\n# edit\n")
    (wt / "scratch.txt").write_text("x\n")
    args = ("run", "register", "--task", "T-0002", "--arm", "single", "--seed", 0, "--config", json.dumps({"k": 1}),
            "--minutes", 1, "--resource", "here", "--commit", head)
    code, _, err = rl(*args, "--request-id", "r-1", who="researcher-T-0002")
    assert code == 1 and "uncommitted changes" in err  # the registration used to pass: --commit skipped the check
    git(wt, "checkout", "--", "src/avg/sim.py")
    out = ok(rl(*args, "--request-id", "r-2", who="researcher-T-0002"))
    assert "files git does not track" in out and "scratch.txt" in out
