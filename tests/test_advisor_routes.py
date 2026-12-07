"""The advisor reads the evidence of routes, its advice reaches the scientists of the routes being tested, and a scientist
that has no stage left takes stock and proposes stages through a plan review (design 2026-12-07, 3, 5 and 6)."""

import json
import time
from pathlib import Path

import flow
from flow import ok
from test_routes import two_directions

from smooth_research import evidence_view, pack, tree
from smooth_research.research import route_idle

C, S, AD, REVIEWER = "coordinator", "scientist-H1", "advisor-AD-0001", "reviewer-RV-0002"

ROUTE_WITH_STAGE = flow.DRAFT + """\
  - key: gate
    kind: stage
    parent: main
    title: Mean of three beats one
    statement: Passed when mean3 has the lower error on seed 0, failed when it does not.
    purpose: whether the first gate passes
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
"""


def write(path: str, text: str) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
    return path


def settled_stage(project, rl) -> str:
    """The route H-0001 with one stage H-0002 whose experiment ran: the scientist accepts the researcher's task, writes the
    stage's verdict D-0003 on EV-0001 and finalizes it (the last stage is decided). Returns the finalize output."""
    flow.delivered(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0002", "--status", "supported", "--rationale",
          "the first gate holds", "--supports", "EV-0001", "--did", "simulated both arms", "--means", "mean3 is lower",
          who=S))
    return ok(rl("decide", "--final", "D-0003", who=S))


def ticket(project, tid: str) -> dict:
    with project.read() as tx:
        return tx.require(tid, "Ticket")


# -- the consultation names its routes ----------------------------------------------------------------------------------


def test_a_consultation_names_its_routes_by_label_by_stage_or_all(project, rl):
    flow.approved(project, rl, draft=two_directions())  # H-0001 (H1) with stages H-0002.., H-0006 (H2) with H-0007..
    out = ok(rl("advise", "ask", "--question", "why did it fail?", "--routes", "H1,H-0007", who=C))
    assert "AD-0001 waits for an advisor, about H-0001, H-0006" in out  # the stage stands for its route
    assert ticket(project, "AD-0001")["routes"] == ["H-0001", "H-0006"]
    ok(rl("advise", "ask", "--question", "everything", "--routes", "all", who=C))
    assert ticket(project, "AD-0002")["routes"] == ["H-0001", "H-0006"]
    ok(rl("advise", "ask", "--question", "mine", who=S))  # a scientist that names none asks about its own route
    assert ticket(project, "AD-0003")["routes"] == ["H-0001"]
    ok(rl("advise", "ask", "--question", "in general", who=C))  # anyone else about none in particular
    assert ticket(project, "AD-0004").get("routes") is None
    code, out, err = rl("advise", "ask", "--question", "x", "--routes", "T-0001", who=C)
    assert code != 0 and "T-0001" in err  # an id that is no hypothesis is refused, naming it


def test_the_advisors_pack_lists_the_routes_and_the_card_has_the_paragraph_for_routes_only_then(project, rl):
    flow.approved(project, rl, draft=two_directions())
    ok(rl("advise", "ask", "--question", "what next?", "--routes", "H1", who=C))
    text = ok(rl("pack", who=AD))
    assert "A consultation on routes" in text and "## Routes: stages, standing, evidence" in text
    assert "H-0001 claim:" in text and "H-0002 gate:" in text and "H-0001 standing: no decision yet" in text
    assert "routes: H-0001" in text and "H-0006" not in text.split("## Routes")[1]  # only the route it is about
    ok(rl("advise", "ask", "--question", "in general", who=C))
    other = ok(rl("pack", who="advisor-AD-0002"))
    assert "Assess the state and the evidence" in other
    assert "A consultation on routes" not in other and "## Routes: stages" not in other
    assert pack.BUDGETS["advisor"] == 12000


# -- what the records say about a route ------------------------------------------------------------------------------


