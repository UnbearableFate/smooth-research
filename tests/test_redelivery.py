"""A delivery that is not accepted yet is replaced by the next one, and every delivery stays whole (design 12-01, D1);
the outputs of a delivery are those of its commit (D1b); why a merge did not happen is told as it was (D3); the two
facts of a merge check stay apart (D4)."""

from __future__ import annotations

import json
from pathlib import Path

import flow
import pytest
from conftest import git
from flow import ok

from smooth_research import gitops, refs, snapshot, tasks
from smooth_research.project import find_project
from smooth_research.store import Store
from smooth_research.util import RLError

S = "scientist-H1"
R = "researcher-T-0002"
FIRST = ("research/work/T-0002/mean3-0.json",)
SECOND = ("research/work/T-0002/single-0.json", "research/work/T-0002/notes.md")


def route_of(project):
    """T-0002's merge target (design 2026-12-08, 3.2): the route's branch, which the scientist's worktree T-0001 has
    checked out, and its name."""
    return flow.worktree(project, "T-0001"), gitops.branch_name(project.project, "T-0001")


def conflicting_mainline(project) -> None:
    """The target goes on with a file of its own that the delivery also has (the route's branch here)."""
    root, _ = route_of(project)
    (root / "src" / "avg").mkdir(parents=True, exist_ok=True)
    (root / "src" / "avg" / "sim.py").write_text("# the mainline's own sim\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "mainline sim")


def task(project, tid="T-0002") -> dict:
    with project.read() as tx:
        return tx.require(tid)


def delivered_once(project, rl) -> str:
    """flow.delivered with the first delivery's limits and a single output; returns its commit."""
    flow.dispatched(project, rl)
    res = [flow.run_arm(project, rl, "single"), flow.run_arm(project, rl, "mean3")]
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "mean3 error lower", "--level", "diagnostic",
          "--results", ",".join(res), who=R))
    wt = flow.worktree(project, "T-0002")
    git(wt, "add", "research/work/T-0002")
    git(wt, "commit", "-qm", "results")
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "mean3 lowers the error (EV-0001)", "--limitations",
          "one seed", "--outputs", FIRST[0], "--note", "first try", who=R))
    return flow.head(project, "T-0002")


def test_a_conflict_the_mainline_merged_in_and_a_second_delivery_that_is_accepted(project, rl):
    first = delivered_once(project, rl)
    conflicting_mainline(project)
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "NOT merged" in out and "rl task deliver replaces this delivery" in out
    assert task(project)["merge_state"] == "conflict" and task(project)["state"] == "delivered"
    # the researcher merges the mainline into the branch, tests, and delivers again: no return needed
    wt = flow.worktree(project, "T-0002")
    git(wt, "merge", "-q", "-X", "ours", route_of(project)[1], "-m", "merge the route's branch")
    (wt / "research" / "work" / "T-0002" / "notes.md").write_text("two seeds, both arms\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "notes")
    ok(rl("task", "test", "T-0002", who=R))
    second = flow.head(project, "T-0002")
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "mean3 lowers the error on two seeds (EV-0001)",
                "--limitations", "two seeds, 300 draws, no tails", "--outputs", ",".join(SECOND), "--reusable",
                "per-arm errors and the notes", "--note", "merged the mainline", who=R))
    assert "replacing its earlier delivery" in out
    t = task(project)
    assert t["state"] == "delivered" and not t.get("merge_state") and t["delivered_commit"] == second
    assert t["limitations"] == "two seeds, 300 draws, no tails" and [o["path"] for o in t["outputs"]] == list(SECOND)
    one, two = t["deliveries"]
    assert (one["n"], two["n"]) == (1, 2)
    assert one["commit"] == first and one["limitations"] == "one seed" and one["state_note"] == "first try"
    assert one["conclusion"] == "mean3 lowers the error (EV-0001)" and one["by"] == R
    assert [o["path"] for o in one["outputs"]] == list(FIRST) and "reusable" not in one["outputs"][0]
    assert two["commit"] == second and two["state_note"] == "merged the mainline" and two["by"] == R
    assert [o["path"] for o in two["outputs"]] == list(SECOND) and two["outputs"][1]["reusable"] == "per-arm errors and the notes"
    with project.read() as tx:  # an output of the first delivery, that the second does not list, is still registered
        assert refs.check(tx, project.project, [FIRST[0], SECOND[0]]) == [FIRST[0], SECOND[0]]
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "accepted" in out and task(project)["state"] == "accepted"
    assert gitops.is_ancestor(project.project, second, git(route_of(project)[0], "rev-parse", "HEAD"))


