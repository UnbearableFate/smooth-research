"""A task is merged into the branch of the route it is part of, a task with no route into the mainline (design 2026-12-08,
3.2): where its branch starts, where its acceptance goes, what the prerequisites and the checks say, and what the route's
own delivery looks at."""


import shlex

import flow
from conftest import git
from flow import ok
from test_handoff import commit_in, released

from smooth_research import gitops, inbox, tasks

S, C = "scientist-H1", "coordinator"


def prep(rl, title, who=S, *more):
    return ok(rl("task", "create", "--kind", "prep", "--title", title, "--requirement", f"{title}.txt", "--done-check",
                 "true", *more, who=who))


def route(project):
    """The route's worktree (T-0001's) and its branch."""
    return flow.worktree(project, "T-0001"), gitops.branch_name(project.project, "T-0001")


def target_of(project, tid):
    with project.read() as tx:
        return tasks.merge_target(tx, tx.require(tid))


def test_a_task_under_a_route_starts_from_its_branch_and_one_with_no_route_from_the_mainline(project, rl):
    released(project, rl)
    commit_in(project, "T-0001", "route.txt")  # the scientist's own work on the route's branch
    prep(rl, "under")  # T-0002
    prep(rl, "public", C)  # T-0003, the coordinator's: no route above it
    ok(rl("task", "release", "T-0003", who=C))
    assert (gitops.checkout_in(project.project, "T-0002") / "route.txt").is_file()
    assert not (gitops.checkout_in(project.project, "T-0003") / "route.txt").exists()
    _, branch = route(project)
    assert target_of(project, "T-0002") == branch and target_of(project, "T-0003") is None
    assert target_of(project, "T-0001") is None  # a route goes into the mainline


def test_a_route_that_lacks_what_the_mainline_got_says_so_when_a_task_starts_on_it(project, rl):
    released(project, rl)
    top = gitops.top(project.project)
    (top / "m.txt").write_text("the mainline went on\n")
    git(top, "add", "m.txt")
    git(top, "commit", "-qm", "mainline")
    out = prep(rl, "late")
    assert "does not hold the mainline (1 commit(s) of it are not in the branch)" in out and "merge the mainline into" in out
    assert f"then {route(project)[1]} into {gitops.branch_name(project.project, 'T-0002')}" in out  # and the route into its own
    git(route(project)[0], "merge", "-q", "--no-edit", "main")
    assert "does not hold the mainline" not in prep(rl, "later")  # merged in: nothing to say


def test_an_acceptance_moves_a_route_branch_that_no_worktree_has_by_its_ref(project, rl):
    flow.delivered(project, rl)
    wt, branch = route(project)
    git(gitops.top(project.project), "worktree", "remove", "--force", str(wt))
    before = gitops.rev(project.project, f"refs/heads/{branch}")
    out = ok(rl("task", "accept", "T-0002", who=S))
    after = gitops.rev(project.project, f"refs/heads/{branch}")
    assert "accepted and merged" in out and after != before
    with project.read() as tx:
        delivered = tx.require("T-0002")["delivered_commit"]
    assert gitops.is_ancestor(project.project, delivered, after)


def test_a_successor_starts_from_the_branch_that_has_its_predecessor_and_is_told_about_one_that_went_elsewhere(project, rl):
    released(project, rl)
    prep(rl, "first")  # T-0002 (the scientist's, under the route)
    prep(rl, "second", S, "--depends-on", "T-0002")  # T-0003 waits on it
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "dispatch", "T-0003", who=S))
    commit_in(project, "T-0002", "first.txt")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "a", "--limitations", "none", who="researcher-T-0002"))
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "T-0003 goes to researcher-T-0003" in out and "does not have" not in out  # the same target: it has it
    assert (gitops.checkout_in(project.project, "T-0003") / "first.txt").is_file()
    # a prerequisite that went into the mainline is not in a branch that starts from the route
    prep(rl, "shared", C)  # T-0004, public
    prep(rl, "third", S, "--depends-on", "T-0004")  # T-0005, under the route
    ok(rl("task", "release", "T-0004", who=C))
    ok(rl("task", "dispatch", "T-0005", who=S))
    commit_in(project, "T-0004", "shared.txt")
    ok(rl("task", "test", "T-0004", who="researcher-T-0004"))
    out = ok(rl("task", "deliver", "T-0004", "--conclusion", "s", "--limitations", "none", who="researcher-T-0004"))
    _, branch = route(project)
    assert f"T-0005's branch starts from the route's branch {branch}, which does not have T-0004's code (T-0004 went into " \
           "the mainline): merge the mainline into" in out