def test_rl_hypothesis_evidence_reads_the_stages_their_verdicts_the_evidence_and_the_experiments(project, rl):
    settled_stage(project, rl)
    out = ok(rl("hypothesis", "evidence", "H1", who=S))
    assert "H-0001 route H1 [active/untested] tier low: Averaging helps" in out
    assert "H-0002 stage H1.1 [active/supported]: Mean of three beats one" in out
    assert "H-0002 gate: Passed when mean3 has the lower error" in out
    assert "H-0002 standing: D-0003 verdict supported (final): the first gate holds" in out
    assert "H-0001 route decisions: D-0001 (final)" in out and "D-0002 (final) simulate" in out
    assert "EV-0001 [diagnostic/" in out and "supports H-0002 (H1.1): mean3 error lower" in out and "results RES-" in out
    assert "E-0001@" in out and "tests H-0002: is mean3 better?" in out
    assert ok(rl("hypothesis", "evidence", who=S)) == out  # a scientist that names none: its own route
    assert ok(rl("hypothesis", "evidence", "H-0002", who=C)) == out  # a stage names its route
    assert "H-0001 claim:" in ok(rl("--read-only", "hypothesis", "evidence", "all", who=C))


def test_the_evidence_no_verdict_rests_on_yet_is_listed_for_the_advisor_asked_before_the_verdict(project, rl):
    flow.delivered(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")  # delivered: EV-0001 is written, no verdict yet
    ok(rl("task", "accept", "T-0002", who=S))
    out = ok(rl("hypothesis", "evidence", "H1", who=S))
    row = next(line for line in out.splitlines() if line.startswith("EV-0001"))
    assert "no final verdict of H1 rests on it yet; its experiment tests H-0002 (H1.1)" in row and "results RES-" in row
    ok(rl("advise", "ask", "--question", "what do the results say?", "--routes", "H1", who=C))
    assert row in ok(rl("pack", who=AD))  # the same row in the advisor's pack
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0002", "--status", "supported", "--rationale", "holds",
          "--supports", "EV-0001", "--did", "d", "--means", "m", who=S))
    assert "no final verdict of H1 rests on it yet" in ok(rl("hypothesis", "evidence", "H1", who=S))  # a draft is not one
    ok(rl("decide", "--final", "D-0003", who=S))
    out = ok(rl("hypothesis", "evidence", "H1", who=S))  # once a final verdict rests on it, it says where it bears
    assert "no final verdict" not in out and "supports H-0002 (H1.1)" in out


def test_evidence_an_inconclusive_verdict_rests_on_is_listed_as_cited_not_as_unjudged(project, rl):
    flow.delivered(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0002", "--status", "inconclusive", "--rationale",
          "the gap is within the noise", "--based-on", "EV-0001", "--did", "d", "--means", "m", who=S))
    ok(rl("decide", "--final", "D-0003", who=S))  # it rests on EV-0001 and says neither that it supports nor challenges
    out = ok(rl("hypothesis", "evidence", "H1", who=S))
    row = next(line for line in out.splitlines() if line.startswith("EV-0001"))
    assert "cited by D-0003 on H-0002 (H1.1)" in row and "no final verdict" not in row
    ok(rl("advise", "ask", "--question", "what next?", "--routes", "H1", who=C))
    assert row in ok(rl("pack", who=AD))


def test_an_evidence_row_names_the_final_verdict_that_stands_when_two_cite_it(project, rl):
    flow.delivered(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")
    ok(rl("task", "accept", "T-0002", who=S))
    for why in ("the full analysis", "a first reading"):  # D-0003 and D-0004, both drafts that cite EV-0001
        ok(rl("decide", "--kind", "verdict", "--targets", "H-0002", "--status", "inconclusive", "--rationale", why,
              "--based-on", "EV-0001", "--did", "d", "--means", "m", who=S))
    ok(rl("decide", "--final", "D-0004", who=S))
    ok(rl("decide", "--final", "D-0003", who=S))  # finalized last: the one that stands
    row = next(line for line in ok(rl("hypothesis", "evidence", "H1", who=S)).splitlines() if line.startswith("EV-0001"))
    assert "cited by D-0003 on H-0002" in row and "D-0004" not in row


def test_the_evidence_another_routes_verdict_rests_on_is_in_that_routes_view_with_the_tests_of_its_design(project, rl):
    flow.delivered(project, rl, draft=two_directions(), hypotheses="H-0002")  # E-0001 tests H-0002, a stage of route H1
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0007", "--status", "inconclusive", "--rationale",
          "the baseline of the other route says nothing here", "--based-on", "EV-0001", "--did", "d", "--means", "m", who=S))
    ok(rl("decide", "--final", "D-0003", who=S))  # route H2's first stage rests on the evidence of route H1's experiment
    out = ok(rl("hypothesis", "evidence", "H2", who=S))
    row = next(line for line in out.splitlines() if line.startswith("EV-0001"))
    assert "cited by D-0003 on H-0007 (H2.1)" in row
    ran = next(line for line in out.splitlines() if line.startswith("E-0001@1"))
    assert "ran for EV-0001" in ran and "tests H-0002:" in ran  # what the experiment tests, not "-" for this route
    home = next(line for line in ok(rl("hypothesis", "evidence", "H1", who=S)).splitlines() if line.startswith("EV-0001"))
    assert "no final verdict of H1 rests on it yet" in home  # the route that ran it says so of itself, not of all


