"""A recorded tree with nothing active has its candidates in the items of whoever handles them (design 2026-12-01, C3):
the user for a doubt still open, the coordinator for a candidate nobody doubts, nobody for one put off; the tree builder is
told what is true."""

import json

import flow
import pytest
from flow import ok

from smooth_research import tree as tree_draft

C = "coordinator"

COMPETING = """\
why: Two explanations compete; neither is the plan's main claim.
hypotheses:
  - key: a
    kind: competing
    title: Explanation A
    statement: the effect is A
    purpose: whether A explains it
    source: docs/plan.md § Averaging
    tier: low
  - key: b
    kind: competing
    title: Explanation B
    statement: the effect is B
    purpose: whether B explains it
    source: docs/plan.md § Averaging
    tier: low
"""

DOUBTED = """\
why: The only hypothesis may not be new.
hypotheses:
  - key: main
    kind: main
    title: Averaging helps
    statement: mean of 3 beats 1
    purpose: whether averaging is worth it
    source: docs/plan.md § Averaging
    tier: low
    doubt:
      lack: novelty
      basis: a textbook says so
      options: test it anyway | leave it out
"""


def kinds(project, who):
    return {i.type: i for i in flow.items(project, who)}


def test_competing_explanations_only_the_coordinator_gets_an_item_and_the_printed_commands_work(project, rl):
    flow.tree(project, rl, COMPETING)
    items = [i for i in flow.items(project, C) if i.type == "candidate-ready"]
    assert sorted(i.subject for i in items) == ["H-0001", "H-0002"]
    assert not [i for i in flow.items(project, "user") if i.type == "candidate-doubt"]
    one = items[0]
    assert "rl task create --kind hypothesis --targets " + one.subject in one.cmd and "rl task release T-x" in one.cmd
    # the commands the item prints do what it says: a task for one, a deferral for the other
    ok(rl("phase", "create", "--title", "P", who=C))
    out = ok(rl("task", "create", "--kind", "hypothesis", "--targets", one.subject, "--priority", "1", "--reason", "first",
                "--envelope", "about 1 cpu·h", who=C))
    task = json.loads(ok(rl("--json", "task", "list", who=C)))["tasks"][0]["id"]
    ok(rl("task", "release", task, who=C))
    other = items[1].subject
    ok(rl("hypothesis", "defer", other, "--reason", "after the first", who=C))
    left = [i.subject for i in flow.items(project, C) if i.type == "candidate-ready"]
    assert left == []  # one is being tested (the tree's usual path from here), the other is put off: nobody's


def test_the_hypothesis_keep_and_drop_commands_refuse_a_candidate_with_no_doubt(project, rl):
    """What the old text invited: keep|drop only settles a doubt, so the item must not send the coordinator there."""
    flow.tree(project, rl, COMPETING)
    code, _, err = rl("hypothesis", "keep", "H-0001", "--answer", "go on", who=C)
    assert code == 1 and "no novelty or feasibility doubt to settle" in err


def test_a_candidate_with_an_open_doubt_is_the_users_and_the_coordinator_records_their_word(project, rl):
    flow.tree(project, rl, DOUBTED, constraints=flow.CONSTRAINTS)
    mine = [i for i in flow.items(project, "user") if i.type == "candidate-doubt"]
    assert [i.subject for i in mine] == ["H-0001"] and "keep|drop H-0001" in mine[0].cmd
    assert "textbook" in mine[0].note
    assert not [i for i in flow.items(project, C) if i.type in ("candidate-ready", "tree-recorded")]  # not the coordinator's yet
    ok(rl("hypothesis", "keep", "H-0001", "--answer", "test it anyway", who=C))  # their words, recorded by the coordinator
    assert not [i for i in flow.items(project, "user") if i.type == "candidate-doubt"]
    assert [i for i in flow.items(project, C) if i.type == "tree-recorded"]  # now it is active: the usual item


def test_a_deferred_or_dropped_candidate_is_nobodys(project, rl):
    flow.tree(project, rl, COMPETING)
    ok(rl("hypothesis", "defer", "H-0001", "--reason", "not now", who=C))
    assert [i.subject for i in flow.items(project, C) if i.type == "candidate-ready"] == ["H-0002"]
    ok(rl("hypothesis", "defer", "H-0002", "--reason", "not now either", who=C))
    assert not [i for i in flow.items(project, C) if i.type == "candidate-ready"]


@pytest.mark.parametrize("draft, fragment", [
    (flow.DRAFT, "the coordinator schedules its hypotheses now"),
    (COMPETING, "no hypothesis is active: the coordinator chooses which candidate to test"),
    (DOUBTED, "wait for the user's decision on the doubt"),
])
def test_the_tree_builder_is_told_what_is_true_of_who_schedules(project, rl, draft, fragment):
    path = tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(draft, encoding="utf-8")
    tree_draft.constraints_draft(project.project).write_text(flow.CONSTRAINTS, encoding="utf-8")
    ok(rl("tree", "check", who="tree-builder"))
    code, out, err = rl("--json", "tree", "record", "--approval", "approve", who="tree-builder")
    assert code == 0, err
    [line] = json.loads(out)["next"][-1:]
    assert fragment in line and "your work is done" in line
