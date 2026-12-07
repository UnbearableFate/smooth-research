"""Fixes of the first code review of the route and stage change (a61000f, 12-07): what a route's scientist is told when
a task holds several stages, what a schedule row and a design review say of the premises and the statement tested, and
the smaller things the review found."""

import json

import flow
from flow import ok
from test_routes import C, S, two_directions
from test_watch import fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import documents
from smooth_research.roles import ENV_SESSION_INSTANCE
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


def challenged_premise(project, rl, stage: str = "H-0003") -> str:
    """The stage assumes route b (H-0006), whose scientist then challenges it, final: returns that decision."""
    ok(rl("link", stage, "assumes", "H-0006", who=S))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    d = draft(rl, "H-0006", "challenged", who="scientist-H2")
    ok(rl("decide", "--final", d, who="scientist-H2"))
    return d


def test_a_decision_on_a_sibling_stage_does_not_clear_a_stages_upstream_change(project, rl):
    flow.approved(project, rl, draft=two_directions())
    d = challenged_premise(project, rl)
    ok(rl("hypothesis", "add", "--kind", "stage", "--parent", "H-0001", "--title", "A sibling stage", "--statement",
          "Passed if it holds.", "--purpose", "p", who=S))  # H-0011 under the route, next to the stage that assumes H-0006
    [item] = upstream(project)
    ok(rl("decide", "--kind", "route", "--targets", "H-0011", "--rationale", "use two seeds", who=S))
    assert [i.key() for i in upstream(project)] == [item.key()]  # a decision that targets only the sibling: still news
    ok(rl("decide", "--kind", "route", "--targets", "H-0011", "--rationale", "H-0003 goes on without it",
          "--based-on", d, who=S))
    assert not upstream(project)  # one that cites the changed decision answers it


def test_a_decision_that_decides_the_stage_itself_answers_its_upstream_change(project, rl):
    flow.approved(project, rl, draft=two_directions())
    challenged_premise(project, rl)
    assert upstream(project)
    ok(rl("decide", "--kind", "route", "--targets", "H-0003", "--rationale", "P1 goes on without it", who=S))
    assert not upstream(project)


