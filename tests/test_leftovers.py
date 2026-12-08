"""What tasks leave in the repository (design 2026-12-08, 3.3-3.6): worktrees and branches no task owns, and the git
commands that delete a finished task's branch, locally and on the remote that rl compute sync pushes to."""

import json
import subprocess
import time

import flow
import yaml
from conftest import git
from flow import ok
from test_handoff import commit_in, released
from test_worktree_cleanup import prep

from smooth_research import branches, gitops, tasks
from smooth_research.util import LOCK_HELD, RLError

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
    lines = branches.extra_lines(project.project, found, branches.merge_where(project.project, task(project, "T-0002")))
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
    [line] = branches.extra_lines(project.project, found, branches.merge_where(project.project, task(project, "T-0002")))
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
    gitops.new_epoch()  # (the worktree listing is asked once per command)
    assert [str(w.path) for w in branches.prunable(project.project)] == [str(gone)]
    assert branches.extras(project.project, owned(project), None) == []  # it is the prune's to clear, not a listing


def test_the_command_that_deletes_a_branch_the_target_holds_deletes_it_and_one_that_moved_since_deletes_nothing(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    t = task(project, "T-0002")
    branch = t["branch"]
    gitops.new_epoch()  # (git is asked once per command)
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
    gitops.new_epoch()  # (git is asked once per command)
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
    tip = gitops.rev(project.project, f"refs/heads/{branch}")
    gitops.new_epoch()  # (git is asked once per command)
    f = branches.facts(project.project, branch, t["merge_into"])
    assert f.remotes == {"origin": (True, False, tip)}  # the remote has the branch, not yet the route's branch that holds it
    lines = branches.deletion_lines(branch, "the route's branch", f)
    assert any("is not held by origin's the route's branch" in x and "--delete" not in x for x in lines)  # no command
    git(top, "push", "-q", "origin", f"refs/heads/{t['merge_into']}")
    gitops.new_epoch()  # (git is asked once per command)
    f = branches.facts(project.project, branch, t["merge_into"])
    assert f.remotes == {"origin": (True, True, tip)}
    lines = branches.deletion_lines(branch, "the route's branch", f)
    command = f"git push --force-with-lease=refs/heads/{branch}:{tip} origin --delete {branch}"
    assert f"and on origin: {command}" in lines[-1]
    # the remote went on since (another clone): the printed command refuses and the newer history stays
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(bare), str(other))
    git(other, "checkout", "-q", branch)
    (other / "newer.txt").write_text("newer\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "newer")
    git(other, "push", "-q", "origin", branch)
    refused = subprocess.run(command.split(), cwd=top, capture_output=True, text=True)
    assert refused.returncode != 0 and git(bare, "branch", "--list", branch) != ""
    git(top, "fetch", "-q", "origin")
    gitops.new_epoch()  # (git is asked once per command)
    f = branches.facts(project.project, branch, t["merge_into"])  # the commit there is not held by the route's branch there
    assert f.remotes["origin"][:2] == (True, False) and f.remotes["origin"][2] != tip
    assert "--delete" not in " ".join(branches.deletion_lines(branch, "the route's branch", f))  # nothing to run
    git(other, "push", "-q", "origin", "--delete", branch)  # (the printed command, with the tip as it was, works when it did not move)



# -- what the commands say ---------------------------------------------------------------------------------------


def _subagent(project, tid="T-0002", name="sub"):
    """A subagent's worktree and branch inside the task's worktree (an ignored directory there), with a commit."""
    wt = gitops.checkout_in(project.project, tid)
    common = git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
    with open(f"{common}/info/exclude", "a") as out:
        out.write(".claude/\n")
    inside = flow.worktree(project, tid) / ".claude" / "worktrees" / name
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
    assert "Others are inside it: clear them first" in out and str(inside) in out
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


# -- code review of ee8c599, round 1 ---------------------------------------------------------------------------


def test_the_local_deletion_waits_while_another_worktree_has_the_branch_checked_out(project, rl, tmp_path):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    t = task(project, "T-0002")
    top = gitops.top(project.project)
    git(top, "worktree", "remove", "--force", str(flow.worktree(project, "T-0002")))
    look = tmp_path / "look"
    git(top, "worktree", "add", "-q", str(look), t["branch"])  # attached somewhere else to be looked at
    gitops.new_epoch()  # (git is asked once per command)
    f = branches.facts(project.project, t["branch"], t["merge_into"])
    [line] = branches.deletion_lines(t["branch"], "the route's branch", f, own=flow.worktree(project, "T-0002"))
    assert f"{look} has it checked out: remove or switch that worktree first, then delete the branch" in line


def test_a_branch_whose_route_was_taken_in_and_deleted_is_judged_against_the_mainline(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    t = task(project, "T-0002")
    wt, route_branch = flow.worktree(project, "T-0001"), t["merge_into"]
    top = gitops.top(project.project)
    git(top, "merge", "-q", "--no-edit", route_branch)  # the route went into the mainline, then its branch was cleaned up
    git(top, "worktree", "remove", "--force", str(wt))
    git(top, "branch", "-D", route_branch)
    gitops.new_epoch()  # (git is asked once per command)
    f = branches.facts(project.project, t["branch"], route_branch)
    assert f.fell_back and f.target is None and f.contained is True
    [line] = branches.deletion_lines(t["branch"], "the mainline", f)
    assert "judged against the mainline" in line and "git update-ref -d" in line


def test_a_detached_worktree_with_a_commit_no_branch_has_says_to_save_it_before_removing(project, rl):
    prep(project, rl)
    inside = _subagent(project, name="det")
    git(inside, "checkout", "-q", "--detach")
    (inside / "lost.txt").write_text("only here\n")
    git(inside, "add", "-A")
    git(inside, "commit", "-qm", "only here")
    git(gitops.checkout_in(project.project, "T-0002"), "branch", "-D", "det")  # no branch has the commit now
    out = ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    assert "is detached at" in out and "a commit no branch has: save it first" in out


def test_a_siblings_worktree_that_shares_the_routes_commits_is_not_called_this_tasks(project, rl, tmp_path):
    released(project, rl)
    commit_in(project, "T-0001", "route.txt")  # the route's commit that both siblings start from
    for title in ("a", "b"):  # T-0002, T-0003
        ok(rl("task", "create", "--kind", "prep", "--title", title, "--requirement", "r", "--done-check", "true", who=S))
    for tid in ("T-0002", "T-0003"):
        ok(rl("task", "dispatch", tid, who=S))
        commit_in(project, tid, f"{tid}.txt")
    sibling = tmp_path / "b-sub"
    git(gitops.checkout_in(project.project, "T-0003"), "worktree", "add", "-q", "-b", "b-sub", str(sibling))
    (sibling / "b.txt").write_text("b\n")
    git(sibling, "add", "-A")
    git(sibling, "commit", "-qm", "b")
    gitops.new_epoch()
    found = branches.extras(project.project, owned(project), task(project, "T-0002"))
    assert [(e.name, e.mine) for e in found if e.kind == "worktree"] == [(str(sibling), False)]
    assert branches.nested(project.project, flow.worktree(project, "T-0002")) == []  # by path: it is not inside T-0002's


def test_a_nested_worktree_is_named_by_its_path_and_a_non_utf8_name_does_not_fail_a_command(project, rl):
    prep(project, rl)
    inside = _subagent(project, name="inner")
    gitops.new_epoch()
    assert [e.name for e in branches.nested(project.project, flow.worktree(project, "T-0002"))] == [str(inside)]
    wt = gitops.checkout_in(project.project, "T-0002")
    subprocess.run([b"git", b"worktree", b"add", b"--detach", b"../legacy-\xff"], cwd=wt, check=True, capture_output=True)
    out = ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    assert "cancelled" in out


def test_the_inbox_asks_for_the_worktree_listing_once_however_many_cancelled_tasks_have_a_worktree(project, rl, monkeypatch):
    released(project, rl)
    for n in range(2, 8):  # T-0002 .. T-0007, each with a worktree, cancelled
        ok(rl("task", "create", "--kind", "prep", "--title", f"p{n}", "--requirement", "r", "--done-check", "true", who=S))
        ok(rl("task", "dispatch", f"T-{n:04d}", who=S))
        ok(rl("task", "cancel", f"T-{n:04d}", "--reason", "x", who=S))
    calls = []
    real = subprocess.run

    def counting(cmd, *args, **kwargs):
        if isinstance(cmd, list) and cmd[:1] == ["git"]:
            calls.append(cmd[1:3])
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", counting)
    gitops.new_epoch()
    items = flow.items(project, "coordinator", reports=True)
    assert len([i for i in items if i.type == "cleanup-worktree"]) == 6
    assert calls.count(["worktree", "list"]) <= 2, calls  # (one listing for the whole computation, and once more)
    assert len(calls) < 6 * 8 + 10, len(calls)


def test_a_report_only_probe_under_a_spent_deadline_is_unknown_and_starts_no_git(project, rl, monkeypatch):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    t = task(project, "T-0002")
    calls = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: (calls.append(cmd), real(cmd, *a, **k))[1])
    gitops.new_epoch()
    with gitops.within(time.monotonic() - 1):  # a Stop hook whose time is spent
        assert branches.facts_known(project.project, t["branch"], t["merge_into"]) is None
        assert branches.nested_known(project.project, flow.worktree(project, "T-0002")) is None
    assert not [c for c in calls if isinstance(c, list) and c[:1] == ["git"]]


# -- code review of ee8c599, round 2 ---------------------------------------------------------------------------


def test_the_inbox_item_of_a_cancelled_task_names_its_detached_commit_and_its_nested_worktrees(project, rl):
    prep(project, rl)
    inside = _subagent(project, name="inner")
    wt = flow.worktree(project, "T-0002")
    git(wt, "checkout", "-q", "--detach")  # the task's own worktree is detached, with a commit nothing else keeps
    (wt / "kept.txt").write_text("only here\n")
    git(wt, "add", "kept.txt")
    git(wt, "commit", "-qm", "only here")
    git(wt, "branch", "-D", gitops.branch_name(project.project, "T-0002"))
    out = ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    assert "detached at" in out and "a commit no branch has: save it first" in out
    [item] = [i for i in flow.items(project, "coordinator", reports=True)
              if i.type == "cleanup-worktree" and i.subject == "T-0002"]
    assert "detached at" in item.note and "save it first" in item.note
    assert item.cmd == f"git worktree remove {inside} && git worktree remove {wt}"  # the nested one first (it refuses if dirty)


def test_a_nested_worktree_on_an_rl_branch_and_the_main_checkout_holding_a_branch_are_seen(project, rl):
    prep(project, rl)
    wt = gitops.checkout_in(project.project, "T-0002")
    common = git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
    with open(f"{common}/info/exclude", "a") as out:
        out.write(".claude/\n")
    inner = flow.worktree(project, "T-0002") / ".claude" / "worktrees" / "inner"
    git(wt, "worktree", "add", "-q", "-b", "sr/nested", str(inner))  # an rl-shaped name: no extra lists it
    gitops.new_epoch()
    assert [e.name for e in branches.nested(project.project, flow.worktree(project, "T-0002"))] == [str(inner)]
    # a branch the main checkout has checked out
    top = gitops.top(project.project)
    git(top, "branch", "held")
    git(top, "switch", "-q", "held")
    gitops.new_epoch()
    f = branches.facts(project.project, "held", None)
    assert f.held_by == top
    git(top, "switch", "-q", "-")


def test_a_work_only_computation_leaves_out_the_cleanup_listing_and_asks_git_nothing_for_it(project, rl, monkeypatch):
    prep(project, rl)
    ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    calls = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: (calls.append(cmd), real(cmd, *a, **k))[1])
    gitops.new_epoch()
    with gitops.work_only():
        flow.items(project, "coordinator", reports=True)
    assert not [c for c in calls if isinstance(c, list) and c[:3] in (["git", "worktree", "list"], ["git", "for-each-ref", "--format=%(refname) %(objectname)"])]
    gitops.new_epoch()
    assert [i for i in flow.items(project, "coordinator", reports=True) if i.type == "cleanup-worktree"]  # asked for, it is there