def test_an_evidence_row_carries_the_flags_written_on_it_and_the_attempts_it_cites(project, rl):
    flow.dispatched(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")
    r = "researcher-T-0002"
    ok(rl("run", "register", "--task", "T-0002", "--request-id", "t", "--trial", who=r))
    ok(rl("run", "record", "--attempt", "ATT-0001-1", "--state", "ended", "--outcome", "success", who=r))
    out = ok(rl("evidence", "add", "--task", "T-0002", "--summary", "the trial looked better", "--level", "diagnostic",
                "--attempts", "ATT-0001-1", who=r))
    assert "[not-evidence]" in out
    row = next(line for line in ok(rl("hypothesis", "evidence", "H1", who=S)).splitlines() if line.startswith("EV-0001"))
    assert "· attempts ATT-0001-1" in row and "· flags not-evidence" in row
    ok(rl("advise", "ask", "--question", "was it better?", "--routes", "H1", who=C))
    assert row in ok(rl("pack", who=AD))  # the advisor reads the same warning


def test_a_design_that_ran_is_listed_as_it_was_sealed_after_the_experiment_is_revised(project, rl):
    settled_stage(project, rl)
    ok(rl("experiment", "set", "E-0001", "--question", "is the median of three better?", "--reason", "a second look",
          who=S))
    out = ok(rl("hypothesis", "evidence", "H1", who=S))
    sealed = next(line for line in out.splitlines() if line.startswith("E-0001@1"))
    assert "[sealed " in sealed and "ran for EV-0001" in sealed and "tests H-0002: is mean3 better?" in sealed
    draft = next(line for line in out.splitlines() if line.startswith("E-0001@2"))
    assert "[draft]" in draft and "tests H-0002: is the median of three better?" in draft
    assert "· experiment E-0001@1" in next(line for line in out.splitlines() if line.startswith("EV-0001"))


def test_evidence_beyond_what_is_shown_is_folded_into_its_ids():
    view = evidence_view.RouteView("H-0001", ["H-0001 claim: c"], ["EV-0001 a", "EV-0002 b", "EV-0003 c"], ["E-0001 e"])
    lines = view.lines(shown=1)
    assert lines == ["H-0001 claim: c", "EV-0001 a", "(+2 more evidence rows, folded: EV-0002 EV-0003; rl show EV-x)",
                     "E-0001 e"]
    assert view.lines(shown=None)[1:4] == ["EV-0001 a", "EV-0002 b", "EV-0003 c"]


def test_the_advisors_pack_keeps_the_standing_lines_and_names_the_evidence_it_cuts(project, rl, monkeypatch):
    settled_stage(project, rl)
    ok(rl("advise", "ask", "--question", "why did it pass?", "--routes", "H1", who=C))
    full = ok(rl("pack", who=AD))
    assert "EV-0001 [diagnostic/" in full and "H-0002 standing: D-0003 verdict supported" in full
    whole = len(full[full.index("## Advice card"):])
    monkeypatch.setitem(pack.BUDGETS, "advisor", whole - 30)  # little room: the evidence goes first, the standing stays
    small = ok(rl("pack", who=AD))
    assert "H-0001 claim:" in small and "H-0002 standing: D-0003 verdict supported" in small
    assert "EV-0001 [diagnostic/" not in small and "(cut" in small and "EV-0001" in small
    assert "rl hypothesis evidence H-0001" in small  # and the command that gets it back
    monkeypatch.setitem(pack.BUDGETS, "advisor", whole - 200)  # none: the claims and gates go too, the heads stay
    tiny = ok(rl("pack", who=AD))
    assert "H-0001 standing: no decision yet" in tiny and "H-0002 standing: D-0003 verdict supported" in tiny
    assert "H-0001 route H1 [active/untested]" in tiny and "H-0002 stage H1.1 [active/supported]" in tiny
    assert "H-0001 claim:" not in tiny and "H-0002 gate:" not in tiny


# -- advice reaches the scientists of the routes being tested ------------------------------------------------------------


def answered(project, rl, who: str = C, routes: str = "all") -> str:
    ok(rl("advise", "ask", "--question", "what next?", "--routes", routes, who=who))
    write("research/work/advice-AD-0001.md", "# Advice\n\nA stage for H-0001: five seeds.\n")
    return ok(rl("--json", "advise", "answer", "AD-0001", "--doc", "research/work/advice-AD-0001.md", who=AD))


def advice_items(project, who: str) -> list:
    return [i for i in flow.items(project, who) if i.type == "advice"]


def test_advice_on_routes_reaches_the_scientist_of_each_route_being_tested_and_clears_with_its_decision(project, rl):
    flow.approved(project, rl, draft=two_directions())  # only H-0001 has a task: scientist-H1; H-0006 is not scheduled
    out = json.loads(answered(project, rl))
    assert out["wake"] == [C, S] and "coordinator, scientist-H1 are told" in out["summary"]
    mine = advice_items(project, S)
    assert len(mine) == 1 and mine[0].subject == "AD-0001"
    assert "rl decide --kind route --targets H-0001 --based-on AD-0001" in mine[0].ask
    assert "rl hypothesis add --kind stage" in mine[0].ask and "--motivated-by D-x" in mine[0].ask
    assert mine[0].cmd == "rl show DOC-0002@1" or mine[0].cmd.startswith("rl show DOC-")
    assert [i.subject for i in advice_items(project, C)] == ["AD-0001"]  # the asker's own item
    assert not advice_items(project, "scientist-H2")  # a route with no task open has no scientist to reach
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--based-on", "AD-0001", "--rationale",
          "adopt the five seeds; decline the rest: too costly", who=S))
    assert not advice_items(project, S)  # a decision that rests on the advice clears the scientist's item


