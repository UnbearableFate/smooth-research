"""What a checkout holds that no commit does (design 12-01, D5): a test that may have used files git does not track
proves no commit; a run registration lists them; a test job in a checkout checks for them like one in a task worktree."""

from __future__ import annotations

import json

import flow
import pytest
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


def test_a_run_registration_lists_the_files_it_may_use_that_no_commit_holds(project, rl, monkeypatch):
    flow.dispatched(project, rl)
    wt = flow.worktree(project, "T-0002")
    monkeypatch.chdir(wt)  # the researcher works in its worktree: the code a run on this machine runs is there
    (wt / "scratch.txt").write_text("x\n")
    out = ok(rl("run", "register", "--task", "T-0002", "--request-id", "r-1", "--arm", "single", "--seed", 0,
                "--config", json.dumps({"k": 1}), "--minutes", 1, who="researcher-T-0002"))
    assert "files git does not track in" in out and "scratch.txt" in out and "commit them first" in out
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
    assert "untracked=--untracked-files=all" in test_job and "or files git does not track" in test_job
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


def test_a_run_on_a_resource_of_this_machine_with_a_commit_is_checked_for_changed_files_too(project, rl, monkeypatch):
    import yaml
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "here", "resources": {"here": {"kind": "local"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    flow.dispatched(project, rl)
    wt = flow.worktree(project, "T-0002")
    monkeypatch.chdir(wt)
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


# -- review point 3 (first round): the whole checkout, a listing that fails, git's own display preference ---------------


def test_an_untracked_file_outside_the_project_directory_counts_for_a_test_run_in_it(tmp_path):
    repo = tmp_path / "repo"
    (repo / "a").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "a" / "p.py").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "c")
    (repo / "check.sh").write_text("exit 0\n")  # the project's test is `sh ../check.sh`
    (repo / "a" / "new.py").write_text("y\n")
    state = gitops.source_state(repo / "a")
    assert sorted(state.untracked) == ["../check.sh", "new.py"]  # the checkout's, named as the test sees them


def test_a_listing_that_fails_is_a_mismatch_not_an_empty_list(project, rl, monkeypatch):
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", "true", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    wt = flow.worktree(project, "T-0001")
    (wt / "f.txt").write_text("x")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "work")
    real = gitops.subprocess.run

    def listing_fails(args, *a, **k):
        if args[:2] == ["git", "ls-files"]:
            return gitops.subprocess.CompletedProcess(args, 128, "", "fatal: simulated")
        return real(args, *a, **k)
    monkeypatch.setattr(gitops.subprocess, "run", listing_fails)
    out = ok(rl("task", "test", "T-0001", who=R))
    assert "could not list the files it does not track" in out and "counts for no commit" in out
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "made", "--limitations", "none", who=R))
    assert "not accepted on delivery" in out  # what could not be seen proves nothing


def test_the_wrapper_of_a_test_job_sees_untracked_files_whatever_git_is_set_to_show(tmp_path):
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "p.py").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "c")
    git(repo, "config", "status.showUntrackedFiles", "no")  # a display preference of the repository's user
    (repo / "check.sh").write_text("exit 0\n")
    head = git(repo, "rev-parse", "HEAD")
    from smooth_research import compute
    from smooth_research.project import Resource
    res = Resource(name="here", kind="local")
    for tests, expected in ((True, "mismatch: uncommitted changes"), (False, "ok")):
        run_dir = repo / ("run-test" if tests else "run-experiment")
        where = {"layout": "checkout", "checkout": str(repo), "project": str(repo), "run_dir": str(run_dir)}
        script = compute.job_wrapper(res, "ATT-1", where, head, None, "local-shell", tests=tests)
        subprocess.run(["sh", "-c", script.replace("<your program>", "true")], cwd=repo, check=True,
                       capture_output=True)
        assert (run_dir / "source_check.start").read_text().strip() == expected, tests
        if tests:
            assert (run_dir / "source_check.end").read_text().strip() == expected


