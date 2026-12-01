"""The paths a pack gives are the ones that open from where its session works (design 12-01, G1): the project's shared
files from the main checkout, in full; what a task made from that task's own checkout."""

from __future__ import annotations

import re
from pathlib import Path

import flow
from conftest import git
from flow import ok

from smooth_research import gitops

S = "scientist-H1"


def test_the_scientists_pack_gives_the_projects_shared_files_in_full_and_they_open_from_its_worktree(project, rl):
    flow.approved(project, rl)  # constraints written to the main checkout, uncommitted: the worktree does not have them
    wt = gitops.checkout_in(project.project, "T-0001")
    assert not (wt / "docs" / "constraints.md").exists()
    pack = ok(rl("pack", who=S))
    cons = re.search(r"constraints: (\S+)", pack).group(1)
    source = re.search(r"source: (\S+)", pack).group(1)
    assert Path(cons) == project.project.root / "docs" / "constraints.md" and Path(cons).is_absolute()
    assert Path(source) == project.project.root / "docs" / "plan.md" and Path(source).is_absolute()
    for path in (cons, source):  # as the session reads them, whatever its working directory is
        assert Path(path).is_file()


def test_a_missing_shared_file_is_said_to_be_missing(project, rl):
    flow.approved(project, rl)
    (project.project.root / "docs" / "constraints.md").unlink()
    assert re.search(r"constraints: \S+ \(not found\)", ok(rl("pack", who=S)))


def test_an_output_of_a_task_the_work_depends_on_is_the_delivered_file_and_its_checkout_copy_only_while_it_is_the_same(
        project, rl):
    flow.dispatched(project, rl)
    for arm in ("single", "mean3"):
        flow.run_arm(project, rl, arm)
    wt = flow.worktree(project, "T-0002")
    git(wt, "add", "research/work/T-0002")
    git(wt, "commit", "-qm", "results")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", "--outputs",
          "research/work/T-0002/mean3-0.json", who="researcher-T-0002"))
    ok(rl("task", "create", "--kind", "execute", "--title", "after", "--experiment", "E-0001", "--depends-on", "T-0002",
          "--estimate", "0.02 cpu·h", who=S))  # T-0003 waits on T-0002, whose output is in T-0002's checkout
    delivered = flow.head(project, "T-0002")
    pack = ok(rl("pack", who="researcher-T-0003"))
    mine = gitops.checkout_in(project.project, "T-0002") / "research/work/T-0002/mean3-0.json"
    assert f"git show {delivered[:12]}:./research/work/T-0002/mean3-0.json" in pack  # what was delivered, by its commit
    assert f"the same file in T-0002's checkout: {mine}" in pack and mine.is_file()
    # the producer's worktree goes on (another analysis of the same output): its file is not what was delivered any more
    mine.write_text('{"abs_error": 9.75}\n')
    git(wt, "commit", "-qam", "redone")
    later = ok(rl("pack", who="researcher-T-0003"))
    assert f"git show {delivered[:12]}:./research/work/T-0002/mean3-0.json" in later
    assert "the same file in T-0002's checkout" not in later and str(mine) not in later  # not offered as the delivered one
    shown = git(wt, "show", f"{delivered[:12]}:./research/work/T-0002/mean3-0.json")
    assert "9.75" not in shown  # and the command it gives reads the delivered file


def test_a_decision_that_decides_several_hypotheses_of_the_chain_is_one_line_of_the_scientists_pack(project, rl):
    flow.approved(project, rl)
    with project.write() as tx:  # the route decision of the tree decides the hypothesis and, here, a second one under it
        h2 = tx.next_id("Hypothesis")
        tx.create("Hypothesis", {"id": h2, "label": "H1.1", "title": "tails", "statement": "s", "purpose": "p",
                                 "evidence_status": "untested", "disposition": "active", "revision": 1})
        tx.link("derived_from", h2, "H-0001", primary=True)
        tx.link("decides", "D-0001", h2, revision=1)
        tx.link("targets", "T-0001", h2)
    pack = ok(rl("pack", who=S))
    assert pack.count("D-0001 [route/final") == 1
