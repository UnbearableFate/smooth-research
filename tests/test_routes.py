"""Routes and stages (design 2026-12-07, 2): a route is one hypothesis with one scientist and one budget; its stages are the
scientist's own steps, kind stage, never scheduled by the coordinator. The tree prompt and the draft check are in
test_tree_stages.py; here the records, the commands, the packs and the replays."""

import json

import flow
import pytest
from flow import ok
from test_item_keys import charge, usage_items
from test_upgrade import FROZEN, restored

from smooth_research import tree as tree_draft
from smooth_research.research import open_stages, route_of, stages_of
from smooth_research.store import Store

C, S = "coordinator", "scientist-H1"
REVIEWER = "reviewer-RV-0001"


def direction(key: str, title: str) -> str:
    """One direction of the plan, P0 -> P3 with a gate each: a route and its four stages, one under the stage before."""
    out = f"""\
  - key: {key}
    kind: main
    title: {title}
    statement: {title}; supported if the last gate holds, challenged if an earlier one fails.
    purpose: whether {title} holds
    source: docs/plan.md § Averaging
    cost: about 0.05 cpu·h
    tier: low
"""
    before = key
    for n in range(4):
        out += f"""\
  - key: {key}{n}
    kind: stage
    parent: {before}
    title: P{n} of {key}
    statement: Gate {n} of {key}, passed if the estimate holds and failed if not.
    purpose: whether stage {n} passes
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
"""
        before = f"{key}{n}"
    return out


def two_directions(third: bool = False) -> str:
    """H-0001 (a) with H-0002..H-0005, H-0006 (b) with H-0007..H-0010 (and, with third, H-0011 (c) with H-0012..)."""
    return "why: two directions, each with four gated stages.\nhypotheses:\n" + direction("a", "A holds") \
        + direction("b", "B holds") + (direction("c", "C holds") if third else "")


def verdict(rl, hid: str, status: str, who: str = S) -> tuple[str, str]:
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", hid, "--status", status, "--rationale",
                         "r", "--did", "d", "--means", "m", who=who)))["id"]
    return d, ok(rl("decide", "--final", d, who=who))


def flags_of(store: Store, rid: str) -> list[str]:
    with store.read() as tx:
        return [f["code"] for f in tx.require(rid).get("flags") or []]


# -- the tree: two routes, one handoff ------------------------------------------------------------------------------------


def test_two_directions_with_four_stages_each_are_two_routes_and_one_handoff(project, rl):
    flow.tree(project, rl, draft=two_directions())
    with project.read() as tx:
        stages = [h for h in tx.all("Hypothesis") if h.get("kind") == "stage"]
        assert len(stages) == 8 and {route_of(tx, h["id"]) for h in stages} == {"H-0001", "H-0006"}
        assert [h["label"] for _, h in stages_of(tx, "H-0001")] == ["H1.1", "H1.1.1", "H1.1.1.1", "H1.1.1.1.1"]
        assert all(h["disposition"] == "active" and not h.get("tier") for h in stages)
    assert flow.types(project, C) == ["tree-approval"]  # one handoff; the stages produce no item
    assert flow.rows(project) == {"H-0001": "ready", "H-0006": "ready"}  # and the table holds the two routes only
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "routes D-0001 covers: 2 (2 can start now)" in out and "A holds" in out and "P0 of a" not in out
    assert flow.types(project, C) == []
    pack = ok(rl("pack", who=C))
    assert "A holds" in pack and "B holds" in pack and "P0 of a" not in pack  # the coordinator's pack lists routes


# -- the scientist's stages ------------------------------------------------------------------------------------------------


