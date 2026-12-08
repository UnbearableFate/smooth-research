"""What tasks leave in the repository (design 2026-12-08, 3.3-3.6): worktrees and branches no task owns, and the git
commands that delete a finished task's branch, locally and on the remote that rl compute sync pushes to."""

import json
import subprocess

import flow
import yaml
from conftest import git
from flow import ok
from test_handoff import commit_in, released
from test_worktree_cleanup import prep

from smooth_research import branches, gitops, inbox

S = "scientist-H1"


def owned(project):
    """The task worktrees of the records, as the callers pass them."""
    with project.read() as tx:
        return {str(gitops.worktree_path(project.project, t["id"])): t["id"] for t in tx.all("Task") if t.get("worktree")}


def task(project, tid):
    with project.read() as tx:
        return tx.require(tid)


def test_a_worktree_no_task_owns_is_listed_with_the_commands_that_take_it_in_and_clear_it(project, rl, tmp_path):
    flow.dispatched(project, rl)
    inside = flow.worktree(project, "T-0002") / ".claude" / "worktrees" / "sub"  # a subagent's, inside the task's
    elsewhere = tmp_path / "elsewhere"
    git(flow.worktree(project, "T-0002"), "worktree", "add", "-b", "sub", str(inside))
    git(gitops.top(project.project), "worktree", "add", "-b", "other", str(elsewhere))
    for where in (inside, elsewhere):
        (where / "x.txt").write_text("x\n")
        git(where, "add", "-A")
        git(where, "commit", "-qm", "x")
    found = branches.extras(project.project, owned(project), task(project, "T-0002"))
    assert [(e.kind, e.branch, e.mine) for e in found if e.kind == "worktree"] == [("worktree", "sub", True),
                                                                                  ("worktree", "other", False)]
    lines = branches.extra_lines(project.project, found, task(project, "T-0002"))
    wt = flow.worktree(project, "T-0002")
    assert f"worktree {inside} on sub is not a task's — this task's; merge: git -C {wt} merge sub; then clear it: " \
           f"git worktree remove {inside} && git branch -d sub" in lines[0]
    assert "elsewhere in the repository (may belong to another session: your call)" in lines[1]
    assert not any(e.kind == "branch" for e in found)  # a worktree's branch is its own line, not a second one


