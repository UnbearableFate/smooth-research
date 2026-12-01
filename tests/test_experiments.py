"""Changing an experiment (design 12-01, F6): a new title or estimate is no change of design."""

from __future__ import annotations

import flow
from flow import ok

from smooth_research import research

S = "scientist-H1"


def test_a_title_or_an_estimate_leaves_the_sealed_design_as_it_is_and_a_design_field_makes_a_new_revision(project, rl):
    flow.dispatched(project, rl)  # E-0001 is sealed with the task's dispatch
    with project.read() as tx:
        before = tx.require("E-0001")
        key = research.design_key(before)
    assert before["design_commit"] and before["revision"] == 1
    out = ok(rl("experiment", "set", "E-0001", "--title", "Sim, renamed", "--estimate", "2 cpu·h", who=S))
    assert "only: the design, its revision and its seal are unchanged" in out
    with project.read() as tx:
        after = tx.require("E-0001")
        assert research.design_key(after) == key
    assert after["title"] == "Sim, renamed" and after["estimate"] == "2 cpu·h"
    for field in ("revision", "edit_seq", "design_commit", "sealed_at", "manifest_digest"):
        assert after.get(field) == before.get(field), field  # revision, edit count and seal are as they were
    assert after["manifest"] == before["manifest"]
    # a design field still needs its reason and makes a new revision, unsealed, as before
    code, _, err = rl("experiment", "set", "E-0001", "--question", "is mean3 better on tails?", who=S)
    assert code == 1 and "give --reason" in err
    out = ok(rl("experiment", "set", "E-0001", "--question", "is mean3 better on tails?", "--reason", "narrower",
                who=S))
    assert "new revision" in out
    with project.read() as tx:
        revised = tx.require("E-0001")
    assert revised["revision"] == 2 and not revised.get("design_commit")
    assert revised["edit_seq"] == before["edit_seq"] + 1  # a design edit counts
    # both at once is a design change
    ok(rl("experiment", "set", "E-0001", "--title", "again", "--semantic-tests", "true", "--reason", "x", who=S))
    with project.read() as tx:
        assert tx.require("E-0001")["edit_seq"] == before["edit_seq"] + 2