def test_the_scientist_who_asked_has_one_item_not_two(project, rl):
    flow.approved(project, rl, draft=two_directions())
    out = json.loads(answered(project, rl, who=S, routes="H1"))
    assert out["wake"] == [S]
    assert len(advice_items(project, S)) == 1


def test_the_scientist_who_asked_about_its_routes_keeps_the_item_until_a_decision_rests_on_the_advice(project, rl):
    flow.approved(project, rl, draft=two_directions())
    answered(project, rl, who=S, routes="H1")
    assert len(advice_items(project, S)) == 1
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "an unrelated choice", who=S))
    assert len(advice_items(project, S)) == 1  # a decision that does not rest on the advice does not settle it
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--based-on", "AD-0001", "--rationale",
          "adopt the five seeds; decline the rest: too costly", who=S))
    assert not advice_items(project, S)


def test_a_decision_written_while_the_answer_was_awaited_does_not_settle_the_advice(project, rl):
    flow.approved(project, rl, draft=two_directions())
    ok(rl("advise", "ask", "--question", "what next?", "--routes", "H1", who=S))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--based-on", "AD-0001", "--rationale",
          "wait for this consultation; the baseline first", who=S))
    time.sleep(1.1)  # the answer is a later second than the decision
    write("research/work/advice-AD-0001.md", "# Advice\n\nA cheaper stage for H-0001: five seeds.\n")
    ok(rl("advise", "answer", "AD-0001", "--doc", "research/work/advice-AD-0001.md", who=AD))
    assert len(advice_items(project, S)) == 1  # the answer is new: the decision before it did not read it
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--based-on", "AD-0001", "--rationale",
          "adopt the five seeds", who=S))
    assert not advice_items(project, S)


