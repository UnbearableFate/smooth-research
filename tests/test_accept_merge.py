"""Acceptance only merges (llm-opt bugfix design 1, tests of 8.1): no test runs at delivery or acceptance; a mainline
commit no result covers is flagged untested and its acceptor's merge check; the result that counts is chosen by one
rule; a test whose worktree changed while it ran records nothing; older merge-test requests stay idempotent."""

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


def move_mainline(project, name="main.txt") -> str:
    root = project.project.root
    (root / name).write_text("on the mainline\n")
    git(root, "add", name)
    git(root, "commit", "-qm", f"mainline {name}")
    return git(root, "rev-parse", "HEAD")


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
    move_mainline(project)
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
    move_mainline(project)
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
    move_mainline(project)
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
