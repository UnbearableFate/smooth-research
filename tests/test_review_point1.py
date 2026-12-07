"""Fixes of the first code review of the route and stage change (a61000f, 12-07): what a route's scientist is told when
a task holds several stages, what a schedule row and a design review say of the premises and the statement tested, and
the smaller things the review found."""

import json

import flow
from flow import ok
from test_routes import C, S, two_directions

from smooth_research.store import Store

FAIL = json.dumps([{"category": "method", "severity": "high", "text": "the gate is not the metric"}])


def draft(rl, hid: str, status: str = "supported", who: str = S) -> str:
    """A draft verdict on one hypothesis (a stage, usually); the draft's task is the scientist's route task."""
    return json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", hid, "--status", status,
                            "--rationale", "r", "--did", "d", "--means", "m", who=who)))["id"]


def ask_review(rl, d: str) -> str:
    return json.loads(ok(rl("--json", "review", "request", d, who=S)))["id"]


def answer(rl, rv: str, d: str, verdict: str) -> None:
    ok(rl("review", "answer", rv, "--verdict", verdict, "--at", d, *(["--findings", FAIL] if verdict == "fail" else []),
          who=f"reviewer-{rv}"))


def answered_earlier(store: Store, rv: str) -> None:
    """Records say no more than seconds: a draft written in the second of an answer is not after it. Move the answer back."""
    with store.write() as tx:
        tx.update(rv, {"answered_at": "2026-12-07T00:00:00+00:00"})


def verdict_items(store: Store, who: str = S) -> dict[str, flow.inbox.Item]:
    return {i.subject: i for i in flow.items(store, who) if i.type == "review-verdict"}


# -- finding 1: conclusion rounds are matched by the hypotheses the draft decides ---------------------------------------


def test_two_stages_of_one_route_in_review_at_once_each_keep_their_answer_whatever_the_order(project, rl):
    flow.approved(project, rl, draft=two_directions())  # T-0001 tests route H-0001; stages H-0002 (P0), H-0003 (P1)
    a, b = draft(rl, "H-0002"), draft(rl, "H-0003", "challenged")
    rv1, rv2 = ask_review(rl, a), ask_review(rl, b)
    with project.read() as tx:
        assert tx.require(rv1)["task_id"] == tx.require(rv2)["task_id"] == "T-0001"  # one task holds both rounds
    answer(rl, rv2, b, "pass")  # out of order: the second draft answers first
    first = verdict_items(project)
    assert list(first) == [b] and first[b].cmd == f"rl decide --final {b}"  # a passed round: the item is on the draft
    answer(rl, rv1, a, "fail")  # and the first one's answer must not be hidden by the round opened after it
    both = verdict_items(project)
    assert set(both) == {rv1, b} and "1 finding(s) open" in both[rv1].ask
    assert both[b].key() == first[b].key()  # what was shown is the same item: it is not told again
    told = {i.key() for i in both.values()}
    ok(rl("decide", "--final", b, who=S))  # the second draft is handled: only the first stays
    after = verdict_items(project)
    assert set(after) == {rv1} and after[rv1].key() in told


def test_an_answer_on_one_stage_survives_a_newer_draft_on_another_stage_of_the_task(project, rl):
    flow.approved(project, rl, draft=two_directions())
    a = draft(rl, "H-0002")
    rv1 = ask_review(rl, a)
    answer(rl, rv1, a, "fail")
    answered_earlier(project, rv1)
    [mine] = verdict_items(project).values()
    draft(rl, "H-0003", "challenged")  # a newer draft in the same task, on another stage
    [still] = verdict_items(project).values()
    assert still.subject == rv1 and still.key() == mine.key()
    draft(rl, "H-0002", "challenged")  # a newer draft on the same stage does take the place of the first
    assert not verdict_items(project)


def test_a_newer_round_on_the_same_stage_still_supersedes_and_one_on_a_route_with_it_too(project, rl):
    flow.approved(project, rl, draft=two_directions())
    a1 = draft(rl, "H-0002")
    rv1 = ask_review(rl, a1)
    answer(rl, rv1, a1, "fail")
    assert list(verdict_items(project)) == [rv1]
    a2 = draft(rl, "H-0002")  # the revised draft, a round of its own (not --recheck-of)
    rv2 = ask_review(rl, a2)
    assert not verdict_items(project)  # RV-1 rests: the newer round on the same stage says what comes next
    answer(rl, rv2, a2, "pass")
    assert list(verdict_items(project)) == [a2]