def test_a_task_whose_route_was_delivered_goes_into_the_mainline_and_not_into_the_route(project, rl):
    flow.concluded(project, rl)  # T-0002 is in the route's branch; T-0001 is delivered, not accepted yet
    assert "route.txt" not in prep(rl, "late")  # (a task under a route that waits for its acceptance)
    assert target_of(project, "T-0003") is None  # the delivered route is on its way as it was delivered
    ok(rl("task", "dispatch", "T-0003", who=S))
    commit_in(project, "T-0003", "late.txt")
    ok(rl("task", "test", "T-0003", who="researcher-T-0003"))
    ok(rl("task", "deliver", "T-0003", "--conclusion", "l", "--limitations", "none", who="researcher-T-0003"))
    out = ok(rl("task", "accept", "T-0003", who=S))
    top = gitops.top(project.project)
    assert "the mainline moved" in out and (top / "late.txt").is_file()
    with project.read() as tx:
        assert tx.require("T-0003").get("merge_into") is None
    ok(rl("task", "accept", "T-0001", who=C))  # an accepted route: the same
    assert target_of(project, "T-0003") is None


def test_the_route_delivery_looks_at_the_scientists_own_commits_not_at_the_code_that_tasks_brought_in(project, rl):
    flow.concluded(project, rl)  # T-0002's src/avg/.. is in the route's branch
    with project.read() as tx:
        assert "outside-work-dir" not in [f["code"] for f in tx.require("T-0001").get("flags") or []]


def test_the_scientists_own_commit_outside_the_work_directory_is_flagged_on_a_route_that_also_has_task_code(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    wt, _ = route(project)
    (wt / "src").mkdir(exist_ok=True)
    (wt / "src" / "own.py").write_text("x = 1\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "own code")
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "c", who=S))
    assert "[outside-work-dir]" in out and "src/own.py" in out and "src/avg" not in out.split("outside-work-dir")[1][:200]


def test_a_route_that_does_not_hold_the_mainline_is_told_so_when_it_is_delivered(project, rl):
    released(project, rl)
    top = gitops.top(project.project)
    (top / "m.txt").write_text("the mainline went on\n")
    git(top, "add", "m.txt")
    git(top, "commit", "-qm", "mainline")
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "c", who=S))
    assert "does not hold the mainline" in out and "a conflict there comes back to you" in out
    git(route(project)[0], "merge", "-q", "--no-edit", "main")
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "c", who=S))
    assert "does not hold the mainline" not in out


def test_the_pack_and_the_next_step_name_where_the_task_goes(project, rl):
    flow.dispatched(project, rl)
    _, branch = route(project)
    assert f"merges into: {branch}" in ok(rl("pack", who="researcher-T-0002"))
    res = [flow.run_arm(project, rl, "single"), flow.run_arm(project, rl, "mean3")]
    out = ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--results", ",".join(res),
                who="researcher-T-0002"))
    assert f"merge the route's branch {branch} into your branch" in out