def test_a_delivered_route_does_not_turn_a_siblings_worktree_into_this_tasks(project, rl, tmp_path):
    released(project, rl)
    commit_in(project, "T-0001", "route.txt")
    for n, title in ((2, "a"), (3, "b")):  # both started from the route's tip; neither has a commit yet
        ok(rl("task", "create", "--kind", "prep", "--title", title, "--requirement", "r", "--done-check", "true", who=S))
        ok(rl("task", "dispatch", f"T-000{n}", who=S))
    sibling = tmp_path / "b-sub"
    git(gitops.checkout_in(project.project, "T-0003"), "worktree", "add", "-q", "-b", "b-sub", str(sibling))
    (sibling / "b.txt").write_text("b\n")
    git(sibling, "add", "-A")
    git(sibling, "commit", "-qm", "b")
    for delivered in (False, True):  # the merge target moves to the mainline once the route is delivered
        if delivered:
            with project.write() as tx:
                tx.update("T-0001", {"state": "delivered"})
        gitops.new_epoch()
        found = branches.extras(project.project, owned(project), task(project, "T-0002"))
        assert [(e.name, e.mine) for e in found if e.kind == "worktree"] == [(str(sibling), False)]


# -- code review of 387f404, round 3 ---------------------------------------------------------------------------


