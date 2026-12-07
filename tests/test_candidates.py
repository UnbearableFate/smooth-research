"""A recorded tree gives its candidates to whoever handles them (design 2026-12-01, C3; 2026-12-07, 3.2):
the user (an item) for a doubt still open, the coordinator (a row of the schedule table, no item) for a candidate nobody
doubts, nobody for one put off; the tree builder is told what is true."""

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


def test_competing_explanations_are_rows_of_the_schedule_and_the_printed_commands_work(project, rl):
    flow.tree(project, rl, COMPETING)
    assert flow.rows(project) == {"H-0001": "candidate", "H-0002": "candidate"}
    assert not [i for i in flow.items(project, C) if i.type in ("candidate-ready", "tree-recorded")]  # no item wakes
    assert not [i for i in flow.items(project, "user") if i.type == "candidate-doubt"]
    with project.read() as tx:
        rows = tree_draft.schedule_rows(tx, project.project)
    one = rows[0]
    assert "rl hypothesis defer H-0001 --reason" in one.text and "schedule it" in one.text
    # the commands the row prints do what it says: a task for one, a deferral for the other
    ok(rl("phase", "create", "--title", "P", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "first",
          "--envelope", "about 1 cpu·h", who=C))
    task = json.loads(ok(rl("--json", "task", "list", who=C)))["tasks"][0]["id"]
    ok(rl("task", "release", task, who=C))
    ok(rl("hypothesis", "defer", "H-0002", "--reason", "after the first", who=C))
    assert flow.rows(project) == {"H-0001": "task", "H-0002": "deferred"}  # one is tested, the other is put off


def test_the_hypothesis_keep_and_drop_commands_refuse_a_candidate_with_no_doubt(project, rl):
    """keep|drop only settles a doubt, so no row sends the coordinator there for a candidate nobody doubts."""
    flow.tree(project, rl, COMPETING)
    code, _, err = rl("hypothesis", "keep", "H-0001", "--answer", "go on", who=C)
    assert code == 1 and "no novelty or feasibility doubt to settle" in err


def test_a_candidate_with_an_open_doubt_is_the_users_and_the_coordinator_records_their_word(project, rl):
    flow.tree(project, rl, DOUBTED, constraints=flow.CONSTRAINTS)
    mine = [i for i in flow.items(project, "user") if i.type == "candidate-doubt"]
    assert [i.subject for i in mine] == ["H-0001"] and "keep|drop H-0001" in mine[0].cmd
    assert "textbook" in mine[0].note
    assert flow.rows(project) == {"H-0001": "doubt"}  # the schedule says it waits on the user
    ok(rl("hypothesis", "keep", "H-0001", "--answer", "test it anyway", who=C))  # their words, recorded by the coordinator
    assert not [i for i in flow.items(project, "user") if i.type == "candidate-doubt"]
    assert flow.rows(project) == {"H-0001": "ready"}  # now it is active: it can start


def test_a_doubt_is_the_users_item_whatever_else_is_going_on(project, rl):
    """No longer gated by "no hypothesis task is open and no hypothesis is active" (design 2026-12-07, 3.2)."""
    two = DOUBTED + ("  - key: other\n    kind: main\n    title: Medians help\n    statement: median of 3 beats 1\n"
                     "    purpose: whether the median is worth it\n    source: docs/plan.md § Averaging\n    tier: low\n")
    flow.tree(project, rl, two, constraints=flow.CONSTRAINTS)
    assert flow.rows(project) == {"H-0001": "doubt", "H-0002": "ready"}  # H-0002 is active and untested
    assert [i.subject for i in flow.items(project, "user") if i.type == "candidate-doubt"] == ["H-0001"]
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "1", "--reason", "now",
          "--envelope", "about 1 cpu·h", who=C))
    assert [i.subject for i in flow.items(project, "user") if i.type == "candidate-doubt"] == ["H-0001"]


def test_a_deferred_or_dropped_candidate_is_nobodys(project, rl):
    flow.tree(project, rl, COMPETING)
    ok(rl("hypothesis", "defer", "H-0001", "--reason", "not now", who=C))
    assert flow.rows(project) == {"H-0001": "deferred", "H-0002": "candidate"}
    ok(rl("hypothesis", "defer", "H-0002", "--reason", "not now either", who=C))
    assert flow.rows(project) == {"H-0001": "deferred", "H-0002": "deferred"}
    assert not [i for i in flow.items(project, C) if i.type in ("candidate-ready", "tree-recorded")]


@pytest.mark.parametrize("draft, who, fragment, row", [
    (flow.DRAFT, C, "tree-approval", {"H-0001": "ready"}),
    (COMPETING, C, "tree-approval", {"H-0001": "candidate", "H-0002": "candidate"}),
    (DOUBTED, "user", "candidate-doubt", {"H-0001": "doubt"}),
])
def test_the_tree_builder_is_told_what_is_true_of_who_schedules(project, rl, draft, who, fragment, row):
    path = tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(draft, encoding="utf-8")
    tree_draft.constraints_draft(project.project).write_text(flow.CONSTRAINTS, encoding="utf-8")
    ok(rl("tree", "check", who="tree-builder"))
    code, out, err = rl("--json", "tree", "record", "--approval", "approve", who="tree-builder")
    assert code == 0, err
    assert any("you may end your turn" in line for line in json.loads(out)["next"])
    assert any("rl tree receive D-0001" in line for line in json.loads(out)["next"])  # the coordinator's way in
    assert fragment in flow.types(project, who) and flow.rows(project) == row