def test_the_holder_of_a_task_on_the_stage_itself_is_told_as_well_as_the_route_scientist(project, rl):
    flow.approved(project, rl, draft=two_directions())  # T-0001: route a; the coordinator gives stage P1 a task of its own
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0003", "--priority", "2", "--reason", "P1 alone",
          "--envelope", "about 0.1 cpu·h", who=C))  # T-0002, released: its holder is not the route's scientist
    ok(rl("task", "release", "T-0002", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0003", who=C))
    with project.read() as tx:
        own = tx.require("T-0002")["holder"]
    assert own != S
    ok(rl("link", "H-0003", "assumes", "H-0006", who=S))
    d = draft(rl, "H-0006", "challenged", who="scientist-H2")
    ok(rl("decide", "--final", d, who="scientist-H2"))
    [mine] = upstream(project, S)
    [theirs] = upstream(project, own)
    assert (mine.subject, theirs.subject) == ("T-0001", "T-0002")  # one item per task and upstream decision
    assert "H-0003 (stage H1.1.1)" in mine.ask and "H-0003 (stage H1.1.1)" in theirs.ask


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
    assert "route decision D-0001: rl show D-0001" in b.text and "route decision D-0001" in c.text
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
    assert "routes D-0001 covers: 2 (1 can start now, 1 decided); 8 stage(s)" in out
    assert "  H1 H-0001@1 A holds · decided: supported" in out
    assert "  H2 H-0006@1 B holds · tier low" in out and "can start now" in out.split("H-0006@1")[1]
    assert "H-0002" not in out  # the stages of a covered route are counted, not listed


ONE_MORE_STAGE = """\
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
"""


def test_the_receipt_of_a_stage_added_to_a_recorded_route_names_the_route_and_where_the_stage_is_now(project, rl):
    flow.tree(project, rl)  # H-0001, approved by D-0001
    ok(rl("tree", "receive", "D-0001", who=C))
    flow.tree(project, rl, constraints=None, draft=ONE_MORE_STAGE)  # D-0002 approves the stage H-0002@1
    ok(rl("hypothesis", "revise", "H-0002", "--statement", "Passed if it holds with 20 seeds.", "--reason", "stricter",
          who=S))  # before the coordinator takes the approval over: revised, then judged
    ok(rl("decide", "--final", draft(rl, "H-0002", "challenged"), who=S))
    out = ok(rl("tree", "receive", "D-0002", who=C))
    assert "routes D-0002 covers: 0 (no route); 1 stage(s)" in out  # routes and stages counted apart
    assert "H1.1 H-0002@1 One more gate · a stage of route H-0001 · now at @2, challenged" in out
    assert "you schedule them" not in out  # no route in it can be scheduled


def test_the_receipt_suggests_scheduling_only_when_a_covered_route_can_be_scheduled_now(project, rl):
    flow.approved(project, rl)  # H-0001 has its task
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "routes D-0001 covers: 1 (1 have a task)" in out and "you schedule them" not in out
    flow.tree(project, rl, constraints=None, draft=COMPETING.replace("kind: main", "kind: competing"))  # D-0002: two
    out = ok(rl("tree", "receive", "D-0002", who=C))  # candidates, nobody has put them off
    assert "(2 candidates)" in out and "you schedule them" in out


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
    assert ("can start now (yours to schedule): H3 H-0011 C holds · tier low (0.1 cpu·h) · can start now · D-0001, "
            "RQ-0001 covers H-0011@1 · assumes H-0006 untested") in out
    row = flow.row(project, "H-0011")
    assert row.kind == "ready" and "can start now" in row.text and row.text.endswith("assumes H-0006 untested")


# -- round 3, B: an approval bound through a decides edge counts, whatever the origin ----------------------------------------


def propose(rl) -> str:
    """The route's scientist proposes a claim of its own: H-0002, a candidate whose origin is its task, not a tree."""
    return json.loads(ok(rl("--json", "hypothesis", "add", "--title", "Seed luck", "--statement", "s", "--purpose", "p",
                            who=S)))["id"]


def test_a_proposal_approved_by_the_user_and_revised_afterwards_is_not_covered_in_the_row_either(project, rl, fake,
                                                                                                   monkeypatch):
    flow.approved(project, rl)
    h = propose(rl)
    with project.read() as tx:
        assert tx.require(h)["origin"] == "T-0001"  # no tree decision behind it
    ok(rl("tree", "open", who=C))
    monkeypatch.setenv(ENV_SESSION_INSTANCE, opened(project)["tree-builder"]["id"])
    ok(rl("decide", "--kind", "route", "--targets", h, "--rationale", "test the seed claim", who=C))  # D-0002
    ok(rl("request", "new", "--kind", "approval", "--task", "T-0001", "--stuck", "test the seed claim",
          "--options", "approve or change", "--recommend", "approve", who=C))
    ok(rl("request", "answer", "RQ-0002", "--by", "user", "--approve", "--text", "go ahead", who=C))
    with project.write() as tx:
        prep = documents.prepare(project.project, project.project.constraints_path, "constraints")
        cons = documents.register(tx, prep, documents.PROJECT)
    ok(rl("tree", "complete", "--request", 1, "--route", "D-0002", "--approval", "RQ-0002", "--constraints", cons,
          who="tree-builder"))
    row = flow.row(project, h)
    assert row.kind == "candidate" and "route decision D-0002: rl show D-0002" in row.text  # covered at @1: as it was
    assert f"{h}@1" in ok(rl("tree", "receive", "D-0002", who=C))
    ok(rl("hypothesis", "revise", h, "--statement", "s, narrowed", "--reason", "narrower", who=S))
    row = flow.row(project, h)
    assert row.kind == "approval" and "revision 2 is not covered by the user's approval (route D-0002)" in row.text
    assert "schedule it" not in row.text  # the receipt and the row agree: not covered
    out = ok(rl("tree", "receive", "D-0002", who=C))
    assert f"{h}@1 Seed luck · now at @2, not covered by this approval" in out
    assert "(1 changed since)" in out and "you schedule them" not in out  # no route in it can start as approved


def test_a_route_decision_without_an_approval_is_named_in_the_row_and_is_no_approval(project, rl):
    flow.approved(project, rl)
    h = propose(rl)
    ok(rl("decide", "--kind", "route", "--targets", h, "--rationale", "wait for H1 to show an effect", who=C))  # D-0002
    row = flow.row(project, h)
    assert row.kind == "candidate" and row.text.endswith("route decision D-0002: rl show D-0002")
    assert "approval" not in row.text and "RQ-" not in row.text and "covers" not in row.text
    assert flow.rows(project)[h] == "candidate"  # nothing was added to hold it back
    ok(rl("hypothesis", "revise", h, "--statement", "s, narrowed", "--reason", "narrower", who=S))
    assert "route decision" not in flow.row(project, h).text  # D-0002 decides revision 1, not this one
    assert flow.row(project, "H-0001").kind == "task"


# -- round 3, E: what stands is the decision finalized last -------------------------------------------------------------------


def test_the_research_page_and_the_paused_row_read_the_decision_finalized_last(project, rl):
    flow.tree(project, rl, draft=two_directions())  # H-0001 route a with stage H-0002 (P0); H-0006 route b
    challenged, supported = draft(rl, "H-0002", "challenged"), draft(rl, "H-0002", "supported")
    ok(rl("decide", "--final", supported, who=S))
    ok(rl("decide", "--final", challenged, who=S))  # the lower number is finalized last: it stands
    from smooth_research import page
    nodes = page.render(project)
    assert f"{challenged}：challenged" in nodes and f"{supported}：supported" not in nodes
    # a route paused twice: the reason shown is the second, not the first
    stops = []
    for why in ("wait for the dataset", "wait for the GPU budget"):
        d = json.loads(ok(rl("--json", "decide", "--kind", "stop", "--targets", "H-0006", "--status", "paused",
                             "--rationale", why, who=S)))["id"]
        ok(rl("decide", "--final", d, who=S))
        stops.append(d)
    row = flow.row(project, "H-0006")
    assert row.kind == "paused" and f"paused by {stops[1]}: wait for the GPU budget" in row.text
    assert stops[0] not in row.text


# -- round 3, F: rl hypothesis flag on a stage ------------------------------------------------------------------------------


def test_flagging_a_stage_stores_the_doubt_keeps_it_active_and_asks_the_user_nothing(project, rl):
    flow.tree(project, rl, draft=two_directions())
    out = ok(rl("hypothesis", "flag", "H-0002", "--lack", "feasibility", "--basis", "needs 4 GPUs", "--options",
                "narrow | drop", who=S))
    assert "a doubt usually goes on the route; kept on the stage" in out and "stays active" in out
    with project.read() as tx:
        stage = tx.require("H-0002")
    assert stage["disposition"] == "active" and stage["flag"]["lack"] == "feasibility"
    assert stage["flag"]["basis"] == "needs 4 GPUs" and not stage["flag"].get("settled")
    assert flow.types(project, "user") == [] and flow.rows(project) == {"H-0001": "ready", "H-0006": "ready"}
    ok(rl("hypothesis", "flag", "H-0006", "--lack", "novelty", "--basis", "a paper says so", "--options", "drop | go",
          who=S))  # a route: as ever, a candidate until the user decides
    assert flow.types(project, "user") == ["candidate-doubt"] and flow.rows(project)["H-0006"] == "doubt"


# -- round 3, G: a conclusion review names what the draft decides first ----------------------------------------------------


def test_a_conclusion_review_of_a_stage_draft_names_the_stage_before_the_routes_own_draft(project, rl):
    flow.approved(project, rl, draft=two_directions())
    route_draft = draft(rl, "H-0001", "supported")  # the route's own draft, in the same task
    stage_draft = draft(rl, "H-0002", "challenged")
    rv = ask_review(rl, stage_draft)  # only the stage's draft goes to review
    material = ok(rl("pack", who=f"reviewer-{rv}")).split("## Material")[1]
    own = material.index(f"decides H-0002@1: H1.1 [active/untested stage] P0 of a · stage of route H-0001")
    assert own < material.index("context, the task's own hypotheses") and own < material.index("H-0001 by ")
    assert "decides H-0001" not in material  # the route is context only: the draft does not decide it
    first = material.splitlines()
    assert stage_draft in first[1] and "decides H-0002@1" in first[2]  # the draft, then what it decides
    assert route_draft in material  # the route's draft is still there as the task's context


# -- round 3, H: a hypothesis task on a stage takes its route's envelope ---------------------------------------------------


def test_a_hypothesis_task_on_a_stage_takes_the_envelope_of_its_routes_tier_and_warns(project, rl):
    flow.tree(project, rl, draft=two_directions())  # route a (H-0001) is tier low; its stage P0 is H-0002
    ok(rl("tree", "receive", "D-0001", who=C))
    out = ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "1", "--reason",
                "P0 first", who=C))  # no --envelope
    assert "envelope from route H-0001's tier: 0.1 cpu·h (tier low of H1, from docs/constraints.md)" in out
    assert "H-0002 is a stage of H1's route (H-0001): its scientist tests it under that route's task" in out
    with project.read() as tx:
        assert tx.require("T-0001")["envelope"] == "0.1 cpu·h"