def _cancelled_with_a_detached_commit(project, rl):
    """T-0002 cancelled; its own worktree is detached at a commit no branch has."""
    wt = flow.worktree(project, "T-0002")
    git(wt, "checkout", "-q", "--detach")
    (wt / "kept.txt").write_text("only here\n")
    git(wt, "add", "kept.txt")
    git(wt, "commit", "-qm", "only here")
    git(wt, "branch", "-D", gitops.branch_name(project.project, "T-0002"))
    return wt


def test_a_branch_checked_out_in_the_main_checkout_is_not_judged_against_itself(project, rl, tmp_path):
    prep(project, rl)
    ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    top, branch = gitops.top(project.project), gitops.branch_name(project.project, "T-0002")
    bare = _remote(project, tmp_path)
    git(top, "worktree", "remove", "--force", str(flow.worktree(project, "T-0002")))  # the branch stays, for inspection
    main = git(top, "symbolic-ref", "--short", "HEAD")
    git(top, "push", "-q", "origin", main, f"refs/heads/{branch}")
    git(top, "switch", "-q", branch)  # the main checkout is on the finished branch: it counts as the mainline
    gitops.new_epoch()
    f = branches.facts(project.project, branch, None)
    assert f.on_main
    [line] = branches.deletion_lines(branch, "the mainline", f)
    assert "update-ref" not in line and "--delete" not in line and "switch the main checkout back" in line
    out = tasks.worktree_hint(project, "T-0002")
    assert not [x for x in out if "update-ref" in x or "--delete" in x]
    git(top, "switch", "-q", main)  # switched back: judged against the real mainline (the branch has its commit: not held)
    gitops.new_epoch()
    f = branches.facts(project.project, branch, None)
    assert not f.on_main and f.contained is False
    assert git(bare, "branch", "--list", branch)  # (nothing was deleted on the way)