def test_a_branch_with_commits_the_mainline_lacks_is_listed_and_rls_own_branches_and_merged_ones_are_not(project, rl):
    flow.dispatched(project, rl)
    top = gitops.top(project.project)
    git(top, "branch", "merged-already")  # nothing the mainline lacks
    other = top.parent / "topic-wt"
    git(top, "worktree", "add", "-q", "-b", "topic", str(other))
    (other / "t.txt").write_text("t\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "t")
    git(top, "worktree", "remove", "--force", str(other))  # the branch stays, with its commit
    # a task branch of the project's own and a candidate branch are rl's names: never listed
    git(top, "branch", "sr-accept/xx/T-0009", "topic")
    found = branches.extras(project.project, owned(project), task(project, "T-0002"))
    assert [(e.kind, e.name) for e in found] == [("branch", "topic")]
    assert found[0].commits and not found[0].mine
    [line] = branches.extra_lines(project.project, found, task(project, "T-0002"))
    assert "branch topic has 1 commit(s) the mainline does not — elsewhere in the repository" in line
    assert "git branch -d topic" in line


def test_a_staged_source_is_not_an_extra_and_a_worktree_whose_directory_is_gone_is_prunable(project, rl, tmp_path):
    flow.dispatched(project, rl)
    top = gitops.top(project.project)
    sha = git(top, "rev-parse", "HEAD")
    staged = tmp_path / "ws" / "src" / sha
    staged.parent.mkdir(parents=True)
    git(top, "worktree", "add", "-q", "--detach", str(staged), sha)
    assert branches.extras(project.project, owned(project), task(project, "T-0002")) == []
    gone = tmp_path / "gone"
    git(top, "worktree", "add", "-q", "-b", "gone", str(gone))
    subprocess.run(["rm", "-rf", str(gone)], check=True)
    assert [str(w.path) for w in branches.prunable(project.project)] == [str(gone)]
    assert branches.extras(project.project, owned(project), None) == []  # it is the prune's to clear, not a listing


def test_the_command_that_deletes_a_branch_the_target_holds_deletes_it_and_one_that_moved_since_deletes_nothing(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    t = task(project, "T-0002")
    branch = t["branch"]
    f = branches.facts(project.project, branch, t["merge_into"])
    assert f.contained is True and f.tip == gitops.rev(project.project, f"refs/heads/{branch}")
    [line] = branches.deletion_lines(branch, "the route's branch", f)
    command = f"git update-ref -d refs/heads/{branch} {f.tip}"
    assert command in line
    wt = flow.worktree(project, "T-0002")
    git(wt, "worktree", "list")  # (still there: the branch is checked out in it)
    (wt / "later.txt").write_text("later\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "later")  # the branch moved after the command was printed
    out = subprocess.run(command.split(), cwd=gitops.top(project.project), capture_output=True, text=True)
    assert out.returncode != 0  # git refuses: the commit is kept
    assert gitops.rev(project.project, f"refs/heads/{branch}") != f.tip
    f2 = branches.facts(project.project, branch, t["merge_into"])
    assert f2.contained is False and [c for c, _ in f2.ahead]
    [line] = branches.deletion_lines(branch, "the route's branch", f2, run_ids=["RUN-0001"])
    assert "has commit(s) the route's branch does not" in line and "later" in line and "RUN-0001" in line
    assert f"git branch -D {branch}" in line and "git update-ref -d" not in line


def _remote(project, tmp_path):
    """A bare repository as the project's code remote (compute.resources: one remote resource fetching by git)."""
    bare = tmp_path / "bare.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    top = gitops.top(project.project)
    git(top, "remote", "add", "origin", str(bare))
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "r", "resources": {"r": {"kind": "remote", "host": "h", "workspace": "/w", "code": "git",
                                                              "git_remote": "origin"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    project.project.config = config
    return bare


def test_a_branch_pushed_to_the_code_remote_is_deleted_there_once_the_target_is_pushed_too(project, rl, tmp_path):
    flow.delivered(project, rl)
    bare = _remote(project, tmp_path)
    ok(rl("task", "accept", "T-0002", who=S))
    t = task(project, "T-0002")
    branch, top = t["branch"], gitops.top(project.project)
    git(top, "push", "-q", "-u", "origin", f"refs/heads/{branch}")  # as rl compute sync pushed it, with -u
    f = branches.facts(project.project, branch, t["merge_into"])
    assert f.remotes == {"origin": (True, False)}  # the remote has the branch, not yet the route's branch that holds it
    lines = branches.deletion_lines(branch, "the route's branch", f)
    assert any("it is not pushed with the route's branch yet" in x and f"git push origin --delete {branch}" in x
               for x in lines)
    git(top, "push", "-q", "origin", f"refs/heads/{t['merge_into']}")
    f = branches.facts(project.project, branch, t["merge_into"])
    assert f.remotes == {"origin": (True, True)}
    lines = branches.deletion_lines(branch, "the route's branch", f)
    assert f"and on origin: git push origin --delete {branch}" in lines[-1]
    git(top, "push", "-q", "origin", "--delete", branch)  # the printed command works
    assert git(bare, "branch", "--list", branch) == ""


# -- what the commands say ---------------------------------------------------------------------------------------


def _subagent(project, tid="T-0002", name="sub"):
    """A subagent's worktree and branch inside the task's worktree, with a commit (as `isolation: worktree` makes one)."""
    wt = gitops.checkout_in(project.project, tid)
    inside = wt.parent / ".claude" / "worktrees" / name
    git(wt, "worktree", "add", "-q", "-b", name, str(inside))
    (inside / f"{name}.txt").write_text("x\n")
    git(inside, "add", "-A")
    git(inside, "commit", "-qm", name)
    return inside


def test_rl_task_test_and_deliver_list_what_a_subagent_left_and_only_warn(project, rl):
    prep(project, rl)  # T-0002, dispatched, with a commit
    inside = _subagent(project)
    out = ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    assert f"warning: worktree {inside} on sub is not a task's — this task's" in out and "git branch -d sub" in out
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who="researcher-T-0002"))
    assert "T-0002 delivered" in out and f"worktree {inside} on sub" in out  # a warning: the delivery is made
    git(gitops.checkout_in(project.project, "T-0002"), "merge", "-q", "--no-edit", "sub")  # merged and removed: not listed
    git(gitops.checkout_in(project.project, "T-0002"), "worktree", "remove", "--force", str(inside))
    git(gitops.checkout_in(project.project, "T-0002"), "branch", "-d", "sub")
    assert "is not a task's" not in ok(rl("task", "test", "T-0002", who="researcher-T-0002"))


def test_an_acceptance_lists_a_nested_worktree_first_and_names_the_branch_commands(project, rl):
    prep(project, rl)
    inside = _subagent(project)
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who="researcher-T-0002"))
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "Others are inside it, and git worktree remove refuses while they are" in out and str(inside) in out
    branch = gitops.branch_name(project.project, "T-0002")
    assert f"git update-ref -d refs/heads/{branch} " in out


def test_a_cancelled_task_gets_the_worktree_hint_and_its_own_commits_are_listed_not_deleted(project, rl):
    prep(project, rl)
    commit_in(project, "T-0002", "own.txt")
    out = ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who=S))
    assert "git worktree remove" in out and "researcher-T-0002's session has to stop first" in out
    branch = gitops.branch_name(project.project, "T-0002")
    assert f"branch {branch} has commit(s) the route's branch {gitops.branch_name(project.project, 'T-0001')} does not" in out
    assert "git update-ref -d" not in out and f"git branch -D {branch}" in out and "git tag <name>" in out
    [item] = [i for i in flow.items(project, "coordinator", reports=True)  # (no session of the creator is open: it goes here)
              if i.type == "cleanup-worktree" and i.subject == "T-0002"]
    assert "git worktree remove" in item.note and "has commit(s)" in item.note