def test_asking_a_review_of_another_stage_does_not_warn_of_the_round_open_on_a_stage(project, rl):
    flow.approved(project, rl, draft=two_directions())
    a, b = draft(rl, "H-0002"), draft(rl, "H-0003")
    ask_review(rl, a)
    code, out, _ = rl("review", "request", b, who=S)
    assert code == 0 and "is still open" not in out  # another stage: no "open already" hint
    code, out, _ = rl("review", "request", a, who=S)
    assert code == 0 and "RV-0001 is still open" in out  # the same one: the hint stays


# -- finding 2: a premise of a stage changes -----------------------------------------------------------------------------


def upstream(store: Store, who: str = S) -> list[flow.inbox.Item]:
    return [i for i in flow.items(store, who) if i.type == "upstream-changed"]


def test_a_premise_of_a_stage_that_is_challenged_reaches_the_scientist_of_its_route(project, rl):
    flow.approved(project, rl, draft=two_directions())  # T-0001: route a (H-0001), scientist-H1; route b is H-0006
    ok(rl("link", "H-0003", "assumes", "H-0006", who=S))  # stage P1 of a takes route b's claim as a premise
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    assert not upstream(project)
    d = draft(rl, "H-0006", "challenged", who="scientist-H2")
    ok(rl("decide", "--final", d, who="scientist-H2"))
    [item] = upstream(project)
    assert item.to == S and item.subject == "T-0001"  # the holder of the task that tests the stage
    assert f"H-0006 changed ({d})" in item.ask and "H-0003 (stage H1.1.1)" in item.ask
    assert item.note == "H-0003 assumes H-0006" and item.key().endswith(f"@{d}")
    verdict_on_other_stage = draft(rl, "H-0002", "supported")  # a verdict of another stage answers nothing
    ok(rl("decide", "--final", verdict_on_other_stage, who=S))
    assert [i.key() for i in upstream(project)] == [item.key()]
    assert not upstream(project, "scientist-H2")  # the premise's own scientist is not told
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "go on, P1 does not need it", who=S))
    assert not upstream(project)  # handled: a route decision of the task


def test_two_stages_that_assume_the_same_change_are_one_item(project, rl):
    flow.approved(project, rl, draft=two_directions())
    for stage in ("H-0003", "H-0004"):
        ok(rl("link", stage, "assumes", "H-0006", who=S))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    d = draft(rl, "H-0006", "challenged", who="scientist-H2")
    ok(rl("decide", "--final", d, who="scientist-H2"))
    [item] = upstream(project)
    assert "H-0003 (stage H1.1.1), H-0004 (stage H1.1.1.1)" in item.ask


# -- finding 3: a schedule row keeps the premises ------------------------------------------------------------------------

FAMILY = """\
why: A, and two routes that hang under it
hypotheses:
  - key: a
    kind: main
    title: A holds
    statement: A holds.
    purpose: whether A holds
    source: docs/plan.md § Averaging
    tier: low
  - key: b
    kind: main
    parent: a
    title: B holds
    statement: B holds.
    purpose: whether B holds
    source: docs/plan.md § Averaging
    tier: low
  - key: c
    kind: main
    parent: a
    title: C holds
    statement: C holds.
    purpose: whether C holds
    source: docs/plan.md § Averaging
    tier: low
"""


def add_candidate(rl, title: str, parent: str, *extra: str) -> str:
    out = json.loads(ok(rl("--json", "hypothesis", "add", "--title", title, "--statement", "s", "--purpose", "p",
                           "--parent", parent, *extra, who=S)))
    return out["id"]