def test_a_decision_in_the_same_second_as_the_answer_counts_by_where_it_stands_in_the_log(project, rl, monkeypatch):
    from smooth_research import research, reviews, store
    from smooth_research.util import now_utc
    flow.approved(project, rl, draft=two_directions())
    stamp = now_utc()
    for module in (store, research, reviews):
        monkeypatch.setattr(module, "now_utc", lambda: stamp)  # everything below happens in one second
    ok(rl("advise", "ask", "--question", "what next?", "--routes", "H1", who=S))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--based-on", "AD-0001", "--rationale",
          "wait for this consultation; the baseline first", who=S))
    write("research/work/advice-AD-0001.md", "# Advice\n\nA cheaper stage for H-0001: five seeds.\n")
    ok(rl("advise", "answer", "AD-0001", "--doc", "research/work/advice-AD-0001.md", who=AD))
    assert len(advice_items(project, S)) == 1  # the decision came first in the log
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--based-on", "AD-0001", "--rationale",
          "adopt the five seeds", who=S))
    assert not advice_items(project, S)  # this one came after it


def test_a_tree_request_opened_before_the_consultation_does_not_clear_its_item(project, rl):
    flow.approved(project, rl, draft=two_directions())
    path = write("research/work/options.md", "# Options\n\nA: five seeds.\nB: a larger model.\n")
    ok(rl("tree", "open", "--from", path, "--note", "the user: A only, B later", who=C))  # the file's earlier use
    ok(rl("advise", "ask", "--question", "what about B?", "--routes", "all", who=C))
    ok(rl("advise", "answer", "AD-0001", "--doc", path, who=AD))  # the advisor answers with the same file
    assert [i.subject for i in advice_items(project, C)] == ["AD-0001"]  # it was not handed over for this answer
    ok(rl("tree", "open", "--from", path, "--note", "the user: now B", who=C))  # handed over again, after the question
    assert not advice_items(project, C)


def test_an_answer_the_coordinator_takes_to_the_tree_builder_clears_its_item(project, rl):
    flow.approved(project, rl, draft=two_directions())
    answered(project, rl)
    assert [i.subject for i in advice_items(project, C)] == ["AD-0001"]
    ok(rl("tree", "open", "--from", "research/work/advice-AD-0001.md", "--note", "the user: take the first one",
          who=C))
    assert not advice_items(project, C)  # the user took it forward: nothing more waits on the coordinator
    assert [i.subject for i in advice_items(project, S)] == ["AD-0001"]  # the route's scientist decides its own stages


# -- no stage left: the hint, the plan review ------------------------------------------------------------------------------


def test_the_last_stage_decided_tells_the_scientist_there_is_no_stage_left_and_where_to_read_what_to_do(project, rl):
    out = settled_stage(project, rl)
    assert "no stage of H-0001 is left to do and it has no verdict" in out and "rl guide extend-route" in out
    text = ok(rl("pack", who=S))
    assert "No stage of H-0001 is left to do and it has no verdict" in text
    assert "rl guide extend-route" in text.split("## Stages of your route")[1].split("##")[0]


def test_a_route_with_an_undecided_stage_or_a_draft_verdict_is_not_idle(project, rl):
    flow.delivered(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")
    ok(rl("task", "accept", "T-0002", who=S))
    with project.read() as tx:
        from smooth_research.research import route_idle
        assert not route_idle(tx, "H-0001")  # its stage is not decided
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0002", "--status", "supported", "--rationale", "holds",
          "--supports", "EV-0001", "--did", "d", "--means", "m", who=S))
    with project.read() as tx:
        assert not route_idle(tx, "H-0001")  # a draft is being worked on
    out = ok(rl("decide", "--final", "D-0003", who=S))
    assert "rl guide extend-route" in out
    ok(rl("hypothesis", "add", "--kind", "stage", "--parent", "H-0001", "--title", "five seeds", "--statement",
          "passes when the gap holds on five seeds, fails when it does not", "--purpose", "robustness", "--cost",
          "about 0.05 cpu·h", who=S))
    with project.read() as tx:
        assert not route_idle(tx, "H-0001")  # a new stage is a stage to do