def test_the_route_scientist_judges_branches_and_retires_its_stages_without_waking_anyone(project, rl):
    flow.approved(project, rl, draft=two_directions())  # T-0001 tests route a (H-0001): scientist-H1
    assert flow.types(project, C) == []
    d0, out0 = verdict(rl, "H-0002", "supported")  # P0 passed
    d1, out1 = verdict(rl, "H-0003", "challenged")  # P1 failed
    for out in (out0, out1):  # a stage's verdict is its scientist's: no review flag, no flag for the order; the rest stays
        assert "unreviewed" not in out and "parent-not-supported" not in out and "[no-evidence]" in out
    assert flags_of(project, d0) == ["no-evidence"]
    out = ok(rl("hypothesis", "add", "--kind", "stage", "--parent", "H-0002", "--title", "P1' another warm-up",
                "--statement", "Passed if a longer warm-up fixes it; failed if not.", "--purpose", "whether it was the "
                "warm-up", "--cost", "about 0.02 cpu·h", "--reason", "P1 failed", "--tier", "high", who=S))
    assert "H1.1.2 (H-0011) active: P1' another warm-up · stage of route H1 (H-0001)" in out
    assert "stages take no tier: the route's budget covers them" in out
    stop = json.loads(ok(rl("--json", "decide", "--kind", "stop", "--targets", "H-0004,H-0005", "--status", "retired",
                            "--rationale", "P1 failed", "--based-on", d1, who=S)))["id"]
    out = ok(rl("decide", "--final", stop, who=S))
    assert "unreviewed" not in out and flags_of(project, stop) == []
    assert flow.types(project, C) == []  # nobody was woken at any step
    with project.read() as tx:
        new = tx.require("H-0011")
        assert new["kind"] == "stage" and not new.get("tier") and new["disposition"] == "active"
        assert route_of(tx, "H-0011") == "H-0001"
        assert [h["id"] for h in open_stages(tx, "H-0001")] == ["H-0011"]  # P2 and P3 are retired
        [event] = [e for e in tx.all("Event") if e["type"] == "hypothesis.added" and e["entity_id"] == "H-0011"]
    assert "stage of route H1 (H-0001)" in event["summary"] and "why: P1 failed" in event["summary"]
    tree = ok(rl("tree"))
    assert "H1.1.2 H-0011 [active] P1' another warm-up · stage" in tree and "H1.1.1 H-0003 [challenged]" in tree
    pack = ok(rl("pack", who=S))
    section = pack.split("## Stages of your route")[1].split("## ")[0]
    assert "H1.1 H-0002 [supported] P0 of a" in section and "H1.1.2 H-0011 [active] P1' another warm-up" in section
    assert "H1.1.1.1 H-0004 [retired]" in section and "— gate: Passed if a longer warm-up fixes it" in section
    decisions = pack.split("## Decisions on this hypothesis and its ancestors")[1].split("## ")[0]
    assert all(d in decisions for d in (d0, d1, stop))  # the stages' decisions are the route's too
    shape = pack.split("## Hypothesis tree")[1].split("## ")[0]
    assert "H1 H-0001 [active] A holds · tier low · +5 stages" in shape and "H2 H-0006 [active] B holds · tier low · +4 stages" in shape
    assert "P0 of b" not in shape  # the other routes' stages are folded
    # the route's own verdict is judged as ever
    _, out = verdict(rl, "H-0001", "supported")
    assert "[unreviewed]" in out


def test_a_verdict_on_a_stage_and_a_route_together_keeps_the_review_flag(project, rl):
    flow.approved(project, rl, draft=two_directions())
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0001,H-0002", "--status", "supported",
                         "--rationale", "r", "--did", "d", "--means", "m", who=S)))["id"]
    assert "[unreviewed]" in ok(rl("decide", "--final", d, who=S))