def test_a_stage_whose_route_has_no_tier_names_the_route_and_the_explicit_envelope(project, rl):
    notier = two_directions().replace("    tier: low\n", "", 1)  # route a has no tier
    flow.tree(project, rl, draft=notier)
    ok(rl("tree", "receive", "D-0001", who=C))
    code, _, err = rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "1", "--reason", "x",
                      who=C)
    assert code == 1 and "H-0002 is a stage of route H-0001: H1's tier is undecided" in err
    assert "or give --envelope" in err and "revise H-0002" not in err  # not a tier for the stage
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "1", "--reason", "x",
          "--envelope", "about 0.1 cpu·h", who=C))  # the explicit form still works


# -- series 2, 1: the page's list of conclusions follows each decision's own review ------------------------------------------


def conclusions_section(html_text: str) -> str:
    return html_text.split("<h3>假设结论")[1].split("<h3>中间结果")[0]


def delivery_lines(html_text: str) -> dict[str, str]:
    """The page's lines of delivered hypothesis tasks, by task."""
    import re
    section = html_text.split("<h3>已交付的假设任务")[1].split("<h3>中间结果")[0]
    return {re.search(r'mono">([^<]*)<', li).group(1): li for li in section.split("<li>")[1:] if 'mono">' in li}


def conclusion_items(html_text: str) -> dict[str, str]:
    """The <li> of the page's conclusions list by the hypotheses it names."""
    import re
    rows = conclusions_section(html_text).split("<h3>已交付的假设任务")[0]
    return {re.search(r"<b>([^<]*)</b>", li).group(1): li for li in rows.split("<li>")[1:]}


def test_the_page_marks_each_conclusion_by_its_own_review_and_keeps_the_routes_summary_off_a_stage(project, rl):
    from smooth_research import page
    flow.approved(project, rl, draft=two_directions())
    stage = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0002", "--status", "challenged",
                             "--rationale", "r", "--did", "the stage did X", "--means", "the stage means Y",
                             who=S)))["id"]
    ok(rl("decide", "--final", stage, who=S))  # a stage is finalized directly: no review
    route = draft(rl, "H-0001", "supported")
    rv = ask_review(rl, route)
    answer(rl, rv, route, "pass")
    ok(rl("decide", "--final", route, who=S))
    ok(rl("task", "deliver", "T-0001", "--conclusion", "The route succeeds via the alternate branch.", who=S))
    found = conclusion_items(page.render(project))
    st, ro = found["H-0002"], found["H-0001"]
    assert "未经评审" in st and "评审通过（RV-0001）" in ro  # each by the record of its own decision
    assert "The route succeeds" not in st + ro and "花费" not in st + ro  # no decision row carries the task's summary
    assert "the stage did X" in st and "the stage means Y" in st and stage in st and route in ro
    line = delivery_lines(page.render(project))["T-0001"]  # the delivery is a line of its own
    assert "The route succeeds via the alternate branch." in line and "花费" in line
    assert f"路线 H-0001：现行 {route} verdict/supported" in line
    assert "通过结论审核的" not in page.render(project)  # the heading no longer claims it for all of them


# -- series 2, 2: the receipt says what is missing before it suggests scheduling -------------------------------------------


NO_TIER = flow.DRAFT.replace("    tier: low\n", "")


