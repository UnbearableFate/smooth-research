"""Acceptance only merges (llm-opt bugfix design 1, tests of 8.1): no test runs at delivery or acceptance; a merge commit
no result covers is flagged untested and its acceptor's merge check; the result that counts is chosen by one rule; a
test whose worktree changed while it ran records nothing; older merge-test requests stay idempotent. A task under a
route merges into the route's branch (design 2026-12-08, 3.2): the scientist's worktree T-0001, which these tests move
and read where they once moved and read the main checkout; a task with no route above it merges into the mainline
(tests/test_replay.py, the public preparation tasks)."""

from __future__ import annotations

import json

import flow
import pytest
from conftest import git
from test_handoff import commit_in, ok, released, types

from smooth_research import gitops, snapshot, tasks

S = "scientist-H1"
R = "researcher-T-0002"


def prep(project, rl, check="true") -> None:
    released(project, rl)
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", check, who=S))
    ok(rl("task", "dispatch", "T-0002", who=S))
    commit_in(project, "T-0002")


def route_of(project):
    """The route's worktree: where T-0002's acceptance merges, and its branch."""
    return flow.worktree(project, "T-0001"), gitops.branch_name(project.project, "T-0001")


def move_target(project, name="main.txt") -> str:
    """The merge target goes on: a commit on the route's branch, in the scientist's worktree."""
    route, _ = route_of(project)
    (route / name).write_text("on the route's branch\n")
    git(route, "add", name)
    git(route, "commit", "-qm", f"route {name}")
    return git(route, "rev-parse", "HEAD")


def untested(project, tid) -> list[dict]:
    with project.read() as tx:
        return [f for f in tx.require(tid).get("flags") or [] if f["code"] == "untested"]


def test_a_delivery_tested_on_the_mainline_merges_unflagged_on_the_same_tree(project, rl, monkeypatch):
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    monkeypatch.setattr(tasks, "run_check", lambda *a, **k: pytest.fail("acceptance ran a test"))
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "accepted" in out and not untested(project, "T-0002")
    assert "merge-check" not in types(project, S)
    check = ok(rl("task", "check", "T-0002", who=S))
    assert "same tree as" in check and "which passed" in check


def test_a_mainline_moved_since_delivery_is_merged_flagged_and_settled_by_its_test(project, rl, monkeypatch):
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    move_target(project)
    real = tasks.run_check
    monkeypatch.setattr(tasks, "run_check", lambda *a, **k: pytest.fail("acceptance ran a test"))
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "[untested]" in out
    monkeypatch.setattr(tasks, "run_check", real)
    with project.read() as tx:
        m = tx.require("T-0002")["merge_commit"]
    [flag] = untested(project, "T-0002")
    assert flag["about"] == {"kind": "merge", "commit": m}
    assert "merge-check" in types(project, S)
    assert "settled later" not in ok(rl("status"))
    ok(rl("task", "test", "T-0002", who=S))
    assert "merge-check" not in types(project, S)
    status = ok(rl("status"))
    assert "settled later" in status and "T-0002" in status
    shown = ok(rl("show", "T-0002"))
    assert "[untested]" in shown and "(settled: passed at" in shown
    assert "problem" not in ok(rl("doctor"))


def test_a_failed_merge_check_is_merge_failed_and_a_pass_of_the_delivery_does_not_cover_it(project, rl):
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    delivered_at = gitops.head(project.project, "T-0002")
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    move_target(project)
    ok(rl("task", "accept", "T-0002", who=S))
    with project.write() as tx:  # the merge commit's own run failed (a job, say), later than the delivery's pass
        t = tx.require("T-0002")
        m = t["merge_commit"]
        fail = {**t["tests"][-1], "commit": m, "outcome": "fail", "at": "2099-01-01T00:00:00Z", "by": S}
        tx.update("T-0002", {"tests": [*t["tests"], fail]})
    assert delivered_at != m
    assert "merge-failed" in types(project, S) and "merge-check" not in types(project, S)
    assert "problem" not in ok(rl("doctor"))


def test_an_execute_delivery_without_a_test_is_flagged_untested(project, rl):
    flow.dispatched(project, rl)
    r = "researcher-T-0002"
    res = [flow.run_arm(project, rl, "single"), flow.run_arm(project, rl, "mean3")]
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--results",
          ",".join(res), who=r))
    wt = flow.worktree(project, "T-0002")
    git(wt, "add", "research/work/T-0002")
    git(wt, "commit", "-qm", "results")
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", who=r))
    assert "[untested]" in out
    assert [f["about"]["kind"] for f in untested(project, "T-0002")] == ["delivery"]