def test_a_plan_review_checks_the_stages_a_scientist_proposes_before_they_are_added(project, rl):
    settled_stage(project, rl)
    analysis = write("research/work/T-0001/analysis.md",
                     "# Taking stock\n\nThe first gate passed (EV-0001, RES-0001). Proposed stage: five seeds.\n")
    out = ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", analysis,
                "--based-on", "EV-0001", who=S))
    assert "D-0004 route draft on H-0001" in out and "rl review request D-0004" in out
    with project.read() as tx:
        assert tx.require("D-0004")["state"] == "draft"
        assert tx.require("H-0001")["evidence_status"] == "untested"  # a route decision changes no hypothesis
    out = ok(rl("review", "request", "D-0004", who=S))
    assert "RV-0002 waits for its reviewer: plan review of D-0004" in out
    assert ticket(project, "RV-0002")["review_kind"] == "plan"
    text = ok(rl("pack", who=REVIEWER))
    assert "The standard of this review (plan" in text and "The standard of this review (design or code)" not in text
    assert "Taking stock" in text and "draft route decision D-0004 (draft) by scientist-H1" in text  # what it reviews
    assert "H-0002 standing: D-0003 verdict supported" in text and "EV-0001 [diagnostic/" in text  # and the evidence
    ok(rl("review", "answer", "RV-0002", "--verdict", "fail", "--at", "D-0004", "--findings", json.dumps([
        {"category": "method", "severity": "medium", "text": "no cheaper test was considered", "loc": "D-0004"}]),
        who=REVIEWER))
    mine = [i for i in flow.items(project, S) if i.type == "review-verdict"]
    assert len(mine) == 1 and "the plan review did not pass (1 finding(s) open)" in mine[0].ask
    assert "rl guide extend-route" in mine[0].ask and mine[0].cmd == "rl review request D-y --recheck-of RV-0002"
    revised = write("research/work/T-0001/analysis2.md", "# Taking stock again\n\nFive seeds, cheaper than ten.\n")
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", revised, "--based-on",
          "EV-0001", who=S))
    ok(rl("review", "request", "D-0005", "--recheck-of", "RV-0002", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0005", "--close",
          json.dumps([{"n": 1, "status": "fixed"}]), who=REVIEWER))
    mine = [i for i in flow.items(project, S) if i.type == "review-verdict"]
    assert len(mine) == 1 and "rl decide --final D-0005" in mine[0].ask and "rl hypothesis add --kind stage" in mine[0].ask
    out = ok(rl("decide", "--final", "D-0005", who=S))
    assert "D-0005 final (route decision on H-0001)" in out and "--motivated-by D-0005" in out
    with project.read() as tx:
        assert tx.require("D-0005")["state"] == "final" and not tx.require("D-0005").get("flags")
        assert {e["id"] for e in tx.out("D-0005", "based_on")} >= {"EV-0001", "RV-0002"}  # the review it passed
        assert tx.require("H-0001")["evidence_status"] == "untested" and tx.require("H-0001")["disposition"] == "active"
    ok(rl("hypothesis", "add", "--kind", "stage", "--parent", "H-0001", "--title", "five seeds", "--statement",
          "passes when the gap holds on five seeds, fails when it does not", "--purpose", "robustness", "--cost",
          "about 0.05 cpu·h", "--motivated-by", "D-0005", who=S))
    assert "[plan]" not in ok(rl("pack", who=S)) and "No stage of H-0001" not in ok(rl("pack", who=S))


def test_a_scientist_that_reported_after_a_failed_plan_review_is_not_asked_to_report_again(project, rl):
    settled_stage(project, rl)
    analysis = write("research/work/T-0001/analysis.md", "# Taking stock\n\nFive seeds.\n")
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", analysis, "--based-on",
          "EV-0001", who=S))
    ok(rl("review", "request", "D-0004", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "fail", "--findings", json.dumps([
        {"category": "method", "severity": "medium", "text": "no significant need", "loc": "D-0004"}]), "--at",
        "D-0004", who=REVIEWER))
    verdicts = [i for i in flow.items(project, S) if i.type == "review-verdict"]
    assert len(verdicts) == 1 and 'rl request --stuck "RV-0002: .." --options .. --recommend ..' in verdicts[0].ask
    ok(rl("request", "--stuck", "old data: store it under A or B?", "--options", "A | B", "--recommend", "A", who=S))
    assert [i.type for i in flow.items(project, S) if i.type == "review-verdict"] == ["review-verdict"]  # another matter
    ok(rl("request", "--stuck", "AD-0004: which archive holds the calibration data?", "--options", "A | B",
          "--recommend", "A", who=S))  # AD-0004 is not D-0004, the draft under review
    assert [i.type for i in flow.items(project, S) if i.type == "review-verdict"] == ["review-verdict"]
    ok(rl("request", "--stuck", "RV-0002: the plan review found no significant need for more stages", "--options",
          "decide on the evidence | one stage at its cost | another route", "--recommend", "decide on the evidence",
          who=S))
    assert not [i for i in flow.items(project, S) if i.type == "review-verdict"]  # it did what the item asked