def test_a_row_names_the_parent_and_the_premises_that_do_not_hold_and_the_route_decision(project, rl):
    flow.tree(project, rl, draft=FAMILY)  # H-0001 A; H-0002 B and H-0003 C under it; D-0001 is the user-approved route
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("link", "H-0002", "assumes", "H-0001", who=C))  # B takes A as a premise; C only hangs under it
    b2 = add_candidate(rl, "B2 candidate", "H-0001", "--assumes", "H-0001")  # the field case: a candidate
    c2 = add_candidate(rl, "C2 candidate", "H-0001")
    d = draft(rl, "H-0001", "challenged")
    ok(rl("decide", "--final", d, who=S))
    b, c = flow.row(project, "H-0002"), flow.row(project, "H-0003")
    assert b.kind == c.kind == "parent"  # the state is as it was
    assert "parent H-0001 is challenged, not supported (information only)" in b.text
    assert "assumes H-0001 challenged" in b.text and "assumes" not in c.text
    assert "route decision D-0001 covers it: rl show D-0001" in b.text and "route decision D-0001" in c.text
    rb, rc = flow.row(project, b2), flow.row(project, c2)
    assert rb.kind == rc.kind == "candidate"
    assert rb.text.startswith("a candidate: schedule it")
    assert rb.text.endswith("parent H-0001 challenged; assumes H-0001 challenged")  # no route decision: none covers it
    assert rc.text.endswith("parent H-0001 challenged") and "assumes" not in rc.text
    assert rb.line() in ok(rl("pack", who=C))  # the coordinator sees it


# -- finding 4: the design review of a stage -----------------------------------------------------------------------------


def test_a_design_review_says_when_the_stage_was_revised_after_the_experiment_was_designed(project, rl):
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")  # E-0001 tests H-0003@1
    ok(rl("review", "request", "T-0002", who=S))
    before = ok(rl("pack", who="reviewer-RV-0001")).split("## Material")[1]
    assert "tests the stage H1.1.1 (H-0003); its gate: Gate 1 of a, passed if the estimate holds and failed if not." \
        in before and "designed against" not in before  # nothing changed: no note
    ok(rl("hypothesis", "revise", "H-0003", "--statement", "Gate 1 of a, now passed if the estimate is below 0.1.",
          "--reason", "stricter gate", who=S))
    with project.read() as tx:
        assert [e["revision"] for e in tx.out("E-0001", "tests")] == [1] and tx.require("H-0003")["revision"] == 2
    after = ok(rl("pack", who="reviewer-RV-0001")).split("## Material")[1]
    assert "its gate: Gate 1 of a, now passed if the estimate is below 0.1." in after
    assert ("(the experiment was designed against H-0003@1; the gate shown is @2, changed since: rl history H-0003)"
            in after)


def test_the_nearest_judged_stage_takes_its_state_and_its_decision_from_the_verdict_finalized_last(project, rl):
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")  # tests P1, under P0 (H-0002)
    challenged, supported = draft(rl, "H-0002", "challenged"), draft(rl, "H-0002", "supported")
    ok(rl("decide", "--final", supported, who=S))
    ok(rl("decide", "--final", challenged, who=S))  # the lower number is finalized last: it is what stands
    with project.read() as tx:
        assert tx.require("H-0002")["evidence_status"] == "challenged"
    ok(rl("review", "request", "T-0002", who=S))
    material = ok(rl("pack", who="reviewer-RV-0001")).split("## Material")[1]
    assert f"the nearest stage before it with a verdict: H1.1 (H-0002) challenged, {challenged}" in material
    assert supported not in material


# -- finding 5: what the approval covered ---------------------------------------------------------------------------------

COMPETING = """\
why: two directions and a competing explanation
hypotheses:
  - key: a
    kind: main
    title: A holds
    statement: A holds.
    purpose: whether A holds
    source: docs/plan.md § Averaging
    tier: low
  - key: b
    kind: competing
    title: B explains it
    statement: B explains the effect.
    purpose: whether B explains it
    source: docs/plan.md § Averaging
    tier: low
"""


def test_the_receipt_lists_what_the_approval_covered_a_route_decided_before_it_still_with_its_state(project, rl):
    flow.tree(project, rl, draft=two_directions())  # D-0001 covers H-0001 (a) and H-0006 (b), and 8 stages
    d = draft(rl, "H-0001", "supported")
    ok(rl("decide", "--final", d, who=S))  # the route is decided before the coordinator takes the approval over
    assert flow.rows(project) == {"H-0006": "ready"}  # today's table has one row
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "routes D-0001 covers: 2 (1 can start now, 1 decided); 8 stage(s) under them" in out
    assert "  H1 H-0001@1 A holds · decided: supported" in out
    assert "  H2 H-0006@1 B holds · tier low" in out and "can start now" in out.split("H-0006@1")[1]
    assert "H-0002" not in out  # the stages of a covered route are counted, not listed