def test_the_receipt_of_a_route_without_a_tier_says_what_is_missing_and_gives_no_command_that_fails(project, rl):
    flow.tree(project, rl, draft=NO_TIER)  # one approved main route, tier undecided
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "H-0001: no tier with a ceiling in docs/constraints.md yet" in out
    assert "rl hypothesis revise H-x --tier low|mid|high" in out and "an explicit envelope" in out
    assert "you schedule them" not in out
    code, _, err = rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "x",
                      who=C)
    assert code == 1 and "tier is undecided" in err  # the command the old receipt gave
    ok(rl("hypothesis", "revise", "H-0001", "--tier", "low", "--reason", "the user chose low", who=C))
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "no tier with a ceiling" not in out and "you schedule them" in out  # now it works as given
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "x", who=C))


def test_the_same_for_a_competing_candidate_and_a_mixed_approval_names_only_the_one_lacking(project, rl):
    flow.tree(project, rl, draft=COMPETING.replace("    tier: low\n", "", 1).replace("kind: main", "kind: competing"))
    assert flow.rows(project) == {"H-0001": "candidate", "H-0002": "candidate"}
    out = ok(rl("tree", "receive", "D-0001", who=C))  # a: no tier; b: tier low
    missing = next(line for line in out.splitlines() if "no tier with a ceiling" in line)
    assert missing.startswith("H-0001:") and "H-0002" not in missing
    assert "you schedule them" in out  # b can be scheduled as given


def test_a_lone_competing_candidate_without_a_tier_gets_no_scheduling_command(project, rl):
    flow.tree(project, rl, draft=NO_TIER.replace("kind: main", "kind: competing"))
    assert flow.row(project, "H-0001").kind == "candidate"
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "H-0001: no tier with a ceiling" in out and "you schedule them" not in out
    code, _, err = rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "x",
                      who=C)
    assert code == 1 and "tier is undecided" in err


# -- series 2, 3: a task made on a stage answers for that stage and below --------------------------------------------------


def stage_task(project, rl):
    """scientist-H1 holds the route task T-0001 and adds a branch H-0011 under the route; T-0002 targets stage H-0002 alone."""
    flow.approved(project, rl, draft=two_directions())
    ok(rl("hypothesis", "add", "--kind", "stage", "--parent", "H-0001", "--title", "Another branch", "--statement",
          "Passed if it holds.", "--purpose", "p", who=S))  # H-0011
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "2", "--reason", "P0 alone",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    with project.read() as tx:
        return tx.require("T-0002")["holder"]


def test_a_task_on_a_stage_does_not_call_the_routes_other_branch_its_own_in_the_pack_or_at_delivery(project, rl):
    own = stage_task(project, rl)
    assert own != S
    pack = ok(rl("pack", who=own))
    mine = pack.split("## Stages of your task")[1].split("\n## ")[0]
    assert "H-0002" in mine and "H-0003" in mine and "H-0011" not in mine  # the stage and the stages under it
    context = pack.split("## Other stages of the route")[1].split("\n## ")[0]
    assert "H-0011" in context and "H-0002" not in context  # the branch is context only
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "P0 is done", who=own))
    warned = out.split("stages not tested or retired:")[1].split("\n")[0]
    assert "H-0003" in warned and "H-0011" not in warned
    pack_route = ok(rl("pack", who=S)).split("## Stages of your route")[1].split("\n## ")[0]
    assert "H-0011" in pack_route and "H-0002" in pack_route  # the route's own task: the whole route, as it was


# -- series 2, 4: rl task check shows the decision finalized last ----------------------------------------------------------


def reverse_finals(rl, hid: str, who: str) -> tuple[str, str]:
    challenged, supported = draft(rl, hid, "challenged", who=who), draft(rl, hid, "supported", who=who)
    ok(rl("decide", "--final", supported, who=who))
    ok(rl("decide", "--final", challenged, who=who))  # the lower number is finalized last: it stands
    return challenged, supported


def test_the_task_check_shows_the_stage_decision_finalized_last_on_a_stage_task_and_a_route_task(project, rl):
    own = stage_task(project, rl)
    challenged, supported = reverse_finals(rl, "H-0002", own)
    out = ok(rl("task", "check", "T-0002", who=C))
    assert f"decision {challenged} (final): challenged" in out and f"decision {supported}" not in out
    challenged, supported = reverse_finals(rl, "H-0001", S)  # and on the route's own task
    out = ok(rl("task", "check", "T-0001", who=C))
    assert f"H-0001 by {S} · decision {challenged} (final): challenged" in out and f"decision {supported}" not in out


# -- series 2, 5: "in conclusion review" is a round that waits ------------------------------------------------------------