def test_the_check_of_an_accepted_task_names_the_branch_it_went_into(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    _, branch = route(project)
    check = ok(rl("task", "check", "T-0002", who=S))
    assert "protected  on the route's branch" in check and f"route      into {branch}: " in check


# -- code review of 761755c, round 1 ---------------------------------------------------------------------------


def _result(project, tid, commit, outcome):
    """A test result of the task's own command, recorded at a commit, later than anything else."""
    with project.write() as tx:
        task = tx.require(tid)
        command, design = tasks.test_target(tx, task)
        tx.update(tid, {"tests": (task.get("tests") or []) + [{"commit": commit, "outcome": outcome, "command": command,
                                                              "design": design, "at": "2099-01-01T00:00:00+00:00",
                                                              "by": "test"}]})


def test_a_route_branch_that_went_on_since_the_candidate_is_not_moved_back_to_it(project, rl, tmp_path):
    released(project, rl)
    wt, branch = route(project)
    top = gitops.top(project.project)
    git(top, "worktree", "remove", "--force", str(wt))  # no worktree has it: it moves by its ref
    base = gitops.rev(project.project, f"refs/heads/{branch}")
    side = tmp_path / "side"
    git(top, "worktree", "add", "-q", "-b", "cand", str(side), base)
    (side / "c.txt").write_text("c\n")
    git(side, "add", "-A")
    git(side, "commit", "-qm", "candidate")
    candidate = git(side, "rev-parse", "HEAD")
    other = git(top, "commit-tree", f"{base}^{{tree}}", "-p", base, "-m", "the route went on")
    git(top, "update-ref", f"refs/heads/{branch}", other)  # the branch goes on after the candidate was made on its old tip
    failed = gitops.move_target(project.project, candidate, branch)
    assert failed and failed[0] == "moved" and gitops.rev(project.project, f"refs/heads/{branch}") == other
    assert gitops.move_target(project.project, other, branch) is None  # already there: nothing to do


def test_a_route_delivered_while_the_candidate_was_made_is_no_longer_the_target(project, rl, monkeypatch):
    flow.delivered(project, rl)
    _, branch = route(project)
    before = gitops.rev(project.project, f"refs/heads/{branch}")
    real, once = gitops.merge_candidate, []

    def delivering(*args, **kwargs):
        made = real(*args, **kwargs)
        if not once:  # the route is delivered while the first candidate is being made
            once.append(1)
            with project.write() as tx:
                tx.update("T-0001", {"state": "delivered"})
        return made

    monkeypatch.setattr(gitops, "merge_candidate", delivering)
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "the mainline moved" in out and len(once) == 1
    with project.read() as tx:
        assert tx.require("T-0002").get("merge_into") is None
        delivered = tx.require("T-0002")["delivered_commit"]
    assert gitops.rev(project.project, f"refs/heads/{branch}") == before  # the route's branch was not touched
    assert gitops.is_ancestor(project.project, delivered, gitops.target_tip(project.project, None))


def test_a_route_whose_branch_was_deleted_is_passed_over_and_an_interrupted_acceptance_is_found_on_the_mainline(project, rl):
    flow.delivered(project, rl)
    wt, branch = route(project)
    ok(rl("task", "accept", "T-0002", who=S))
    top = gitops.top(project.project)
    git(top, "merge", "-q", "--no-edit", branch)  # the route went into the mainline, and its branch was deleted
    git(top, "worktree", "remove", "--force", str(wt))
    git(top, "branch", "-D", branch)
    with project.write() as tx:  # as if the acceptance had been interrupted right after the move
        tx.update("T-0002", {"state": "merging", "merge_state": "merging"})
    with project.read() as tx:
        task = tx.require("T-0002")
        assert tasks.merge_target(tx, task, exists=tasks.has_branch(project.project)) == branch  # (it recorded it)
        assert tasks.merge_target(tx, task, fresh=True, exists=tasks.has_branch(project.project)) is None
    assert tasks._interrupted_on(project, task)
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert out.startswith("T-0002: accepted")
    with project.read() as tx:  # finished as it was recorded: it went into the route, which has gone into the mainline since
        assert tx.require("T-0002")["state"] == "accepted" and tx.require("T-0002").get("merge_into") == branch


def test_a_result_at_another_destinations_merge_commit_does_not_decide_a_merge_check_one_at_its_own_does(project, rl):
    flow.delivered(project, rl)
    wt, branch = route(project)
    commit_in(project, "T-0001", "route.txt")  # the route's own commit: the merge commit is a real merge, untested
    ok(rl("task", "accept", "T-0002", who=S))
    with project.read() as tx:
        mc = tx.require("T-0002")["merge_commit"]
        assert tasks.merge_state(tx, project.project, tx.require("T-0002")).outcome == "none"
    prep(rl, "sibling")  # T-0003: another task into the same route
    ok(rl("task", "dispatch", "T-0003", who=S))
    commit_in(project, "T-0003", "sibling.txt")
    ok(rl("task", "test", "T-0003", who="researcher-T-0003"))
    ok(rl("task", "deliver", "T-0003", "--conclusion", "s", "--limitations", "none", who="researcher-T-0003"))
    ok(rl("task", "accept", "T-0003", who=S))
    with project.read() as tx:
        sibling = tx.require("T-0003")["merge_commit"]
    assert gitops.contains(project.project, mc, sibling)
    top = gitops.top(project.project)
    git(top, "merge", "-q", "--no-edit", branch)  # the route's work reaches the mainline by hand
    prep(rl, "shared", C)  # T-0004: the coordinator's, into the mainline
    ok(rl("task", "release", "T-0004", who=C))
    commit_in(project, "T-0004", "shared.txt")
    ok(rl("task", "test", "T-0004", who="researcher-T-0004"))
    ok(rl("task", "deliver", "T-0004", "--conclusion", "s", "--limitations", "none", who="researcher-T-0004"))
    with project.read() as tx:
        shared = tx.require("T-0004")["merge_commit"]
        assert tx.require("T-0004").get("merge_into") is None
    assert gitops.contains(project.project, mc, shared)
    _result(project, "T-0002", shared, "fail")  # a failure at the mainline's merge commit: another destination
    with project.read() as tx:
        assert tasks.merge_state(tx, project.project, tx.require("T-0002")).outcome == "none"
    _result(project, "T-0002", sibling, "fail")  # one at a later merge commit of its own route counts
    with project.read() as tx:
        assert tasks.merge_state(tx, project.project, tx.require("T-0002")).outcome == "fail"


def test_the_revert_command_names_where_the_route_branch_is_checked_out_or_how_to_check_it_out(project, rl):
    flow.delivered(project, rl)
    wt, branch = route(project)
    commit_in(project, "T-0001", "route.txt")
    ok(rl("task", "accept", "T-0002", who=S))
    with project.read() as tx:
        task = tx.require("T-0002")
    m = task["merge_commit"]
    gitops.new_epoch()
    assert inbox.revert_command(project.project, task, m, True) == f"git -C {shlex.quote(str(wt))} revert -m 2 {m[:12]}"
    git(wt, "switch", "-q", "-c", "elsewhere")  # no worktree has the route's branch now
    gitops.new_epoch()
    cmd = inbox.revert_command(project.project, task, m, True)
    where = shlex.quote(str(wt) + "-revert")  # (the route's directory has the other branch: another one is named)
    assert f"git worktree add {where} {branch} && git -C {where} revert -m 2 {m[:12]}" in cmd
    assert f"no worktree has {branch} now" in cmd
    git(wt, "switch", "-q", "--detach")
    git(gitops.top(project.project), "worktree", "remove", "--force", str(wt))
    gitops.new_epoch()
    where = shlex.quote(str(wt))
    assert f"git worktree add {where} {branch} && git -C {where} revert" in inbox.revert_command(project.project, task, m, True)


def test_an_acceptance_the_target_could_not_take_is_not_asked_of_the_researcher_as_a_merge_conflict(project, rl):
    flow.delivered(project, rl)
    wt, _ = route(project)
    mine = wt / "research" / "work" / "T-0002"
    mine.mkdir(parents=True, exist_ok=True)
    (mine / "mean3-0.json").write_text("in the way\n")  # untracked, in the route's worktree, where the delivery adds it
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "NOT merged" in out and "refused the merge" in out and "accept again" in out
    [item] = [i for i in flow.items(project, S) if i.subject == "T-0002" and i.type == "merge-conflict"]
    assert "could not move" in item.ask and "researcher merges" not in item.ask and "accept it again" in item.ask


def test_the_protected_line_of_a_check_says_unknown_when_the_route_branch_is_gone(project, rl):
    flow.delivered(project, rl)
    wt, branch = route(project)
    ok(rl("task", "accept", "T-0002", who=S))
    top = gitops.top(project.project)
    git(top, "worktree", "remove", "--force", str(wt))
    git(top, "branch", "-D", branch)
    check = ok(rl("task", "check", "T-0002", who=S))
    assert "unchanged on the route's branch" not in check
    assert f"protected  on the route's branch {branch}: unknown from these records (no merge base" in check


def test_a_task_whose_route_ended_says_what_of_the_route_its_delivery_would_publish(project, rl):
    released(project, rl)
    commit_in(project, "T-0001", "route.txt")  # the scientist's own work, which the task's branch starts from
    prep(rl, "under")  # T-0002
    ok(rl("task", "dispatch", "T-0002", who=S))
    commit_in(project, "T-0002", "under.txt")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "cancel", "T-0001", "--reason", "ended", who=C))  # the route ended
    _, branch = route(project)
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "u", "--limitations", "none", who="researcher-T-0002"))
    assert f"carries 1 commit(s) of the route's branch {branch} (the route is cancelled) that the mainline does not have" in out
    assert "deliver a narrower commit" in out