def test_the_receipt_of_a_stage_added_to_a_recorded_route_names_the_route(project, rl):
    flow.tree(project, rl)  # H-0001, approved by D-0001
    ok(rl("tree", "receive", "D-0001", who=C))
    flow.tree(project, rl, constraints=None, draft="""\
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
""")
    out = ok(rl("tree", "receive", "D-0002", who=C))
    assert "routes D-0002 covers: 1 (1 stages of other routes)" in out
    assert "H1.1 H-0002@1 One more gate · a stage of route H-0001" in out


def test_a_revised_competing_candidate_is_not_covered_and_not_suggested_as_a_candidate(project, rl):
    flow.tree(project, rl, draft=COMPETING)
    assert flow.rows(project) == {"H-0001": "ready", "H-0002": "candidate"}
    ok(rl("hypothesis", "revise", "H-0002", "--statement", "B explains the effect only above 10 seeds.", "--reason",
          "narrowed", who=S))
    assert flow.rows(project)["H-0002"] == "approval"  # an unapproved revision comes before "a candidate"
    assert "revision 2 is not covered by the user's approval (route D-0001)" in flow.row(project, "H-0002").text
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "routes D-0001 covers: 2 (1 can start now, 1 changed since)" in out
    assert "H-0002@1 B explains it · now at @2, not covered by this approval" in out
    assert "schedule it" not in out


# -- finding 6: the repository waits for the user's approval -----------------------------------------------------------------


def test_a_tree_recorded_without_the_users_approval_does_not_name_the_repository(project, rl):
    path = flow.tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(flow.DRAFT, encoding="utf-8")
    flow.tree_draft.constraints_draft(project.project).write_text(flow.CONSTRAINTS, encoding="utf-8")
    ok(rl("tree", "check", who=C))
    ok(rl("tree", "record", who=C))  # no --approval: the user has not approved it
    assert "rl compute repo is not done yet" not in ok(rl("pack", who=C))


# -- finding 7: a stage's draft does not ask for a review first ---------------------------------------------------------------


def test_a_draft_on_stages_points_at_finalizing_and_one_with_a_route_keeps_the_review_step(project, rl):
    flow.approved(project, rl, draft=two_directions())
    out = ok(rl("decide", "--kind", "verdict", "--targets", "H-0002", "--status", "supported", "--rationale", "r",
                "--did", "d", "--means", "m", who=S))
    assert "rl decide --final D-0002; a review (rl review request D-0002) is yours to ask for, and due before a " \
           "costlier stage" in out and "--kind conclusion" not in out and "when it passes" not in out
    final = ok(rl("decide", "--final", "D-0002", who=S))
    assert "unreviewed" not in final  # it is final without a round, flagged for what is missing in it only
    stop = ok(rl("decide", "--kind", "stop", "--targets", "H-0004,H-0005", "--status", "retired", "--rationale", "r",
                 "--based-on", "D-0002", who=S))
    assert "rl decide --final D-0003; a review (rl review request D-0003) is yours to ask for" in stop
    assert "when it passes" not in stop
    with_route = ok(rl("decide", "--kind", "verdict", "--targets", "H-0001,H-0003", "--status", "supported",
                       "--rationale", "r", "--did", "d", "--means", "m", who=S))
    assert "rl review request D-0004 --kind conclusion; when it passes, rl decide --final D-0004" in with_route
    assert "[unreviewed]" in ok(rl("decide", "--final", "D-0004", who=S))
    plain = ok(rl("decide", "--kind", "verdict", "--targets", "H-0006", "--status", "supported", "--rationale", "r",
                  "--did", "d", "--means", "m", who=S))  # a route alone: as ever
    assert "rl review request D-0005 --kind conclusion; when it passes, rl decide --final D-0005" in plain


# -- finding 8: a doubt on a stage is a warning --------------------------------------------------------------------------


STAGE_DOUBT = """\
why: one route with a gated stage; the user decided a doubt that concerns only the stage
hypotheses:
  - key: a
    kind: main
    title: A holds
    statement: A holds.
    purpose: whether A holds
    source: docs/plan.md § Averaging
    tier: low
  - key: a0
    kind: stage
    parent: a
    title: P0 at scale
    statement: Passed if the gain holds at 10 seeds, failed if not.
    purpose: whether the gain scales
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
    doubt:
      lack: feasibility
      basis: the constraints allow 1 cpu·h in total
      options: drop | narrow | go ahead
      decision: {choice: go ahead, words: "go ahead, it is cheap"}
"""