def test_a_cancelled_tasks_commits_name_the_runs_registered_on_them(project, rl):
    flow.dispatched(project, rl)
    flow.run_arm(project, rl, "single")  # a run registered at the task's head
    out = ok(rl("task", "cancel", "T-0002", "--reason", "stop", who=S))
    with project.read() as tx:
        runs = [r["id"] for r in tx.all("Run", task_id="T-0002")]
    assert runs and "has commit(s)" in out and f"runs registered on them: {', '.join(runs)}" in out


def test_the_scientists_delivery_lists_what_its_ended_tasks_left(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    wt = flow.worktree(project, "T-0002")
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0003", who="reviewer-RV-0002"))
    ok(rl("decide", "--final", "D-0003", who=S))
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "c", who=S))
    assert f"T-0002 (accepted) left its worktree {wt}" in out


def test_the_merge_check_rebuild_does_not_need_the_branch(project, rl):
    prep(project, rl)
    commit_in(project, "T-0001", "route.txt")  # a real merge: its check is owed
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who="researcher-T-0002"))
    ok(rl("task", "accept", "T-0002", who=S))
    path = gitops.worktree_path(project.project, "T-0002")
    branch = gitops.branch_name(project.project, "T-0002")
    top = gitops.top(project.project)
    git(top, "worktree", "remove", "--force", str(path))
    git(top, "branch", "-D", branch)
    gitops.new_epoch()
    [item] = [i for i in flow.items(project, S) if i.type == "merge-check" and i.subject == "T-0002"]
    assert f"git worktree add --detach {path} " in item.note
    tip = item.note.split("--detach ")[1].split(f"{path} ")[1].split(";")[0].split(" ")[0]
    git(top, "worktree", "add", "--detach", str(path), tip)  # the printed step works with the branch gone
    out = ok(rl("task", "test", "T-0002", who=S))
    assert "tests pass" in out


def test_doctor_lists_what_no_task_owns_merged_branches_and_stale_registrations(project, rl, tmp_path):
    flow.dispatched(project, rl)
    top = gitops.top(project.project)
    git(top, "branch", "merged-already")
    elsewhere = tmp_path / "elsewhere"
    git(top, "worktree", "add", "-q", "-b", "other", str(elsewhere))
    (elsewhere / "o.txt").write_text("o\n")
    git(elsewhere, "add", "-A")
    git(elsewhere, "commit", "-qm", "o")
    gone = tmp_path / "gone"
    git(top, "worktree", "add", "-q", "-b", "gone", str(gone))
    subprocess.run(["rm", "-rf", str(gone)], check=True)
    out = ok(rl("doctor"))
    assert f"worktree {elsewhere} on other is not a task's" in out
    assert "branches the mainline holds entirely" in out and "merged-already" in out
    assert f"worktrees whose directory is gone and git still records (1): {gone}" in out and "git worktree prune" in out
    data = json.loads(ok(rl("--json", "doctor")))
    assert [w["path"] for w in data["extra_worktrees"]] == [str(elsewhere)]
    assert "merged-already" in data["merged_branches"] and data["prunable_worktrees"] == [str(gone)]
    assert data["kept_branches"] == []  # no task has ended