def test_a_test_whose_worktree_changed_while_it_ran_records_nothing(project, rl):
    prep(project, rl, check="echo changed >> f.txt")
    code, out, err = rl("task", "test", "T-0002", who=R)
    assert code != 0 and "changed while the test ran" in err
    with project.read() as tx:
        assert not tx.require("T-0002").get("tests")
    git(gitops.checkout_in(project.project, "T-0002"), "checkout", "--", "f.txt")
    (gitops.checkout_in(project.project, "T-0002") / "f.txt").write_text("dirty\n")
    code, out, err = rl("task", "test", "T-0002", who=R)
    assert code != 0 and "uncommitted changes" in err  # refused before it runs, as before


def test_run_check_keeps_the_order_the_streams_were_written_in(project, rl):
    prep(project, rl)
    ok_, tail = tasks.run_check(project, "T-0002", "echo early >&2; echo summary")
    assert ok_ and tail.endswith("summary") and "early" in tail


def test_an_older_merge_test_request_repeats_and_a_new_one_is_refused(project, rl):
    prep(project, rl)
    commit = gitops.head(project.project, "T-0002")
    flow.legacy_merge_test(project, "T-0002", commit)
    with project.read() as tx:
        run = next(r for r in tx.all("Run") if r.get("purpose") == "merge-test")
    code, out, err = rl("run", "register", "--task", "T-0002", "--request-id", "fresh-one", "--purpose",
                        "merge-test", "--minutes", "5", who=S)
    assert code != 0 and "design-test" in err
    with project.read() as tx:
        assert [r["id"] for r in tx.all("Run") if r.get("purpose") == "merge-test"] == [run["id"]]


def test_a_snapshot_of_records_only_still_shows_the_task(project, rl, tmp_path, monkeypatch):
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    move_target(project)
    ok(rl("task", "accept", "T-0002", who=S))
    out = tmp_path / "snap"
    snapshot.export(project, str(out))
    target = tmp_path / "restored"
    assert snapshot.restore(str(out), str(target))["problems"] == []
    monkeypatch.chdir(target)
    shown = ok(rl("show", "T-0002"))
    assert "unknown from these records" in shown
    ok(rl("task", "check", "T-0002", who=S))
    ok(rl("inbox", "--for", S))
    assert json.loads(ok(rl("--json", "status")))


# -- code review of 186314d -----------------------------------------------------------------------------------


def test_the_suggested_revert_keeps_the_targets_own_work(project, rl):
    """Finding 1: the merge commit has the delivery first and the target second; reverting it to its second
    parent takes the task's changes off and keeps what the target had."""
    prep(project, rl, check="test ! -f f.txt")  # the task's file breaks the check
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    move_target(project)
    ok(rl("task", "accept", "T-0002", who=S))
    with project.read() as tx:
        m = tx.require("T-0002")["merge_commit"]
    code, out, err = rl("task", "test", "T-0002", who=S)
    from smooth_research import inbox
    with project.read() as tx:
        [item] = [i for i in inbox.for_recipient(tx, project.project.config, S) if i.type == "merge-failed"]
    route, _ = route_of(project)
    assert f"git -C {route} revert -m 2 {m[:12]}" in item.cmd  # on the target: the route's worktree has its branch
    git(route, "revert", "--no-edit", "-m", "2", m)
    assert (route / "main.txt").exists() and not (route / "f.txt").exists()


def test_an_exact_failure_at_an_unflagged_merge_reaches_its_acceptor(project, rl):
    """Finding 4: accepted on a pass (no untested flag), the merge commit itself failing later is merge-failed and
    holds the worktree."""
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert not untested(project, "T-0002") and "git worktree remove" in out
    with project.write() as tx:
        t = tx.require("T-0002")
        fail = {**t["tests"][-1], "commit": t["merge_commit"], "outcome": "fail", "at": "2099-01-01T00:00:00Z"}
        tx.update("T-0002", {"tests": [*t["tests"], fail]})
    assert "merge-failed" in types(project, S)
    assert "git worktree remove" not in "\n".join(tasks.worktree_hint(project, "T-0002"))