def test_a_decided_doubt_on_a_stage_is_a_warning_and_the_tree_records_with_the_flag_as_written(project, rl):
    path = flow.tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STAGE_DOUBT, encoding="utf-8")
    flow.tree_draft.constraints_draft(project.project).write_text(flow.CONSTRAINTS, encoding="utf-8")
    code, out, err = rl("tree", "check", who=C)
    assert code == 0, err  # it was a problem: the whole tree failed
    assert "'a0'.doubt: a doubt usually goes on the route; kept on the stage as written" in out
    ok(rl("tree", "record", "--approval", "approve", who=C))
    with project.read() as tx:
        stage = tx.require("H-0002")
        assert stage["kind"] == "stage" and stage["disposition"] == "active"
        assert stage["flag"]["lack"] == "feasibility" and stage["flag"]["settled"] == "keep"
        assert stage["flag"]["decision"] == "go ahead" and stage["flag"]["answer"] == "go ahead, it is cheap"
        assert tx.require("H-0001")["disposition"] == "active"
    assert flow.rows(project) == {"H-0001": "ready"}  # no candidate state for the stage
    assert flow.types(project, "user") == [] and flow.types(project, C) == ["tree-approval"]


def test_an_undecided_doubt_on_a_stage_leaves_it_active_and_asks_the_user_nothing(project, rl):
    path = flow.tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STAGE_DOUBT.replace('      decision: {choice: go ahead, words: "go ahead, it is cheap"}\n', ""),
                    encoding="utf-8")
    flow.tree_draft.constraints_draft(project.project).write_text(flow.CONSTRAINTS, encoding="utf-8")
    ok(rl("tree", "check", who=C))
    out = ok(rl("tree", "record", "--approval", "approve", who=C))
    assert "stay candidates" not in out
    with project.read() as tx:
        stage = tx.require("H-0002")
        assert stage["disposition"] == "active" and stage["flag"]["lack"] == "feasibility"
        assert "settled" not in stage["flag"]
    assert flow.types(project, "user") == [] and flow.rows(project) == {"H-0001": "ready"}


# -- finding 9: a key used twice in the draft ----------------------------------------------------------------------------


def test_a_key_used_twice_in_the_draft_is_drawn_once_each_and_the_page_still_renders(project, rl):
    path = flow.tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    # the stage was copied from the route and kept its key: parent a, key a
    path.write_text(flow.DRAFT.replace("key: main", "key: a") + """\
  - key: a
    kind: stage
    parent: a
    title: A copied stage
    statement: Passed if it holds.
    purpose: whether it holds
    source: docs/plan.md § Averaging
    cost: not measured
""", encoding="utf-8")
    d = flow.tree_draft.read(project.project)
    assert any("the key is used twice" in p for p in d.problems)
    drawn = flow.tree_draft.outline(d)  # it used to go round until RecursionError
    assert [(depth, h["title"]) for depth, h in drawn] == [(0, "Averaging helps"), (1, "A copied stage")]
    from smooth_research import page
    html = page.render(project)  # the page is where the user reads the draft and the problems
    assert "the key is used twice" in html and "A copied stage" in html
    code, _, err = rl("tree", "check", who=C)
    assert code == 1 and "the key is used twice" in err


def test_the_acceptance_names_the_premises_of_a_route_that_can_start(project, rl):
    flow.tree(project, rl, draft=two_directions(third=True))  # routes H-0001 (a), H-0006 (b), H-0011 (c)
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("link", "H-0011", "assumes", "H-0006", who=C))  # c takes b's claim as a premise
    for hid in ("H-0001", "H-0006"):
        ok(rl("task", "create", "--kind", "hypothesis", "--targets", hid, "--priority", "1", "--reason", "now",
              "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    ok(rl("decide", "--final", draft(rl, "H-0001"), who=S))
    ok(rl("task", "deliver", "T-0001", "--conclusion", "A holds", who=S))
    out = ok(rl("task", "accept", "T-0001", who=C))
    assert "can start now (yours to schedule): H3 H-0011 C holds (tier low (0.1 cpu·h)) [assumes H-0006 untested]" in out
    row = flow.row(project, "H-0011")
    assert row.kind == "ready" and "can start now" in row.text and row.text.endswith("assumes H-0006 untested")