def test_a_test_command_is_ended_with_the_cli_that_a_ctrl_c_interrupts(project, tmp_path):
    import os
    import signal
    import subprocess
    import sys
    import time
    pidfile = tmp_path / "pid"
    code = ("import sys\n"
            "from smooth_research import tasks\n"
            "from smooth_research.project import find_project\n"
            "from smooth_research.store import Store\n"
            "root, pidfile = sys.argv[1:]\n"
            "tasks.run_check(Store(find_project(root), 'x'), 'T-0001', f'echo $$ > {pidfile}; sleep 300', cwd=root)\n")
    child = subprocess.Popen([sys.executable, "-c", code, str(project.project.root), str(pidfile)])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
        time.sleep(0.05)
    shell = int(pidfile.read_text())
    os.kill(shell, 0)  # the command is running
    child.send_signal(signal.SIGINT)  # Ctrl-C in the terminal: the CLI's process
    child.wait(timeout=30)
    time.sleep(0.3)
    try:
        os.kill(shell, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    assert child.returncode != 0 and not alive  # the CLI is gone, and the command it started with it


def add_submodule(root, source, name: str) -> None:
    """A repository whose only file is a README, added to the repository at root as the submodule `name`."""
    import os
    import subprocess
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    (source / "README").write_text("evaluation\n")
    git(source, "add", "-A")
    git(source, "commit", "-qm", "init")
    subprocess.run(["git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), name], cwd=root,
                   check=True, capture_output=True, env={**os.environ})
    git(root, "commit", "-qm", f"the {name} submodule")


def init_submodules(worktree) -> None:
    import subprocess
    subprocess.run(["git", "-c", "protocol.file.allow=always", "submodule", "update", "--init", "-q"], cwd=worktree,
                   check=True, capture_output=True)


def prep_with_check(project, rl, check: str):
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", check, who=C))
    ok(rl("task", "release", "T-0001", who=C))
    wt = flow.worktree(project, "T-0001")
    return wt


@pytest.mark.parametrize("initialized", [True, False])
def test_a_script_inside_a_submodule_that_nobody_committed_proves_no_commit_of_the_project(
        project, rl, tmp_path, initialized):
    """The submodule's own files are not the project's tracked or untracked files to git: its checkout is one entry. A
    prep whose done check runs a script that only exists there is a pass that proves nothing, whether the submodule is
    checked out in the task's worktree or is the empty folder a new worktree begins with."""
    add_submodule(project.project.root, tmp_path / "evalrepo", "evaluation")
    wt = prep_with_check(project, rl, "sh evaluation/smoke.sh")
    if initialized:
        init_submodules(wt)
    (wt / "f.txt").write_text("x")
    git(wt, "add", "f.txt")
    git(wt, "commit", "-qm", "work")
    (wt / "evaluation" / "smoke.sh").write_text("exit 0\n")  # in the submodule's folder, committed nowhere
    ok(rl("task", "test", "T-0001", who=R))
    head = flow.head(project, "T-0001")
    with project.read() as tx:
        t = tx.require("T-0001")
        assert t["tests"][-1]["outcome"] == "pass" and t["tests"][-1]["source_check"].startswith("mismatch")
        assert "evaluation/smoke.sh" in t["tests"][-1]["source_check"]
        assert tasks.test_state(tx, project.project, t, head).outcome == "none"
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "made", "--limitations", "none", who=R))
    assert "not accepted on delivery" in out


@pytest.mark.parametrize("name", ["Evaluation  Tools", "評価 tools"])
def test_a_clean_submodule_whose_name_has_spaces_does_not_stop_a_test(project, rl, tmp_path, name):
    add_submodule(project.project.root, tmp_path / "evalrepo", name)
    wt = prep_with_check(project, rl, f"test -f '{name}/README'")
    init_submodules(wt)
    (wt / "f.txt").write_text("x")
    git(wt, "add", "f.txt")
    git(wt, "commit", "-qm", "work")
    assert gitops.source_state(wt).untracked == []  # nothing in it is untracked, and the folder is found by its name
    ok(rl("task", "test", "T-0001", who=R))
    with project.read() as tx:
        last = tx.require("T-0001")["tests"][-1]
        assert last["outcome"] == "pass" and not last.get("source_check")  # a clean checkout: nothing to say


def test_the_untracked_files_of_a_submodule_are_named_as_seen_from_the_directory_asked(tmp_path):
    import os
    import subprocess
    sub = tmp_path / "evalrepo"
    sub.mkdir()
    git(sub, "init", "-q", "-b", "main")
    (sub / "README").write_text("evaluation\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-qm", "init")
    repo = tmp_path / "repo"
    (repo / "proj").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "proj" / "plan.md").write_text("plan\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    subprocess.run(["git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "evaluation"],
                   cwd=repo, check=True, capture_output=True, env={**os.environ})
    git(repo, "commit", "-qm", "the evaluation submodule")
    (repo / "evaluation" / "smoke.sh").write_text("exit 0\n")  # in the submodule, committed nowhere
    (repo / "top.sh").write_text("exit 0\n")  # in the repository, outside the project's directory
    state = gitops.source_state(repo / "proj")
    assert sorted(state.untracked) == ["../evaluation/smoke.sh", "../top.sh"]  # one way of naming them
    assert sorted(gitops.source_state(repo).untracked) == ["evaluation/smoke.sh", "top.sh"]
    (repo / "evaluation" / "smoke.sh").unlink()
    (repo / "top.sh").unlink()
    assert gitops.source_state(repo / "proj").untracked == []


def test_a_run_on_this_machine_is_checked_where_it_will_run_not_in_another_checkout_of_the_commit(project, rl, monkeypatch):
    """The wrapper of a local job checks the checkout it starts in: so does the registration. The main checkout and the
    task's worktree are at the same commit; what one holds is not the other's (review point 4)."""
    import yaml
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "here", "resources": {"here": {"kind": "local"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    git(project.project.root, "add", "smooth-research.yaml")
    git(project.project.root, "commit", "-qm", "a local resource")
    flow.dispatched(project, rl)
    wt = flow.worktree(project, "T-0002")
    head = flow.head(project, "T-0002")
    git(project.project.root, "merge", "-q", "--ff-only", head)  # the same commit in both checkouts
    assert git(project.project.root, "rev-parse", "HEAD") == head
    args = ("run", "register", "--task", "T-0002", "--arm", "single", "--seed", 0, "--config", json.dumps({"k": 1}),
            "--minutes", 1, "--resource", "here", "--commit", head)
    (project.project.root / "plan.md").write_text("changed in the main checkout\n")  # a tracked file, there only
    monkeypatch.chdir(project.project.root)  # registered from the main checkout: the job runs there
    code, _, err = rl(*args, "--request-id", "r-1", who="researcher-T-0002")
    assert code == 1 and "uncommitted changes" in err and str(project.project.root) in err
    monkeypatch.chdir(wt)  # from the task's worktree, which is clean: the job runs there, and nothing is wrong
    ok(rl(*args, "--request-id", "r-2", who="researcher-T-0002"))