def test_every_result_read_from_the_worktree_is_listed(project, rl, monkeypatch):
    """Finding 3: no file is left out of the cleanup hint."""
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    ok(rl("task", "accept", "T-0002", who=S))
    files = [f"out/{n}.bin (RES-{n:04d}, blake2b:{n})" for n in range(12)]
    monkeypatch.setattr(tasks, "_results_in", lambda *a: (files, files[:10]))
    text = "\n".join(tasks.worktree_hint(project, "T-0002"))
    assert all(f in text for f in files) and "all 12" in text and "all 10" in text


def test_redispatch_after_a_new_revision_judges_the_new_tests(project, rl):
    """Finding 5: a test of revision 1's command does not clear revision 2 sealed at the same commit."""
    flow.dispatched(project, rl)
    with project.read() as tx:
        assert not [f for f in tx.require("T-0002").get("flags") or [] if f["code"] == "untested"]
    ok(rl("task", "claim", "T-0002", who=S))
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", "false", "--reason", "stricter", who=S))
    ok(rl("task", "dispatch", "T-0002", who=S))
    assert [f["about"]["kind"] for f in untested(project, "T-0002")] == ["dispatch"]


@pytest.mark.parametrize("recorded", [True, None])
def test_an_interrupted_contained_acceptance_finishes_as_contained(project, rl, recorded):
    """Finding 9: the mainline held the delivery; finishing after an interruption moves nothing and owes nothing
    (recorded: the decision kept with the merge commit; None: an older record, judged from the commit)."""
    prep(project, rl)
    root = project.project.root
    tip = gitops.head(project.project, "T-0002")
    git(root, "merge", "-q", "--ff-only", tip)  # the mainline holds the delivery already
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    with project.write() as tx:  # interrupted after the merge commit was recorded
        tx.update("T-0002", {"merge_state": "merging", "merge_commit": tip, "merge_contained": recorded})
    out = ok(rl("task", "accept", "T-0002", who=S))
    said = "holds the delivery already" if recorded else "on the mainline already"  # None: the records do not say
    assert said in out and not untested(project, "T-0002")
    assert "merge-check" not in types(project, S) and git(root, "rev-parse", "HEAD") == tip


# -- recheck of 3413a0d -------------------------------------------------------------------------------------------


def test_a_contained_acceptance_on_an_ordinary_merge_suggests_no_revert(project, rl):
    """Recheck finding 1: the target held the delivery; its tip is a merge of something else."""
    prep(project, rl, check="test ! -f f.txt")
    root, branch = route_of(project)
    tip = gitops.head(project.project, "T-0002")
    git(root, "checkout", "-q", "-b", "topic")
    (root / "unrelated.txt").write_text("x\n")
    git(root, "add", "unrelated.txt")
    git(root, "commit", "-qm", "topic")
    git(root, "checkout", "-q", branch)
    git(root, "merge", "-q", "--no-ff", tip, "-m", "task in")
    git(root, "merge", "-q", "--no-ff", "topic", "-m", "topic in")
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "holds the delivery already" in out
    with project.write() as tx:
        t = tx.require("T-0002")
        fail = {"commit": t["merge_commit"], "command": "test ! -f f.txt", "outcome": "fail", "design": None,
                "at": "2099-01-01T00:00:00Z", "by": S, "detail": "x"}
        tx.update("T-0002", {"tests": [*(t.get("tests") or []), fail]})
    from smooth_research import inbox
    with project.read() as tx:
        [item] = [i for i in inbox.for_recipient(tx, project.project.config, S) if i.type == "merge-failed"]
    assert "revert -m" not in item.cmd and "no merge of it to revert" in item.cmd


def test_the_first_failure_at_an_unflagged_merge_wakes_its_acceptor_and_shows_on_the_check(project, rl):
    """Recheck finding 5: passes on the delivery (one parent), fails on the merge commit (two)."""
    check = 'test "$(git rev-list --parents -n 1 HEAD | wc -w)" -lt 3'
    prep(project, rl, check=check)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    move_target(project)
    ok(rl("task", "accept", "T-0002", who=S))
    with project.write() as tx:  # as if accepted on a same-tree pass: no untested flag
        t = tx.require("T-0002")
        tx.update("T-0002", {"flags": [f for f in t.get("flags") or [] if f["code"] != "untested"]})
    code, out, err = rl("--json", "task", "test", "T-0002", who=R)
    result = json.loads(out)
    assert result["passed"] is False and result.get("wake") == [S]
    assert "FAILED on the route's branch" in ok(rl("task", "check", "T-0002", who=S))