def test_a_successor_started_early_is_told_every_target_it_lacks_not_only_the_last_ones(project, rl):
    released(project, rl)
    prep(rl, "first")  # T-0002, under the route
    prep(rl, "shared", C)  # T-0003, the coordinator's: into the mainline
    ok(rl("task", "release", "T-0003", who=C))
    prep(rl, "third", S, "--depends-on", "T-0002,T-0003")  # T-0004 waits on both
    ok(rl("task", "claim", "T-0004", who=S))  # its branch is started now, before they are in
    ok(rl("task", "dispatch", "T-0002", who=S))
    commit_in(project, "T-0002", "first.txt")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "a", "--limitations", "none", who="researcher-T-0002"))
    ok(rl("task", "accept", "T-0002", who=S))
    commit_in(project, "T-0003", "shared.txt")
    ok(rl("task", "test", "T-0003", who="researcher-T-0003"))
    out = ok(rl("task", "deliver", "T-0003", "--conclusion", "s", "--limitations", "none", who="researcher-T-0003"))
    _, branch = route(project)
    t4 = gitops.branch_name(project.project, "T-0004")
    assert "T-0004 (scientist-H1) was started before T-0003 was accepted: merge " in out
    assert f"the mainline and the route's branch {branch} into {t4}" in out


# -- code review of 761755c, round 2 ---------------------------------------------------------------------------