def test_the_item_view_shows_the_whole_note_and_every_detached_commit_the_command_would_lose(project, rl):
    prep(project, rl)
    inside = [_subagent(project, name=f"n{i}") for i in range(6)]  # more nested worktrees than a listing shows
    git(inside[5], "checkout", "-q", "--detach")  # the sixth: detached at a commit nothing else keeps
    (inside[5] / "last.txt").write_text("last\n")
    git(inside[5], "add", "last.txt")
    git(inside[5], "commit", "-qm", "last")
    git(gitops.checkout_in(project.project, "T-0002"), "branch", "-D", "n5")
    out = ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    assert f"git -C {inside[5]} branch <name>" in out  # (the hint lists every nested worktree, none left out)
    items = flow.items(project, "coordinator", reports=True)
    [(n, item)] = [(n, i) for n, i in enumerate(items, 1) if i.type == "cleanup-worktree" and i.subject == "T-0002"]
    assert f"git -C {inside[5]} branch <name>" in item.note
    assert len(" ".join(item.note.split())) > 300 and f"git worktree remove {inside[5]}" in item.cmd
    shown = ok(rl("inbox", "--for", "coordinator", "--item", str(n)))
    assert f"git -C {inside[5]} branch <name>" in shown  # past the list's cut, and in the view of the item that has the command
    assert shown.index("branch <name>") < shown.index("next: ")