def test_an_older_record_of_a_contained_acceptance_is_read_from_its_event(project, rl):
    """Recheck finding 8: a merge on the target whose first parent is the delivery is not taken for an acceptance's."""
    prep(project, rl)
    root, branch = route_of(project)
    d = gitops.head(project.project, "T-0002")
    x = move_target(project)
    git(root, "checkout", "-q", "--detach", d)
    git(root, "merge", "-q", "--no-ff", x, "-m", "merge the route into the delivery")
    m = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", branch)
    git(root, "merge", "-q", "--ff-only", m)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    with project.write() as tx:
        tx.update("T-0002", {"merge_state": "merging", "merge_commit": m, "merge_contained": None, "merge_into": branch})
        tx.event("task.merging", "T-0002", f"merge commit {m[:12]} of delivery {d[:12]} (the route's branch {branch} holds "
                                           "the delivery)")
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "holds the delivery already" in out and not untested(project, "T-0002")


def test_a_result_whose_copies_differed_at_import_is_in_the_cleanup_hint(project, rl):
    """Recheck finding 2: the task's copy of an ambiguous artifact is listed."""
    flow.delivered(project, rl)
    with project.write() as tx:
        res = tx.all("Result")[0]
        v = [{"path": "out/mixed.bin", "check": "ambiguous_locally",
              "copies": [{"at": "project", "local_digest": "blake2b:aaa"},
                         {"at": "task", "local_digest": "blake2b:bbb"}]}]
        tx.update(res["id"], {"verification": [*(res.get("verification") or []), *v]})
    ok(rl("task", "accept", "T-0002", who=S))
    text = "\n".join(tasks.worktree_hint(project, "T-0002"))
    assert "out/mixed.bin blake2b:bbb" in text and "copies differed at import" in text


def test_a_dispatch_flag_is_settled_only_by_a_pass_of_the_design_it_sealed(project, rl):
    """Recheck finding 7."""
    flow.dispatched(project, rl)
    ok(rl("task", "claim", "T-0002", who=S))
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", "false", "--reason", "r2", who=S))
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "claim", "T-0002", who=S))
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", "true", "--reason", "r3", who=S))
    ok(rl("task", "dispatch", "T-0002", who=S))
    out = json.loads(ok(rl("--json", "task", "test", "T-0002", who=R)))
    assert out["passed"] is True  # revision 3's `true` ran and passed
    shown = ok(rl("show", "T-0002"))
    line = next(x for x in shown.splitlines() if "`false`" in x)
    assert "settled" not in line


def test_an_older_dispatch_flag_is_settled_only_by_its_own_command(project, rl):
    """Final recheck, finding 5: a flag without about (schema 6) names its command in the text."""
    flow.dispatched(project, rl)
    with project.write() as tx:
        t = tx.require("T-0002")
        old = {"code": "untested", "text": f"no passing test of `false` at {t['design_commit'][:12]} is recorded",
               "by": S, "at": "2026-11-20T00:00:00Z"}
        tx.update("T-0002", {"flags": [*(t.get("flags") or []), old]})
    shown = ok(rl("show", "T-0002"))
    line = next(x for x in shown.splitlines() if "`false`" in x)
    assert "settled" not in line


def test_a_merge_the_records_cannot_place_gets_no_revert_command(project, rl):
    """Final recheck, finding 7: an older record without the decision or its event: look before reverting."""
    from smooth_research import inbox
    prep(project, rl, check="test ! -f f.txt")
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    move_target(project)
    ok(rl("task", "accept", "T-0002", who=S))
    with project.write() as tx:
        tx.update("T-0002", {"merge_contained": None})
        for e in tx.all("Event", entity_id="T-0002"):
            if e["type"] == "task.merging":
                tx.update(e["id"], {"summary": "candidate of an older format"})
    rl("task", "test", "T-0002", who=S)  # fails: f.txt is on the route's branch
    with project.read() as tx:
        [item] = [i for i in inbox.for_recipient(tx, project.project.config, S) if i.type == "merge-failed"]
    assert "revert -m" not in item.cmd and "look before reverting" in item.cmd
    assert "revert the merge" not in item.ask