def test_a_plan_a_revised_one_replaced_does_not_hide_the_next_time_the_route_has_no_stage_left(project, rl):
    settled_stage(project, rl)
    first = write("research/work/T-0001/analysis.md", "# Taking stock\n\nFive seeds (EV-0001).\n")
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", first, "--based-on",
          "EV-0001", who=S))
    ok(rl("review", "request", "D-0004", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "fail", "--findings", json.dumps([
        {"category": "method", "severity": "medium", "text": "no cheaper test", "loc": "D-0004"}]), "--at", "D-0004",
        who=REVIEWER))
    second = write("research/work/T-0001/analysis2.md", "# Again\n\nThree seeds are cheaper.\n")
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", second, "--based-on",
          "EV-0001", who=S))
    ok(rl("review", "request", "D-0005", "--recheck-of", "RV-0002", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0005", "--close",
          json.dumps([{"n": 1, "status": "fixed"}]), who=REVIEWER))
    ok(rl("decide", "--final", "D-0005", who=S))
    ok(rl("hypothesis", "add", "--kind", "stage", "--parent", "H-0001", "--title", "three seeds", "--statement",
          "passes when the gap holds on three seeds, fails when it does not", "--purpose", "robustness", "--cost",
          "about 0.03 cpu·h", "--motivated-by", "D-0005", who=S))
    with project.read() as tx:
        assert tx.require("D-0004")["state"] == "draft"  # the replaced draft stays in the records, as history
        assert not route_idle(tx, "H-0001")  # a stage to do
    ok(rl("decide", "--kind", "stop", "--targets", "H-0003", "--status", "retired", "--rationale", "not worth it",
          who=S))
    out = ok(rl("decide", "--final", "D-0006", who=S))
    assert "no stage of H-0001 is left to do" in out and "rl guide extend-route" in out
    assert "No stage of H-0001 is left to do" in ok(rl("pack", who=S))


def test_a_plan_under_review_is_not_replaced_by_another_sessions_route_decision(project, rl):
    settled_stage(project, rl)
    analysis = write("research/work/T-0001/analysis.md", "# Taking stock\n\nFive seeds.\n")
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", analysis, "--based-on",
          "EV-0001", who=S))
    ok(rl("review", "request", "D-0004", who=S))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "the budget is kept until Monday", who=C))
    with project.read() as tx:
        assert not route_idle(tx, "H-0001")  # the coordinator's decision is not a new version of the scientist's plan
    assert "No stage of H-0001" not in ok(rl("pack", who=S))


def test_a_choice_the_scientist_records_meanwhile_does_not_replace_a_plan_in_review_or_waiting_to_be_finalized(project, rl):
    settled_stage(project, rl)
    analysis = write("research/work/T-0001/analysis.md", "# Taking stock\n\nFive seeds.\n")
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", analysis, "--based-on",
          "EV-0001", who=S))
    ok(rl("review", "request", "D-0004", who=S))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "the advice: decline the new loss function",
          who=S))  # a choice, final at once: D-0005, by the same scientist
    with project.read() as tx:
        assert not route_idle(tx, "H-0001")  # the plan is still with its reviewer
    assert "No stage of H-0001" not in ok(rl("pack", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0004", who=REVIEWER))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "and decline the larger model too", who=S))
    mine = [i for i in flow.items(project, S) if i.type == "review-verdict"]
    assert len(mine) == 1 and "rl decide --final D-0004" in mine[0].ask  # waiting to be finalized: the item stays


def test_a_new_plan_round_on_the_same_draft_shows_the_reviewer_what_the_last_one_left_open(project, rl):
    from test_reviews_v6 import reviews_per_round
    settled_stage(project, rl)
    reviews_per_round(project, 1)  # one review ends a round
    analysis = write("research/work/T-0001/analysis.md", "# Taking stock\n\nFive seeds.\n")
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", analysis, "--based-on",
          "EV-0001", who=S))
    ok(rl("review", "request", "D-0004", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "fail", "--findings", json.dumps([
        {"category": "method", "severity": "high", "text": "the stage repeats the passed gate", "loc": "D-0004"}]),
        "--at", "D-0004", who=REVIEWER))
    ok(rl("review", "request", "D-0004", who=S))  # the same draft, a new round
    text = ok(rl("pack", who="reviewer-RV-0003"))
    assert "open findings of earlier rounds of this draft" in text and "RV-0002#F1 method/high" in text
    assert "the stage repeats the passed gate" in text