def test_a_stage_needs_its_parent_takes_no_tier_and_the_default_kind_is_as_it_was(project, rl):
    flow.approved(project, rl, draft=two_directions())
    code, _, err = rl("hypothesis", "add", "--kind", "stage", "--title", "t", "--statement", "s", "--purpose", "p", who=S)
    assert code == 1 and "a stage hangs under its route or the stage it follows: --parent H-x" in err
    ok(rl("hypothesis", "add", "--kind", "stage", "--parent", "H-0003", "--title", "by the coordinator", "--statement",
          "s", "--purpose", "p", who=C))  # active whoever adds it
    out = ok(rl("hypothesis", "add", "--title", "A new claim", "--statement", "s", "--purpose", "p", "--parent", "H-0002",
                "--tier", "mid", who=S))
    assert "candidate" in out and "tier mid" in out and "stage" not in out
    with project.read() as tx:
        assert tx.require("H-0011")["disposition"] == "active" and tx.require("H-0011")["kind"] == "stage"
        assert tx.require("H-0012")["disposition"] == "candidate" and not tx.require("H-0012").get("kind")
        assert tx.require("H-0012")["tier"] == "mid"
    with pytest.raises(SystemExit):  # argparse: the kinds are main, competing and stage
        rl("hypothesis", "add", "--kind", "route", "--title", "t", "--statement", "s", "--purpose", "p", who=S)


def test_a_new_claim_from_a_stage_is_a_candidate_row_and_gets_a_scientist_of_its_own(project, rl):
    flow.approved(project, rl, draft=two_directions())
    d, _ = verdict(rl, "H-0002", "challenged")
    ok(rl("hypothesis", "add", "--title", "Seed luck explains P0", "--statement", "s", "--purpose", "p", "--parent",
          "H-0002", "--motivated-by", d, who=S))
    assert flow.rows(project)["H-0011"] == "candidate" and flow.types(project, C) == []
    with project.read() as tx:
        assert route_of(tx, "H-0011") == "H-0011" and route_of(tx, "H-0002") == "H-0001"
        label = tx.require("H-0011")["label"]
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0011", "--priority", "2", "--reason", "the new claim",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    assert flow.rows(project)["H-0011"] == "task"
    with project.read() as tx:
        assert tx.require("T-0002")["scientist_session"] == f"scientist-{label}"
    assert flow.types(project, f"scientist-{label}") == ["hypothesis-task"]


def test_a_hypothesis_task_on_a_stage_is_warned_not_refused(project, rl):
    flow.tree(project, rl, draft=two_directions())
    ok(rl("tree", "receive", "D-0001", who=C))
    out = ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "1", "--reason", "x",
                "--envelope", "about 0.1 cpu·h", who=C))
    assert "H-0002 is a stage of H1's route (H-0001): its scientist tests it under that route's task" in out
    assert "T-0001 hypothesis queued" in out
    ok(rl("task", "release", "T-0001", who=C))  # and it goes on
    out = ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "1", "--reason", "x",
                "--envelope", "about 0.1 cpu·h", who=C))
    assert "is a stage" not in out


def test_delivering_the_route_task_with_stages_left_warns_and_lists_them(project, rl):
    flow.approved(project, rl, draft=two_directions())
    verdict(rl, "H-0002", "supported")
    verdict(rl, "H-0001", "supported")
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "A holds", who=S))  # not refused
    assert "stages not tested or retired: H1.1.1 H-0003, H1.1.1.1 H-0004, H1.1.1.1.1 H-0005" in out
    assert "retire them with a stop decision, or say why in the conclusion" in out
    assert "T-0001 delivered" in out


def test_delivering_the_route_task_with_every_stage_judged_or_retired_says_nothing(project, rl):
    flow.approved(project, rl, draft=two_directions())
    verdict(rl, "H-0002", "supported")
    verdict(rl, "H-0003", "supported")
    ok(rl("decide", "--kind", "stop", "--targets", "H-0004,H-0005", "--status", "retired", "--rationale", "not needed",
          "--based-on", "D-0001", who=S))
    ok(rl("decide", "--final", "D-0004", who=S))
    verdict(rl, "H-0001", "supported")
    assert "stages not tested" not in ok(rl("task", "deliver", "T-0001", "--conclusion", "A holds", who=S))