def test_a_task_that_has_been_accepted_is_not_delivered_again(project, rl):
    delivered_once(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    code, _, err = rl("task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "x", who=R)
    assert code == 3 and "accepted" in err and len(task(project)["deliveries"]) == 1


def test_a_delivery_replaced_before_any_acceptance_is_news_again_to_the_one_who_accepts(project, rl):
    delivered_once(project, rl)

    def conclusion_keys():
        return [i.key() for i in flow.items(project, S) if i.type == "task-conclusion"]
    before = conclusion_keys()
    assert len(before) == 1
    ok(rl("task", "deliver", "T-0002", "--conclusion", "better", "--limitations", "none", "--outputs", FIRST[0], who=R))
    after = conclusion_keys()
    assert len(after) == 1 and after != before  # the key carries the task's revision: told again


def test_the_first_delivery_of_a_task_delivered_before_schema_9_is_kept_when_it_is_replaced(tmp_path, rl, monkeypatch):
    frozen = Path(__file__).parent / "fixtures" / "projects" / "schema-8-delivered"
    target = tmp_path / "repo"
    out = snapshot.restore(str(frozen), str(target))
    assert out["problems"] == []
    monkeypatch.chdir(target)
    git(target, "init", "-q", "-b", "main")
    (target / ".gitignore").write_text("research/state/\n")
    git(target, "add", "-A")
    git(target, "commit", "-qm", "restored")
    store = Store(find_project(), "test")
    with store.read() as tx:
        old = tx.require("T-0002")
        assert old["state"] == "delivered" and not old.get("deliveries")  # schema 8: the delivery is in the fields
    old_outputs = [o["path"] for o in old["outputs"]]
    assert len(old_outputs) == 2 and "reusable" in old["outputs"][0]
    # the researcher's worktree is made again and delivers again (a new commit, new outputs)
    branch, wt = gitops.make_worktree(store.project, "T-0002")
    assert branch == "sr/T-0002" and wt == store.project.worktrees_dir / "T-0002"  # a project from before: no project id in it
    (wt / "research" / "work" / "T-0002").mkdir(parents=True, exist_ok=True)
    (wt / "research" / "work" / "T-0002" / "redo.json").write_text("{}\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "redo")
    ok(rl("task", "deliver", "T-0002", "--conclusion", "redone", "--limitations", "none", "--outputs",
          "research/work/T-0002/redo.json", who=R))
    with store.read() as tx:
        t = tx.require("T-0002")
        first, second = t["deliveries"]
        assert first["commit"] == old["delivered_commit"] and first["at"] == old["delivered_at"]
        assert first["conclusion"] == old["conclusion"] and first["limitations"] == old["limitations"]
        assert first["state_note"] == old["state_note"] and first["outputs"] == old["outputs"]
        assert first["by"] == R  # told by the delivery's event
        assert second["commit"] == gitops.head(store.project, "T-0002") and second["by"] == R
        assert refs.check(tx, store.project, old_outputs) == old_outputs  # the replaced delivery's outputs still count
    assert t["limitations"] == "none" and t["conclusion"] == "redone"
    shown = ok(rl("show", "T-0002"))
    assert "redone" in shown


def test_an_acceptance_that_moved_the_mainline_before_it_was_interrupted_is_finished_by_the_next_delivery(project, rl):
    delivered_once(project, rl)
    t = task(project)
    delivered = t["delivered_commit"]
    root = project.project.root
    ok(rl("task", "create", "--kind", "execute", "--title", "after", "--experiment", "E-0001", "--depends-on", "T-0002",
          "--estimate", "0.02 cpu·h", who=S))  # T-0003 waits on T-0002
    t = task(project)
    git(root, "merge", "-q", "--no-ff", delivered, "-m", "the acceptance's merge")  # the mainline moved ...
    merged = git(root, "rev-parse", "HEAD")
    with project.write() as tx:  # ... and the record never said so: merging, with the merge commit
        tx.update("T-0002", {"merge_state": "merging", "merge_commit": merged, "merge_contained": False,
                             "revision": t["revision"] + 1})
    out = json.loads(ok(rl("--json", "task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "x", who=R)))
    assert out["not_delivered"] is True and "Your delivery was NOT made" in out["summary"] and "new work" in out["summary"]
    t = task(project)
    assert t["state"] == "accepted" and t["merge_commit"] == merged and len(t["deliveries"]) == 1
    assert "T-0003 waits on nothing now" in out["summary"] and "scientist-H1" in out["wake"]  # what an acceptance hands on


def test_an_acceptance_that_never_moved_the_mainline_is_replaced_by_the_new_delivery(project, rl):
    delivered_once(project, rl)
    t = task(project)
    wt = flow.worktree(project, "T-0002")
    (wt / "research" / "work" / "T-0002" / "late.txt").write_text("late\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "late")
    later = flow.head(project, "T-0002")
    with project.write() as tx:  # an acceptance began: its merge commit is recorded, and the mainline never moved to it
        tx.update("T-0002", {"merge_state": "merging", "merge_commit": later, "merge_contained": False,
                             "revision": t["revision"] + 1})
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "better", "--limitations", "x", "--outputs",
                "research/work/T-0002/late.txt", who=R))
    t = task(project)
    assert "replacing" in out and t["state"] == "delivered" and not t.get("merge_state") and not t.get("merge_commit")
    assert len(t["deliveries"]) == 2 and t["delivered_commit"] == later


# -- D1b: the outputs of the delivered commit ---------------------------------------------------------------------


def test_an_output_is_checked_in_the_delivered_commit_not_in_the_worktree_of_a_moment_later(project, rl, monkeypatch):
    flow.dispatched(project, rl)
    wt = flow.worktree(project, "T-0002")
    flow_head = gitops.head(project.project, "T-0002")
    (wt / "research" / "work" / "T-0002").mkdir(parents=True, exist_ok=True)
    (wt / "research" / "work" / "T-0002" / "late.json").write_text("{}\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "the output, one commit too late")
    ok(rl("task", "test", "T-0002", who=R))
    monkeypatch.setattr(gitops, "head", lambda project_, tid: flow_head)  # the head was read before the output was committed
    code, _, err = rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", "--outputs",
                      "research/work/T-0002/late.json", who=R)
    assert code == 1 and "not in the delivered commit" in err and flow_head[:12] in err


def test_a_path_that_is_not_in_the_commit_or_names_another_file_than_it_says_is_not_an_output(project, rl):
    flow.dispatched(project, rl)
    head = gitops.head(project.project, "T-0002")
    here = project.project
    assert gitops.missing_in_commit(here, head, ["src/avg/sim.py", "src/avg"]) == []  # a file, a directory
    assert gitops.missing_in_commit(here, head, ["nope.txt", "src/avg/nope.py"]) == ["nope.txt", "src/avg/nope.py"]
    # a pathspec magic is a file name here: ":(top)smooth-research.yaml" is not smooth-research.yaml
    assert gitops.missing_in_commit(here, head, [":(top)src/avg/sim.py", "../outside", "/etc/passwd", "", "."]) == [
        ":(top)src/avg/sim.py", "../outside", "/etc/passwd", "", "."]
    assert gitops.missing_in_commit(here, head, ["./src//avg/sim.py", "src/avg/"]) == []  # written another way, the same


# -- D3: why a merge did not happen ------------------------------------------------------------------------------


def test_git_that_cannot_make_a_merge_is_not_a_conflict_of_the_task(project, rl):
    delivered_once(project, rl)
    with pytest.raises(RLError) as exc:
        gitops.merge_candidate(project.project, "T-0002", "0" * 40)
    assert exc.value.code == "INVALID" and "could not compute the merge" in exc.value.message
    assert not task(project).get("merge_state")


def test_a_target_that_moved_while_the_merge_was_made_is_merged_again_once(project, rl, monkeypatch):
    delivered_once(project, rl)
    root, _ = route_of(project)
    real = gitops.move_target
    calls = []

    def moved_first(project_, commit, target=None):  # another acceptance (or the scientist) moves it just before this one
        if not calls:
            calls.append(1)
            (root / "meanwhile.txt").write_text("the route's branch went on\n")
            git(root, "add", "meanwhile.txt")
            git(root, "commit", "-qm", "meanwhile")
        calls.append(2)
        return real(project_, commit, target)
    monkeypatch.setattr(gitops, "move_target", moved_first)
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "accepted and merged" in out and calls == [1, 2, 2]
    assert (root / "meanwhile.txt").exists() and (root / "research" / "work" / "T-0002" / "mean3-0.json").exists()
    with project.read() as tx:
        said = [e["summary"] for e in tx.events("task.merging", "T-0002")]
    assert len(said) == 2 and "made again" in said[1]


def test_a_worktree_that_refuses_the_fast_forward_says_where_to_look(project, rl):
    delivered_once(project, rl)
    root, branch = route_of(project)
    # a tracked file the merge changes, edited and not committed in the route's worktree
    (root / "src" / "avg").mkdir(parents=True, exist_ok=True)
    (root / "src" / "avg" / "arms.yaml").write_text("mine\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "arms on the route's branch")
    wt = flow.worktree(project, "T-0002")
    git(wt, "merge", "-q", "-X", "ours", branch, "-m", "merge")
    (wt / "src" / "avg" / "arms.yaml").write_text("the branch's\n")
    git(wt, "commit", "-qam", "arms on the branch")
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", "--outputs", FIRST[0], who=R))
    (root / "src" / "avg" / "arms.yaml").write_text("edited in the route's worktree, not committed\n")
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "the route's branch" in out and "did not move" in out and f"checked out in {root}" in out
    assert "Commit or stash what is in the way in that worktree" in out
    t = task(project)
    assert t["state"] == "delivered" and t["merge_state"] == "conflict"
    git(root, "checkout", "--", "src/avg/arms.yaml")  # cleaned: the acceptance goes through
    assert "accepted and merged" in ok(rl("task", "accept", "T-0002", who=S))


# -- D4: two facts, kept apart ----------------------------------------------------------------------------------


def test_a_failing_test_after_an_acceptance_that_moved_nothing_does_not_suggest_taking_a_merge_back(project, rl):
    delivered_once(project, rl)
    t = task(project)
    root, _ = route_of(project)
    git(root, "merge", "-q", "--no-ff", t["delivered_commit"], "-m", "the scientist merged it")  # the route's branch has it
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "holds the delivery already" in out
    with project.write() as tx:
        t = tx.require("T-0002")
        command, design = tasks.test_target(tx, t)
        fail = {"commit": t["merge_commit"], "command": command, "outcome": "fail", "design": design,
                "at": "2099-01-01T00:00:00Z", "by": S, "detail": "x"}
        tx.update("T-0002", {"tests": [*(t.get("tests") or []), fail]})
    [item] = [i for i in flow.items(project, S) if i.type == "merge-failed"]
    assert "did not move the route's branch" in item.ask and "take the change back" not in item.ask
    assert "no merge of it to revert" in item.cmd and "revert -m" not in item.cmd


class Killed(BaseException):
    """A process that dies (not an error the commands catch)."""


def test_a_candidate_made_again_is_recorded_before_the_target_moves_to_it(project, rl, monkeypatch):
    delivered_once(project, rl)
    root, _ = route_of(project)
    real, calls = gitops.move_target, []

    def moved_then_killed(project_, commit, target=None):
        calls.append(commit)
        if len(calls) == 1:  # the scientist commits on the route's branch just before the first fast-forward
            (root / "meanwhile.txt").write_text("the route's branch went on\n")
            git(root, "add", "meanwhile.txt")
            git(root, "commit", "-qm", "meanwhile")
            return real(project_, commit, target)  # it fails: the target moved
        real(project_, commit, target)  # the second fast-forward succeeds ...
        raise Killed()  # ... and the process dies before it records anything more
    monkeypatch.setattr(gitops, "move_target", moved_then_killed)
    with pytest.raises(Killed):
        rl("task", "accept", "T-0002", who=S)
    monkeypatch.setattr(gitops, "move_target", real)
    second = calls[1]
    assert git(root, "rev-parse", "HEAD") == second  # the route's branch is at the candidate made again
    t = task(project)
    assert t["merge_state"] == "merging" and t["merge_commit"] == second and t["merge_contained"] is False
    assert t["merge_into"] == route_of(project)[1]  # recorded with the commit: the next command finishes it there
    out = ok(rl("task", "accept", "T-0002", who=S))  # the next command finishes what the record names
    assert "accepted and merged" in out and "[untested]" in out  # the merge commit holds a file no test covered
    t = task(project)
    assert t["state"] == "accepted" and t["merge_commit"] == second
    assert [f["about"]["commit"] for f in t["flags"] if f["code"] == "untested"][-1] == second
    assert (root / "meanwhile.txt").exists() and (root / "research" / "work" / "T-0002" / "mean3-0.json").exists()


def test_the_commit_an_acceptance_makes_is_not_counted_as_one_it_left_out(project, rl):
    delivered_once(project, rl)
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "accepted and merged" in out and "commit(s)" not in out  # the branch follows the merge commit: nothing is left out
    wt = flow.worktree(project, "T-0002")
    assert git(wt, "rev-parse", "HEAD") == git(route_of(project)[0], "rev-parse", "HEAD")


# -- review point 3 (first round): a scientist's delivery keeps what it is given, an output is kept by its plain name -----


def test_a_hypothesis_task_delivered_with_limits_and_outputs_keeps_them(project, rl):
    flow.approved(project, rl)  # T-0001, the hypothesis task, is S's
    wt = flow.worktree(project, "T-0001")
    (wt / "research" / "work" / "T-0001").mkdir(parents=True, exist_ok=True)
    (wt / "research" / "work" / "T-0001" / "model.md").write_text("the model\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "model notes")
    ok(rl("task", "deliver", "T-0001", "--conclusion", "averaging helps", "--limitations", "small cohort",
          "--outputs", "research/work/T-0001/model.md", "--reusable", "model notes", "--note", "start", who=S))
    t = task(project, "T-0001")
    assert t["limitations"] == "small cohort" and t["outputs"] == [{"path": "research/work/T-0001/model.md",
                                                                       "reusable": "model notes"}]
    [d] = t["deliveries"]
    assert d["limitations"] == "small cohort" and d["outputs"] == t["outputs"] and d["state_note"] == "start"
    code, _, err = rl("task", "deliver", "T-0001", "--conclusion", "c", "--outputs", "research/work/T-0001/none.md", who=S)
    assert code == 1 and "not in the delivered commit" in err  # an output is checked at the commit here too


def test_an_output_is_kept_by_its_plain_name(project, rl):
    delivered_once(project, rl)
    wt = flow.worktree(project, "T-0002")
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "x", "--outputs",
                "research/work/T-0002/mistyped/../mean3-0.json,./research//work/T-0002/single-0.json/", who=R))
    t = task(project)
    assert [o["path"] for o in t["outputs"]] == ["research/work/T-0002/mean3-0.json",
                                                 "research/work/T-0002/single-0.json"]  # the names that open
    assert (wt / t["outputs"][0]["path"]).is_file()
    assert git(wt, "cat-file", "-e", f"{t['delivered_commit']}:{t['outputs'][0]['path']}") == ""
    assert gitops.output_path("a/x/../b") == "a/b" and gitops.output_path("../x") is None and gitops.output_path("/x") is None
    del out


def test_an_output_whose_path_goes_up_after_a_link_is_kept_by_the_name_the_system_opens(project, rl):
    """results/latest is a link to run-42/checkpoints: results/latest/../metrics.csv is results/run-42/metrics.csv,
    the single run's file, not results/metrics.csv, which is another file with the same name."""
    delivered_once(project, rl)
    wt = flow.worktree(project, "T-0002")
    results = wt / "research" / "work" / "T-0002" / "results"
    (results / "run-42" / "checkpoints").mkdir(parents=True)
    (results / "run-42" / "checkpoints" / "step-1.pt").write_text("w\n")
    (results / "run-42" / "metrics.csv").write_text("run42,0.2\n")
    (results / "metrics.csv").write_text("aggregate,0.8\n")
    (results / "latest").symlink_to("run-42/checkpoints")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "results and a link to the latest checkpoints")
    ok(rl("task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "x", "--outputs",
          "research/work/T-0002/results/latest/../metrics.csv,research/work/T-0002/results/latest", who=R))
    t = task(project)
    kept = [o["path"] for o in t["outputs"]]
    assert kept == ["research/work/T-0002/results/run-42/metrics.csv", "research/work/T-0002/results/latest"]
    shown = git(wt, "show", f"{t['delivered_commit']}:{kept[0]}")
    assert shown == "run42,0.2"  # the file the program wrote, in the delivered commit
    assert gitops.output_path("a/x/../b", wt) == "a/b"  # no link in the way: the plain name, as before
    assert gitops.output_path("results/latest/../../../x", wt) is None  # it leaves the directory it is relative to


def test_an_output_whose_path_leaves_the_project_through_a_link_is_not_checked_as_another_file(project, rl, tmp_path):
    """results/latest leads out of the project (a scratch directory shared with the runs): results/latest/../metrics.csv
    is the scratch file, not the repository's results/metrics.csv that the same words name without the link. One reading
    decides, and a path that does not read as a file of the project is refused, not passed by the other reading."""
    delivered_once(project, rl)
    wt = flow.worktree(project, "T-0002")
    scratch = tmp_path / "shared" / "run42"
    (scratch / "checkpoints").mkdir(parents=True)
    (scratch / "metrics.csv").write_text("run42,0.2\n")
    results = wt / "research" / "work" / "T-0002" / "results"
    results.mkdir(parents=True)
    (results / "metrics.csv").write_text("aggregate,0.8\n")
    (results / "latest").symlink_to(scratch / "checkpoints")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "results and a link out of the project")
    code, _, err = rl("task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "x", "--outputs",
                      "research/work/T-0002/results/latest/../metrics.csv", who=R)
    assert code == 1 and "no file of the project" in err and "results/latest/../metrics.csv" in err
    assert task(project)["delivered_commit"] != flow.head(project, "T-0002")  # nothing was delivered
    ok(rl("task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "x", "--outputs",
          "research/work/T-0002/results/metrics.csv", who=R))  # the repository's own file, by its own name


def test_an_output_that_goes_up_after_a_link_inside_the_project_is_the_file_the_system_opens(project, rl):
    delivered_once(project, rl)
    wt = flow.worktree(project, "T-0002")
    runs = wt / "research" / "work" / "T-0002" / "runs"
    (runs / "run42" / "ckpt").mkdir(parents=True)
    (runs / "run42" / "ckpt" / "step-1.pt").write_text("w\n")
    (runs / "metrics.csv").write_text("all,0.5\n")
    (wt / "research" / "work" / "T-0002" / "recent").symlink_to("runs/run42/ckpt")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "runs and a link to the latest checkpoints")
    ok(rl("task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "x", "--outputs",
          "research/work/T-0002/recent/../../metrics.csv", who=R))
    t = task(project)
    assert [o["path"] for o in t["outputs"]] == ["research/work/T-0002/runs/metrics.csv"]
    assert git(wt, "show", f"{t['delivered_commit']}:{t['outputs'][0]['path']}") == "all,0.5"