def test_the_page_shows_runs_while_the_drafts_of_a_stage_are_nobodys_review(project, rl):
    from smooth_research import page
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
          who="reviewer-RV-0001"))
    ok(rl("task", "dispatch", "T-0002", "--note", "one arm", who=S))
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "r1", "--arm", "single",
                           "--seed", 0, "--config", '{"k": 1}', "--minutes", 1, who="researcher-T-0002")))["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "running", who="researcher-T-0002"))
    assert page.collect(project)["steps"]["T-0001"].startswith("运行 0/1")
    old = draft(rl, "H-0002", "challenged")  # two drafts on the stage; the later one is finalized; no review asked
    new = draft(rl, "H-0002", "supported")
    ok(rl("decide", "--final", new, who=S))
    with project.read() as tx:
        assert tx.require(old)["state"] == "draft"  # the superseded draft stays as history
    assert page.collect(project)["steps"]["T-0001"].startswith("运行 0/1")  # not "in conclusion review"
    route = draft(rl, "H-0001", "supported")
    rv = ask_review(rl, route)  # a round that waits for its reviewer: it is shown, and the runs go on showing
    step = page.collect(project)["steps"]["T-0001"]
    assert step.startswith("运行 0/1") and "结论审核中（路线 H-0001）" in step
    answer(rl, rv, route, "pass")  # answered: it waits for nobody
    assert page.collect(project)["steps"]["T-0001"].startswith("运行 0/1")


# -- new series, round 1 ------------------------------------------------------------------------------------------------------

TWO_ROUTES = """\
why: two routes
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
    title: B holds
    statement: B holds.
    purpose: whether B holds
    source: docs/plan.md § Averaging
    tier: low
"""


def test_the_task_check_names_each_decisions_own_review_not_the_rounds_current_state(project, rl):  # A
    flow.tree(project, rl, draft=TWO_ROUTES)
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001,H-0002", "--priority", "1", "--reason", "both",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    both = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0001,H-0002", "--status",
                            "supported", "--rationale", "r", "--did", "d", "--means", "m", who=S)))["id"]
    rv = ask_review(rl, both)
    answer(rl, rv, both, "fail")
    ok(rl("decide", "--final", both, who=S))  # finalized after a failed review
    recheck = draft(rl, "H-0002", "challenged")  # only H-0002 is re-judged, in the same round
    ok(rl("review", "request", recheck, "--recheck-of", rv, who=S))
    answer(rl, rv, recheck, "pass")
    ok(rl("decide", "--final", recheck, who=S))
    out = ok(rl("task", "check", "T-0001", who=C))
    first, second = out.split("H-0002 by")[0], out.split("H-0002 by")[1]
    assert f"decision {both} (final): supported" in first and f"{rv} did not pass {both}" in first
    assert f"{rv} passed" not in first  # the round's later pass is of another draft
    assert f"decision {recheck} (final): challenged" in second and f"{rv} passed {recheck}" in second
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "challenged", "--rationale", "r", "--did",
          "d", "--means", "m", who=S))
    assert "no conclusion review" not in ok(rl("task", "check", "T-0001", who=C)).split("H-0002 by")[0]  # the chosen one


def test_the_task_check_says_a_draft_was_not_reviewed_when_its_round_moved_on(project, rl):  # A
    flow.tree(project, rl, draft=TWO_ROUTES)
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "a",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    first = draft(rl, "H-0001", "supported")
    rv = ask_review(rl, first)
    second = draft(rl, "H-0001", "challenged")
    ok(rl("review", "request", second, "--recheck-of", rv, who=S))  # the waiting review moved to the revised draft
    ok(rl("decide", "--final", first, who=S))
    out = ok(rl("task", "check", "T-0001", who=C))
    assert f"decision {first} (final): supported" in out and f"not reviewed: {rv} moved on to {second}" in out


def test_a_premise_lost_below_a_stage_task_reaches_the_holder_of_that_stage_task(project, rl):  # B
    flow.tree(project, rl, draft=two_directions())  # route a H-0001: stages H-0002 > H-0003 > ...; route b H-0006
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "1", "--reason", "P0 on",
          "--envelope", "about 0.1 cpu·h", who=C))  # T-0001 on the stage only: no task on the route
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    with project.read() as tx:
        own = tx.require("T-0001")["holder"]
    assert "H-0003" in ok(rl("pack", who=own)).split("## Stages of your task")[1]  # H-0003 is its own
    ok(rl("link", "H-0003", "assumes", "H-0006", who=own))  # a stage below the one the task is on
    d = draft(rl, "H-0006", "challenged", who="scientist-H2")
    ok(rl("decide", "--final", d, who="scientist-H2"))
    [item] = upstream(project, own)
    assert item.subject == "T-0001" and "H-0003 (stage H1.1.1)" in item.ask and f"({d})" in item.ask
    ok(rl("decide", "--kind", "route", "--targets", "H-0004", "--rationale", "a stage below, not the one", who=own))
    assert [i.key() for i in upstream(project, own)] == [item.key()]  # a sibling or below does not answer it
    ok(rl("decide", "--kind", "route", "--targets", "H-0002", "--rationale", "P1 goes on without it", who=own))
    assert not upstream(project, own)  # the top of its range answers it


def test_with_a_route_task_too_both_holders_are_told_of_a_change_below_the_stage_task(project, rl):  # B
    flow.approved(project, rl, draft=two_directions())  # T-0001 on the route H-0001 (scientist-H1)
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0002", "--priority", "2", "--reason", "P0 alone",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    ok(rl("task", "release", "T-0003", who=C))
    with project.read() as tx:
        own = tx.require("T-0002")["holder"]
    ok(rl("link", "H-0003", "assumes", "H-0006", who=own))
    d = draft(rl, "H-0006", "challenged", who="scientist-H2")
    ok(rl("decide", "--final", d, who="scientist-H2"))
    [route], [stage] = upstream(project, S), upstream(project, own)
    assert (route.subject, stage.subject) == ("T-0001", "T-0002") and route.key() != stage.key()
    ok(rl("decide", "--kind", "route", "--targets", "H-0002", "--rationale", "the stage task decides", who=own))
    assert not upstream(project, own) and upstream(project, S)  # each task is answered on its own