def test_no_removal_command_is_given_when_git_could_not_say_what_it_would_take_along(project, rl, monkeypatch):
    prep(project, rl)
    wt = _cancelled_with_a_detached_commit(project, rl)
    with monkeypatch.context() as m:  # the branch listing is where the hint's time ran out
        m.setattr(branches, "facts", lambda *a, **k: (_ for _ in ()).throw(RLError("GIT", "git for-each-ref: timed out")))
        out = ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    assert "a commit no branch has: save it first" in out  # the branch facts are gone; the detached commit is still said
    for name in ("unsaved_in", "nested"):  # either check cut short: no removal command at all
        with monkeypatch.context() as m:
            m.setattr(branches, name, lambda *a, **k: (_ for _ in ()).throw(RLError("GIT", "timed out")))
            gitops.new_epoch()
            out = "\n".join(tasks.worktree_hint(project, "T-0002"))
        assert "git did not say" in out and f"git worktree remove {wt}" not in out, name
    gitops.new_epoch()  # git as it is: asked again, the command and what to save first
    out = "\n".join(tasks.worktree_hint(project, "T-0002"))
    assert f"git worktree remove {wt}" in out and "save it first" in out


def test_the_inbox_item_waits_while_git_has_not_said_what_is_nested_or_detached(project, rl):
    prep(project, rl)
    _subagent(project)
    ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    gitops.new_epoch()
    with gitops.within(time.monotonic() - 1):  # the time is spent: nothing is known
        gitops.warm(project)
        with project.read() as tx:
            from smooth_research import inbox
            found = inbox.for_recipient(tx, project.project.config, "coordinator")
    assert not [i for i in found if i.type == "cleanup-worktree"]  # no removal command from half an answer
    assert [i for i in flow.items(project, "coordinator", reports=True) if i.type == "cleanup-worktree"]


def test_the_inbox_starts_no_git_under_the_records_lock_for_a_nested_worktrees_merge_command(project, rl, monkeypatch):
    prep(project, rl)
    _subagent(project)
    ok(rl("task", "cancel", "T-0002", "--reason", "x", who=S))
    under = []
    real = gitops.checked_out_branch
    monkeypatch.setattr(gitops, "checked_out_branch", lambda *a, **k: (under.append(LOCK_HELD.get()), real(*a, **k))[1])
    items = flow.items(project, "coordinator", reports=True)
    [item] = [i for i in items if i.type == "cleanup-worktree" and i.subject == "T-0002"]
    assert "merge: git -C" in item.note or "then clear it" in item.note
    assert not any(under), under