def test_status_lists_routes_only_and_says_which_can_start_now(project, rl):
    flow.tree(project, rl, draft=two_directions())
    ok(rl("tree", "receive", "D-0001", who=C))
    out = ok(rl("status"))
    assert "not tested yet: H-0001 tier low" in out and "H-0006 tier low" in out and "H-0002 tier" not in out
    assert "can start now (the coordinator decides): H-0001, H-0006" in out
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "first",
          "--envelope", "about 0.1 cpu·h", who=C))
    assert "can start now (the coordinator decides): H-0006" in ok(rl("status"))


def test_the_acceptance_of_a_hypothesis_task_names_what_can_start_next(project, rl):
    flow.tree(project, rl, draft=two_directions(third=True))
    ok(rl("tree", "receive", "D-0001", who=C))
    for hid in ("H-0001", "H-0006"):
        ok(rl("task", "create", "--kind", "hypothesis", "--targets", hid, "--priority", "1", "--reason", "now",
              "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    verdict(rl, "H-0001", "supported", who=S)
    ok(rl("task", "deliver", "T-0001", "--conclusion", "A holds", who=S))
    out = ok(rl("task", "accept", "T-0001", who=C))
    assert "can start now (yours to schedule): H3 H-0011 C holds · tier low" in out  # the one that can start is listed
    assert "1 other route(s) wait or need a decision: rl pack" in out  # B is at work: a count, pointing to the pack
    assert "H-0006" not in out.split("can start now")[1]


def test_budget_past_the_route_envelope_reminds_the_holder_and_a_raised_envelope_moves_the_line(project, rl):
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")  # T-0002 tests stage P1 under T-0001's route
    with project.write() as tx:
        tx.update("T-0001", {"envelope": "about 1 node_hours"})
        tx.create("Run", {"id": "RUN-0001", "task_id": "T-0002", "category": "evidence", "request_id": "r1",
                          "spec": {"arm": "a"}, "spec_digest": "d", "attempt_count": 1})
        tx.link("of_task", "RUN-0001", "T-0002")
        tx.create("Attempt", {"id": "ATT-0001-1", "run_id": "RUN-0001", "index": 1, "execution_state": "ended",
                              "outcome": "success", "result_status": "complete", "submitted_by": "researcher-T-0002",
                              "resource": {"kind": "remote", "name": "cluster"}})
        tx.link("of_run", "ATT-0001-1", "RUN-0001")
    charge(project, rl, "acc1", "0.9")
    [first] = usage_items(project, S)
    assert first.to == S  # the holder of the route's task, as ever
    rq = json.loads(ok(rl("--json", "request", "--stuck", "P1 costs more than the route's envelope", "--options",
                          "raise it | stop", "--recommend", "raise it", "--task", "T-0001", who=S)))["id"]
    ok(rl("request", "answer", rq, "--by", "coordinator", "--text", "within the project total: raised", who=C))
    ok(rl("task", "set", "T-0001", "--envelope", "about 2 node_hours", who=C))
    assert not usage_items(project, S)  # the lines are now those of the new budget
    charge(project, rl, "acc2", "0.8")  # 1.7 of 2: past 80% again
    [again] = usage_items(project, S)
    assert again.key() != first.key()


# -- the review of a stage's design ---------------------------------------------------------------------------------------


def test_a_design_review_of_a_stage_shows_the_stage_its_gate_and_the_stage_before_it(project, rl):
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")  # the experiment tests P1, under P0
    d0, _ = verdict(rl, "H-0002", "supported")
    ok(rl("review", "request", "T-0002", who=S))
    material = ok(rl("pack", who=REVIEWER)).split("## Material")[1]
    assert "tests the stage H1.1.1 (H-0003); its gate: Gate 1 of a, passed if the estimate holds and failed if not." in material
    assert f"the nearest stage before it with a verdict: H1.1 (H-0002) supported, {d0}" in material


def test_a_design_review_of_a_stage_whose_earlier_stages_have_no_verdict_says_so(project, rl):
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0004")
    ok(rl("review", "request", "T-0002", who=S))
    material = ok(rl("pack", who=REVIEWER)).split("## Material")[1]
    assert "tests the stage H1.1.1.1 (H-0004)" in material and "no stage before it has a verdict" in material


def test_a_design_review_of_a_route_experiment_has_no_stage_lines(project, rl):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    assert "tests the stage" not in ok(rl("pack", who=REVIEWER))


# -- older records ----------------------------------------------------------------------------------------------------


OLD = """\
why: Stages recorded as main nodes, one under the other (the 11-29 rules).
hypotheses:
  - key: frame
    kind: main
    title: Shared simulator
    statement: acceptance checklist, and when challenged the blockers go to the user
    purpose: whether the hypotheses can be tested on it
    source: docs/plan.md § Averaging
    tier: low
  - key: p
    kind: main
    parent: frame
    title: P averaging lowers the error
    statement: Mean of 3 beats 1.
    purpose: whether the mechanism exists
    source: docs/plan.md § Averaging
    tier: low
  - key: c
    kind: main
    parent: p
    title: C the gain holds at scale
    statement: Over 10 seeds the mean of 3 beats 1.
    purpose: whether the gain is robust
    source: docs/plan.md § Averaging
    tier: low
"""


def test_a_node_under_a_challenged_parent_stays_in_the_schedule_with_its_parents_state_and_leaves_no_flag(project, rl):
    """Replay of D-0081: the older shape, stages as main nodes. The parent is challenged; the node is not hidden, and
    releasing it by hand records no order flag."""
    flow.tree(project, rl, draft=OLD)
    ok(rl("tree", "receive", "D-0001", who=C))
    assert flow.rows(project) == {"H-0001": "ready", "H-0002": "parent", "H-0003": "parent"}
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "1", "--reason", "p", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    verdict(rl, "H-0002", "challenged", who="scientist-H1.1")
    row = flow.row(project, "H-0003")
    assert row.kind == "parent" and "parent H-0002 is challenged, not supported (information only)" in row.text
    assert row.line() in ok(rl("pack", who=C))  # the coordinator sees it, with the state, and decides
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0003", "--priority", "2", "--reason", "go on",
          who=C))
    out = ok(rl("task", "release", "T-0002", who=C))
    assert "flag:" not in out and "parent-not-supported" not in out and flags_of(project, "T-0002") == []
    assert flow.types(project, C) == []