def test_the_routes_delivery_summary_is_shown_once_with_the_decision_in_effect(project, rl):  # C
    from smooth_research import page
    flow.approved(project, rl, draft=two_directions())
    both = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0001,H-0002", "--status",
                            "supported", "--rationale", "r", "--did", "first run", "--means", "it holds", who=S)))["id"]
    ok(rl("review", "answer", ask_review(rl, both), "--verdict", "pass", "--at", both, who="reviewer-RV-0001"))
    ok(rl("decide", "--final", both, who=S))
    again = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0001", "--status", "challenged",
                             "--rationale", "r", "--did", "replicated", "--means", "it does not hold", who=S)))["id"]
    ok(rl("review", "answer", ask_review(rl, again), "--verdict", "pass", "--at", again, who="reviewer-RV-0002"))
    ok(rl("decide", "--final", again, who=S))  # the route is judged again; the stage stays supported
    ok(rl("task", "deliver", "T-0001", "--conclusion", "The route failed replication.", who=S))
    found = conclusion_items(page.render(project))
    older, newer = found["H-0001, H-0002"], found["H-0001"]
    assert "challenged" in newer and "评审通过（RV-0002）" in newer and "it does not hold" in newer
    assert "supported" in older and "评审通过（RV-0001）" in older and "first run" in older
    assert "The route failed replication." not in older + newer and "花费" not in older + newer  # rows: their own only
    line = delivery_lines(page.render(project))["T-0001"]
    assert f"路线 H-0001：现行 {again} verdict/challenged" in line and "The route failed replication." in line
    assert conclusions_section(page.render(project)).count("The route failed replication.") == 1


def test_two_finalizations_of_the_route_alone_name_the_last_in_the_delivery_line(project, rl):  # C
    from smooth_research import page
    flow.approved(project, rl, draft=two_directions())
    first = draft(rl, "H-0001", "supported")
    ok(rl("decide", "--final", first, who=S))
    second = draft(rl, "H-0001", "challenged")
    ok(rl("decide", "--final", second, who=S))
    ok(rl("task", "deliver", "T-0001", "--conclusion", "The route failed.", who=S))
    section = conclusions_section(page.render(project))
    assert section.count("The route failed.") == 1
    line = delivery_lines(page.render(project))["T-0001"]
    assert f"现行 {second} verdict/challenged" in line and first not in line


def test_a_tier_with_no_ceiling_is_no_route_that_can_start_now_anywhere_the_table_is_read(project, rl):  # D
    flow.tree(project, rl)  # H-0001 at tier low, the only one the constraints give a ceiling
    ok(rl("hypothesis", "revise", "H-0001", "--tier", "high", "--reason", "the user asked for high", who=C))
    row = flow.row(project, "H-0001")
    assert row.kind == "ceiling" and not row.ready and not row.budget
    assert "tier high has no ceiling in docs/constraints.md: give --envelope" in row.text
    assert "within the project total it is yours to give, otherwise the user's" in row.text
    assert "tier undecided" not in row.text  # the tier is named: it is not the same as undecided
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "routes D-0001 covers: 1 (1 have a tier with no ceiling)" in out and "can start now" not in out
    assert "H-0001: no tier with a ceiling" in out and "you schedule them" not in out
    assert "can start now (the coordinator decides)" not in ok(rl("status"))
    pack = ok(rl("pack", who=C))
    ready = pack.split("## Schedule: routes that can start now")[1].split("\n## ")[0]
    assert "H-0001" not in ready and "(none)" in ready  # not among the routes that can start now
    assert row.line()[:60] in pack  # but listed with the others, with what is missing
    code, _, err = rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "x",
                      who=C)
    assert code == 1 and "no ceiling" in err  # the plain command does not work: that is why
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "x",
          "--envelope", "about 0.1 cpu·h", who=C))  # the explicit form does