def test_a_test_taken_at_the_tip_of_another_destination_does_not_clear_a_merge_check(project, rl):
    flow.delivered(project, rl)
    commit_in(project, "T-0001", "route.txt")
    ok(rl("task", "accept", "T-0002", who=S))
    wt, branch = route(project)
    commit_in(project, "T-0001", "later.txt")  # the route goes on: its tip holds the merge commit, and is no task's
    tip = git(wt, "rev-parse", "HEAD")

    def seen(outcome, into):
        """A result recorded while some target was at `tip`: the route's, or (into unset) the mainline's."""
        with project.write() as tx:
            t = tx.require("T-0002")
            command, design = tasks.test_target(tx, t)
            tx.update("T-0002", {"tests": (t.get("tests") or []) + [
                {"commit": tip, "outcome": outcome, "command": command, "design": design, "by": "test",
                 "at": "2099-01-01T00:00:00+00:00", "target_tip": tip, **({"into": into} if into else {})}]})
        with project.read() as tx:
            return tasks.merge_state(tx, project.project, tx.require("T-0002")).outcome

    assert seen("pass", None) == "none"  # the mainline's tip: not what T-0002's acceptance went into
    assert seen("fail", branch) == "fail"  # the route's own tip counts


def test_a_hook_that_commits_on_the_route_right_after_the_fast_forward_does_not_undo_the_merge(project, rl):
    flow.delivered(project, rl)
    wt, branch = route(project)
    hooks = gitops.top(project.project) / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    hook = hooks / "post-merge"
    hook.write_text("#!/bin/sh\ngit commit --allow-empty -qm hook\n")
    hook.chmod(0o755)
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "accepted and merged" in out and "NOT merged" not in out
    with project.read() as tx:
        task = tx.require("T-0002")
    assert task["state"] == "accepted" and gitops.is_ancestor(project.project, task["merge_commit"],
                                                              gitops.rev(project.project, f"refs/heads/{branch}"))


