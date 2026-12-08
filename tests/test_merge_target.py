"""A task is merged into the branch of the route it is part of, a task with no route into the mainline (design 2026-12-08,
3.2): where its branch starts, where its acceptance goes, what the prerequisites and the checks say, and what the route's
own delivery looks at."""

import json

import flow
from conftest import git
from flow import ok
from test_handoff import commit_in, released

from smooth_research import gitops, tasks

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
           "the mainline): merge it into" in out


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