def test_a_stage_in_review_does_not_hide_the_runs_of_the_route(project, rl):  # E
    from smooth_research import page
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
          who="reviewer-RV-0001"))
    ok(rl("task", "dispatch", "T-0002", "--note", "one arm", who=S))
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "r1", "--arm", "single",
                           "--seed", 0, "--config", '{"k": 1}', "--minutes", 1, who="researcher-T-0002")))["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "running", who="researcher-T-0002"))
    stage_draft = draft(rl, "H-0002", "supported")
    rv = ask_review(rl, stage_draft)  # only the stage's conclusion goes to review
    step = page.collect(project)["steps"]["T-0001"]
    assert step.startswith("运行 0/1") and step.endswith("结论审核中（阶段 H-0002）")  # both, and which is of what
    assert "<td>运行 0/1" in page.render(project) and "阶段 H-0002" in page.render(project)
    answer(rl, rv, stage_draft, "pass")
    assert page.collect(project)["steps"]["T-0001"].startswith("运行 0/1") and "审核" not in \
        page.collect(project)["steps"]["T-0001"]


def test_the_routes_step_sums_the_runs_of_all_its_unfinished_tasks_not_the_first_only(project, rl):  # E
    from smooth_research import page
    flow.approved(project, rl)
    with project.write() as tx:
        tx.create("Task", {"id": "T-0002", "title": "first", "kind": "execute", "state": "active", "revision": 1,
                           "creator": S, "holder": S})  # still in design, the scientist's
        tx.link("part_of", "T-0002", "T-0001")
        tx.create("Task", {"id": "T-0003", "title": "second", "kind": "execute", "state": "active", "revision": 1,
                           "creator": S, "holder": "researcher-T-0003"})  # dispatched and running
        tx.link("part_of", "T-0003", "T-0001")
        for n, state in ((1, "ended"), (2, "running")):
            tx.create("Run", {"id": f"RUN-000{n}", "task_id": "T-0003", "category": "evidence", "request_id": f"r{n}",
                              "spec": {"arm": f"a{n}"}, "spec_digest": "d", "attempt_count": 1})
            tx.link("of_task", f"RUN-000{n}", "T-0003")
            tx.create("Attempt", {"id": f"ATT-000{n}-1", "run_id": f"RUN-000{n}", "index": 1, "execution_state": state,
                                  "outcome": "success" if state == "ended" else "unknown", "result_status": "absent",
                                  "submitted_by": "researcher-T-0003", "resource": {"kind": "remote", "name": "cluster"}})
            tx.link("of_run", f"ATT-000{n}-1", f"RUN-000{n}")
    assert page.collect(project)["steps"]["T-0001"] == "运行 1/2"  # not "设计中": the second task's run shows


def test_the_routes_step_reads_a_child_task_that_nobody_holds(project, rl):  # E: a holder of None is no crash
    from smooth_research import page
    flow.approved(project, rl)
    with project.write() as tx:
        tx.create("Task", {"id": "T-0002", "title": "returned", "kind": "execute", "state": "active", "revision": 1,
                           "creator": S, "holder": None})
        tx.link("part_of", "T-0002", "T-0001")
    assert page.collect(project)["steps"]["T-0001"]
    assert "T-0001" in page.render(project)


def test_the_accept_receipt_names_the_route_decision_that_constrains_the_next_route(project, rl):  # F
    flow.tree(project, rl, draft=two_directions())  # routes H-0001 and H-0006
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "a first",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    ok(rl("decide", "--kind", "route", "--targets", "H-0006", "--rationale", "calibrate on independent data before B",
          who=C))  # D-0002, on H-0006's current revision
    ok(rl("decide", "--final", draft(rl, "H-0001"), who=S))
    ok(rl("task", "deliver", "T-0001", "--conclusion", "A holds", who=S))
    out = ok(rl("task", "accept", "T-0001", who=C))
    line = next(x for x in out.splitlines() if "can start now (yours to schedule)" in x)
    assert "H2 H-0006" in line and "route decision D-0002: rl show D-0002" in line  # the same text as the pack's row
    assert flow.row(project, "H-0006").line() in line and flow.row(project, "H-0006").line() in ok(rl("pack", who=C))


# -- new series, round 2 ------------------------------------------------------------------------------------------------------


def test_a_routes_own_upstream_change_is_answered_only_by_a_decision_on_it_or_one_citing_the_change(project, rl):  # G
    flow.approved(project, rl, draft=two_directions())  # T-0001 on route H-0001; route b is H-0006
    ok(rl("link", "H-0001", "assumes", "H-0006", who=S))  # the route itself takes b's claim as a premise
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    d = draft(rl, "H-0006", "challenged", who="scientist-H2")
    ok(rl("decide", "--final", d, who="scientist-H2"))
    [item] = upstream(project)
    assert item.note == "H-0001 assumes H-0006" and item.subject == "T-0001"
    ok(rl("decide", "--kind", "route", "--targets", "H-0002", "--rationale", "more calibration repeats", who=S))
    assert [i.key() for i in upstream(project)] == [item.key()]  # a decision on a stage: routine work, not an answer
    ok(rl("decide", "--kind", "route", "--targets", "H-0002", "--rationale", "P0 goes on, A does not need H-0006",
          "--based-on", d, who=S))
    assert not upstream(project)  # one that cites the changed decision answers it


def test_a_decision_on_the_route_itself_answers_its_own_upstream_change(project, rl):  # G
    flow.approved(project, rl, draft=two_directions())
    ok(rl("link", "H-0001", "assumes", "H-0006", who=S))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    ok(rl("decide", "--final", draft(rl, "H-0006", "challenged", who="scientist-H2"), who="scientist-H2"))
    assert upstream(project)
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "A is judged without H-0006", who=S))
    assert not upstream(project)


def reviewed_final(rl, d: str, n: int, who: str = S) -> None:
    """Ask a review of the draft, pass it (the round RV-000n) and finalize."""
    ok(rl("review", "answer", ask_review(rl, d), "--verdict", "pass", "--at", d, who=f"reviewer-RV-{n:04d}"))
    ok(rl("decide", "--final", d, who=who))


def test_a_task_sent_back_has_no_delivery_line_until_it_is_delivered_again(project, rl):  # H
    from smooth_research import page
    flow.approved(project, rl, draft=two_directions())
    first = draft(rl, "H-0001", "supported")
    reviewed_final(rl, first, 1)
    ok(rl("task", "deliver", "T-0001", "--conclusion", "The independent replication supports A.", who=S))
    assert f"现行 {first} verdict/supported" in delivery_lines(page.render(project))["T-0001"]
    ok(rl("task", "return", "T-0001", "--reason", "run it again with other seeds", who=C))
    second = draft(rl, "H-0001", "challenged")
    reviewed_final(rl, second, 2)  # judged again, before the second delivery
    html_text = page.render(project)
    assert "T-0001" not in delivery_lines(html_text)  # active: its earlier delivery is history
    assert "The independent replication supports A." not in conclusions_section(html_text)
    assert "challenged" in conclusion_items(html_text)["H-0001"]  # the decision rows go on with their own records
    ok(rl("task", "deliver", "T-0001", "--conclusion", "The replication failed.", who=S))
    line = delivery_lines(page.render(project))["T-0001"]
    assert f"现行 {second} verdict/challenged" in line and "The replication failed." in line
    assert "The independent replication supports A." not in conclusions_section(page.render(project))