def test_a_registration_whose_directory_is_gone_has_nothing_checked_out_and_the_acceptance_goes_on(project, rl):
    flow.delivered(project, rl)
    wt, branch = route(project)
    import shutil
    shutil.rmtree(wt)  # the directory is gone, git still registers it (prunable)
    assert gitops.checked_out_in(project.project, branch) is None
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "accepted and merged" in out


def test_a_delivery_from_a_worktree_on_another_branch_says_so(project, rl):
    flow.dispatched(project, rl)
    git(flow.worktree(project, "T-0002"), "switch", "-q", "-c", "scratch")
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "none", who="researcher-T-0002"))
    assert "worktree is on scratch, not on its branch" in out


def test_a_delivery_is_recorded_when_the_main_checkout_cannot_name_its_branch(project, rl):
    released(project, rl)
    commit_in(project, "T-0001", "route.txt")
    prep(rl, "under")  # T-0002
    ok(rl("task", "dispatch", "T-0002", who=S))
    commit_in(project, "T-0002", "under.txt")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "cancel", "T-0001", "--reason", "ended", who=C))
    top = gitops.top(project.project)
    git(top, "checkout", "-q", "--detach")  # the mainline cannot be named: the note is best effort
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "u", "--limitations", "none", who="researcher-T-0002"))
    assert "T-0002 delivered" in out


# -- code review of 761755c, round 3 ---------------------------------------------------------------------------


def test_the_fast_forward_of_the_scientists_worktree_does_not_overwrite_its_ignored_output(project, rl):
    released(project, rl)
    prep(rl, "child")  # T-0002
    ok(rl("task", "dispatch", "T-0002", who=S))
    commit_in(project, "T-0002", "report.json", "from the child\n")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "none", who="researcher-T-0002"))
    wt, _ = route(project)
    commit_in(project, "T-0001", ".gitignore", "report.json\n")
    (wt / "report.json").write_text("local experiment output\n")  # ignored, so the worktree is clean
    assert git(wt, "status", "--porcelain") == ""
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "NOT merged" in out and "refused the merge" in out
    assert (wt / "report.json").read_text() == "local experiment output\n"
    (wt / "report.json").rename(wt / "report.keep")  # moved aside: the same delivery goes in
    assert "accepted and merged" in ok(rl("task", "accept", "T-0002", who=S))
    assert (wt / "report.json").read_text() == "from the child\n"


def test_a_route_delivered_with_an_accepted_childs_merge_check_still_open_is_flagged(project, rl):
    flow.delivered(project, rl)
    commit_in(project, "T-0001", "route.txt")  # the merge commit is a real merge, untested
    ok(rl("task", "accept", "T-0002", who=S))
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "c", who=S))
    assert "[open-children]" in out and "T-0002 (its merge check is open)" in out


def test_accepting_a_child_into_the_mainline_says_what_it_carried_of_a_route_that_ended_meanwhile(project, rl):
    released(project, rl)
    commit_in(project, "T-0001", "route.txt")
    prep(rl, "under")  # T-0002
    ok(rl("task", "dispatch", "T-0002", who=S))
    commit_in(project, "T-0002", "under.txt")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "u", "--limitations", "none", who="researcher-T-0002"))
    assert "carries" not in out  # the route was live: the delivery goes into it
    ok(rl("task", "cancel", "T-0001", "--reason", "ended", who=C))
    _, branch = route(project)
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert f"the acceptance carried 1 commit(s) of the route's branch {branch} (the route is cancelled) into the mainline" in out
    assert (gitops.top(project.project) / "route.txt").is_file()