def test_a_plan_reviews_pack_stays_in_its_cap_with_a_long_analysis_and_many_decisions_behind_it(project, rl, monkeypatch):
    settled_stage(project, rl)
    for n in range(12):  # decisions the draft may rest on, each with a long rationale
        ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", f"choice {n}: " + "because " * 30, who=S))
    analysis = write("research/work/T-0001/analysis.md", "# Taking stock\n\n" + "\n".join(
        f"Paragraph {n}: " + "the first gate holds (EV-0001) and nothing else does. " * 4 for n in range(30)))
    based = ",".join(["EV-0001"] + [f"D-{n:04d}" for n in range(4, 16)])
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", analysis, "--based-on",
          based, who=S))
    ok(rl("review", "request", "D-0016", who=S))
    text = ok(rl("pack", who=REVIEWER))
    assert len(text) <= pack.CAPS["reviewer"], len(text)
    assert "draft route decision D-0016" in text and "H-0001 standing:" in text  # what is reviewed, and the standing
    assert "cut" in text and "rl show DOC-" in text  # the analysis gave up its last lines, and says where the whole is


def test_a_route_decision_finalized_without_a_passing_plan_review_is_recorded_and_flagged(project, rl):
    settled_stage(project, rl)
    ok(rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale", "one more stage, no review",
          who=S))
    out = ok(rl("decide", "--final", "D-0004", who=S))
    assert "D-0004 final" in out and "unreviewed" in out
    with project.read() as tx:
        assert [f["code"] for f in tx.require("D-0004")["flags"]] == ["unreviewed"]
        assert "no plan review of D-0004 passed" in tx.require("D-0004")["flags"][0]["text"]


def test_a_draft_belongs_to_a_route_decision_only(project, rl):
    flow.approved(project, rl)
    code, out, err = rl("decide", "--kind", "phase", "--draft", "--targets", "PH-0001", "--rationale", "x", who=C)
    assert code != 0 and "--draft is for a route decision" in err
    code, out, err = rl("review", "request", "D-0001", who="scientist-H1")  # the tree's route decision is final
    assert code == 0 and "final already" in out  # a warning, as for a final conclusion draft


# -- the tree builder is warned of a stage under a route being tested ----------------------------------------------------


def test_the_tree_check_names_the_scientist_of_a_route_being_tested_when_a_stage_hangs_under_it(project, rl):
    flow.approved(project, rl)  # H-0001 is being tested by scientist-H1
    draft = """\
why: one more stage of the route being tested, and a new route with a stage of its own.
hypotheses:
  - key: more
    kind: stage
    parent: H-0001
    title: Five seeds
    statement: Passed when the gap holds on five seeds, failed when it does not.
    purpose: whether it is robust
    source: docs/plan.md § Averaging
    cost: about 0.05 cpu·h
  - key: other
    kind: main
    parent: H-0001
    title: Another way
    statement: a second claim
    purpose: whether it holds
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
    tier: low
  - key: step
    kind: stage
    parent: other
    title: First step
    statement: Passed when it runs, failed when it does not.
    purpose: whether it runs
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
"""
    path = flow.tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(draft, encoding="utf-8")
    flow.tree_draft.constraints_draft(project.project).write_text(flow.CONSTRAINTS, encoding="utf-8")
    code, out, err = rl("--json", "tree", "check", who="tree-builder")
    assert code == 0, err
    warnings = json.loads(out)["warnings"]
    named = [w for w in warnings if "a stage of route H-0001, which scientist-H1 is testing" in w]
    assert len(named) == 1 and "hypothesis 'more'" in named[0]  # the stage under the new route 'other' has none
    assert "rl question --to scientist-H1 --on H-0001" in named[0] and "recorded as it is if you keep it" in named[0]