def test_a_route_ended_by_a_stop_or_an_inconclusive_verdict_keeps_its_delivery_on_the_page(project, rl):  # I
    from smooth_research import page
    flow.approved(project, rl, draft=two_directions())
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0006", "--priority", "2", "--reason", "b",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    ok(rl("decide", "--final", draft(rl, "H-0001", "supported"), who=S))  # a route that was supported, then stopped
    stop = json.loads(ok(rl("--json", "decide", "--kind", "stop", "--targets", "H-0001", "--status", "retired",
                            "--rationale", "the replication costs too much", who=S)))["id"]
    reviewed_final(rl, stop, 1)
    ok(rl("task", "deliver", "T-0001", "--conclusion", "Stopped: the replication costs too much.", who=S))
    ok(rl("task", "accept", "T-0001", who=C))
    unsure = draft(rl, "H-0006", "inconclusive", who="scientist-H2")
    ok(rl("decide", "--final", unsure, who="scientist-H2"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "Inconclusive: too few seeds.", who="scientist-H2"))
    ok(rl("task", "accept", "T-0002", who=C))
    html_text = page.render(project)
    lines = delivery_lines(html_text)
    assert f"路线 H-0001：现行 {stop} stop/retired" in lines["T-0001"]
    assert "Stopped: the replication costs too much." in lines["T-0001"] and "花费" in lines["T-0001"]
    assert f"路线 H-0006：现行 {unsure} verdict/inconclusive" in lines["T-0002"]
    assert "Inconclusive: too few seeds." in lines["T-0002"] and "花费" in lines["T-0002"]
    assert f"另有 1 个结论为“不确定”（折叠）：{unsure}（H-0006）" in html_text  # the folded one names what it is of
    assert "supported" in conclusion_items(html_text)["H-0001"]  # the older supported row keeps its own record


def test_one_task_on_two_routes_is_one_delivery_line_naming_both_with_their_decisions(project, rl):  # J
    from smooth_research import page
    flow.tree(project, rl, draft=TWO_ROUTES)
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001,H-0002", "--priority", "1", "--reason", "both",
          "--envelope", "about 0.1 cpu·h", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    a, b = draft(rl, "H-0001", "supported"), draft(rl, "H-0002", "challenged")
    reviewed_final(rl, a, 1)
    reviewed_final(rl, b, 2)
    ok(rl("task", "deliver", "T-0001", "--conclusion", "A is supported, B is challenged.", who=S))
    html_text = page.render(project)
    line = delivery_lines(html_text)["T-0001"]
    assert f"路线 H-0001：现行 {a} verdict/supported" in line and f"路线 H-0002：现行 {b} verdict/challenged" in line
    assert conclusions_section(html_text).count("A is supported, B is challenged.") == 1  # once, with one use figure
    rows = conclusion_items(html_text)
    assert line.count("花费") == 1 and not any("花费" in row for row in rows.values())  # one use figure, not in the rows
    assert "评审通过（RV-0001）" in rows["H-0001"] and "评审通过（RV-0002）" in rows["H-0002"]  # their own reviews


def test_a_scientists_own_trial_run_shows_on_the_routes_step(project, rl):  # K
    from smooth_research import page
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")  # T-0002 is the scientist's, in design
    assert page.collect(project)["steps"]["T-0001"] == "设计中"
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--trial", "--request-id", "t1",
                           "--arm", "single", "--seed", 0, "--config", '{"k": 1}', "--minutes", 90, who=S)))["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "running", who=S))  # 90 minutes, on the scientist's own task
    assert page.collect(project)["steps"]["T-0001"].startswith("运行 0/1")  # not "设计中": the run is a run
    ok(rl("review", "request", draft(rl, "H-0002", "supported"), who=S))  # another stage goes to review
    step = page.collect(project)["steps"]["T-0001"]
    assert step.startswith("运行 0/1") and step.endswith("结论审核中（阶段 H-0002）")


def test_a_delivered_task_still_shows_its_open_runs_and_waiting_reviews(project, rl):  # K
    from smooth_research import page
    flow.designed(project, rl, draft=two_directions(), hypotheses="H-0003")
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
          who="reviewer-RV-0001"))
    ok(rl("task", "dispatch", "T-0002", "--note", "one arm", who=S))
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "r1", "--arm", "single",
                           "--seed", 0, "--config", '{"k": 1}', "--minutes", 1, who="researcher-T-0002")))["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "running", who="researcher-T-0002"))
    ok(rl("review", "request", draft(rl, "H-0002", "supported"), who=S))  # a stage's review waits
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "A holds so far", who=S))  # delivered with these open
    assert "open-children" in out
    step = page.collect(project)["steps"]["T-0001"]
    assert step.startswith("结论已交付，等协调者接收") and "运行 0/1" in step and step.endswith("结论审核中（阶段 H-0002）")


def test_a_review_of_a_draft_on_a_route_and_a_stage_names_each_by_its_kind(project, rl):  # K
    from smooth_research import page
    flow.approved(project, rl, draft=two_directions())
    both = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0001,H-0002", "--status",
                            "supported", "--rationale", "r", "--did", "d", "--means", "m", who=S)))["id"]
    ask_review(rl, both)
    assert page.collect(project)["steps"]["T-0001"].endswith("结论审核中（路线 H-0001, 阶段 H-0002）")


def test_a_trial_run_on_the_routes_own_task_shows_before_and_after_delivery(project, rl):  # L
    from smooth_research import page
    flow.approved(project, rl, draft=two_directions())  # T-0001 on the route, held by scientist-H1, no child task
    assert page.collect(project)["steps"]["T-0001"] == "设计中"
    ok(rl("run", "register", "--task", "T-0001", "--trial", "--request-id", "trial", "--minutes", 90, who=S))
    ok(rl("run", "record", "--attempt", "ATT-0001-1", "--state", "running", who=S))
    assert page.collect(project)["steps"]["T-0001"].startswith("运行 0/1")  # on the task itself, not a child's
    ok(rl("decide", "--final", draft(rl, "H-0001"), who=S))
    ok(rl("review", "request", draft(rl, "H-0002", "supported"), who=S))  # a stage goes to review
    ok(rl("task", "deliver", "T-0001", "--conclusion", "A holds so far", who=S))
    step = page.collect(project)["steps"]["T-0001"]
    assert step.startswith("结论已交付，等协调者接收；运行 0/1") and step.endswith("结论审核中（阶段 H-0002）")