@pytest.mark.parametrize("frozen", sorted(p.name for p in FROZEN.iterdir() if p.is_dir()))
def test_the_frozen_projects_have_a_schedule_and_nothing_else_changes(frozen, tmp_path, rl, monkeypatch):
    from smooth_research.project import find_project
    restored(frozen, tmp_path, monkeypatch)
    store = Store(find_project(), "test")
    with store.read() as tx:
        expected = {h["id"] for h in tx.all("Hypothesis") if h["evidence_status"] == "untested"
                    and h["disposition"] != "retired" and h.get("kind") != "stage"}
        rows = tree_draft.schedule_rows(tx, store.project)
    assert {r.id for r in rows} == expected
    code, out, err = rl("pack", "--for", "coordinator")
    assert code == 0 and "## Schedule: routes that can start now" in out, err
    code, out, err = rl("status")
    assert code == 0, err
    for t in tx_tasks(store):  # releasing a queued task of an older tree records no order flag
        if t["state"] == "queued":
            code, out, err = rl("task", "release", t["id"], who="coordinator")
            assert code == 0 and "parent-not-supported" not in out, err
            break


def tx_tasks(store):
    with store.read() as tx:
        return tx.all("Task", kind="hypothesis")


def test_a_draft_stage_may_hang_under_a_recorded_route(project, rl):
    flow.tree(project, rl)  # H-0001, a route
    path = tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("""\
why: one more gated stage for the recorded route
hypotheses:
  - key: more
    kind: stage
    parent: H1
    title: One more gate
    statement: Passed if it holds with 10 seeds.
    purpose: robustness
    source: docs/plan.md § Averaging
    cost: not measured
""", encoding="utf-8")
    out = ok(rl("tree", "check", who=C))
    assert "1 of them stages" in out and "more · stage · One more gate · cost not measured · parent H1" in out
