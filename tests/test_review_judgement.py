"""What stands for a target after several rounds, and what asks for anything (design 12-01, F2, F3, F10): a later fail
is not hidden by an earlier pass, a later round of the same draft takes back an earlier round's finding, and a low
finding is a note that neither keeps a round open nor flags the work."""

from __future__ import annotations

import json

import pytest
from test_reviews_v6 import (FAIL_METHOD, S, ok, refused, res, reviews_per_round, setup, ticket, items)

from smooth_research import guides, reviews
from smooth_research.cards import AUTHOR, card

LOW = json.dumps([{"category": "engineering", "severity": "low", "text": "a long line"},
                  {"category": "method", "severity": "low", "text": "the seed could be named in the log"}])
MEDIUM = json.dumps([{"category": "method", "severity": "medium", "text": "the arms differ in data order"}])


def draft_of(store, task_id: str = "T-0001") -> str:
    with store.write() as tx:
        d = tx.next_id("Decision")
        tx.create("Decision", {"id": d, "kind": "verdict", "state": "draft", "rationale": "lower", "task_id": task_id,
                               "author": S, "evidence_status_set": "supported", "did": "simulated", "means": "helps"})
        tx.link("decides", d, "H-0001", revision=1)
    return d


def codes(flags) -> list[str]:
    return [c for c, _ in flags]


# -- F10: low is a note -----------------------------------------------------------------------------------------


def test_a_pass_with_only_low_notes_ends_the_round_flags_nothing_and_says_the_author_may_skip_them(project, rl):
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who=S))
    out = res(rl("--json", "review", "answer", "RV-0001", "--verdict", "pass", "--at", c1, "--findings", LOW,
                 who="reviewer-RV-0001"))
    assert out["status"] == "passed" and out["flags"] == []
    assert "2 low note(s)" in out["summary"] and "may skip" in out["summary"]
    assert not reviews.open_issues(ticket(project, "RV-0001")) and len(reviews.open_notes(ticket(project, "RV-0001"))) == 2
    with project.read() as tx:
        assert codes(reviews.review_flags(tx, "T-0002", c1, for_evidence=True)) == []  # no unreviewed, no open-findings
    [mine] = [i for i in items(project, S) if i.type == "review-verdict"]
    assert "2 low note(s)" in mine.ask and "dispatch T-0002" in mine.ask


def test_a_pass_that_leaves_a_medium_finding_does_not_end_the_round(project, rl):
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who=S))
    out = res(rl("--json", "review", "answer", "RV-0001", "--verdict", "pass", "--at", c1, "--findings", MEDIUM,
                 who="reviewer-RV-0001"))
    assert out["status"] == "answered"
    [mine] = [i for i in items(project, S) if i.type == "review-verdict"]
    assert "1 finding(s) open" in mine.ask and "--recheck-of RV-0001" in mine.cmd


def test_a_failing_review_with_only_low_notes_says_they_may_be_skipped(project, rl):
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", c1, "--findings", LOW, who="reviewer-RV-0001"))
    [mine] = [i for i in items(project, S) if i.type == "review-verdict"]
    assert "only low notes" in mine.ask and "F1" in (mine.note or "")


@pytest.mark.parametrize("category, severity, dispatch, evidence", [
    ("method", "low", False, False), ("engineering", "low", False, False),
    ("method", "medium", True, True), ("engineering", "medium", False, True), ("engineering", "high", False, True)])
def test_what_flags_work_that_goes_on_is_a_medium_or_high_finding(project, rl, category, severity, dispatch, evidence):
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who=S))
    found = json.dumps([{"category": category, "severity": severity, "text": "x"}])
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", c1, "--findings", found, who="reviewer-RV-0001"))
    with project.read() as tx:
        assert ("open-findings" in codes(reviews.review_flags(tx, "T-0002", c1, for_evidence=False))) == dispatch
        assert ("open-findings" in codes(reviews.review_flags(tx, "T-0002", c1, for_evidence=True))) == evidence
        assert bool(reviews.open_blockers(tx, "T-0002", True)) == evidence


def test_a_finding_of_an_older_record_that_is_low_is_read_as_a_note():
    old = {"findings": [{"n": 1, "category": "method", "severity": "low", "status": "open", "text": "x"},
                        {"n": 2, "category": "method", "severity": "high", "status": "open", "text": "y"},
                        {"n": 3, "category": "method", "severity": "high", "status": "withdrawn", "text": "z"}]}
    assert [f["n"] for f in reviews.open_issues(old)] == [2] and [f["n"] for f in reviews.open_notes(old)] == [1]
    assert [f["n"] for f in reviews.blocking(old)] == [2]


def test_the_cards_say_what_a_review_is_for_and_what_severity_means():
    reviewer, author = " ".join(card("reviewer", "design").split()), " ".join(AUTHOR.split())  # the card, its kind paragraph
    assert "What a review is for: that the research tests its hypotheses truthfully" in reviewer
    assert "Pass when no medium or high finding stays open (low notes may stay)" in reviewer
    assert "a method finding, medium or higher" in reviewer and "test records in your pack" in reviewer
    assert "low, a note the author may skip" in reviewer
    assert "ends the round (low notes may stay)" in author
    talk = " ".join(guides.BY_TOPIC["review-talk"].text.split())  # what to do with a finding one disagrees with: a guide
    assert "low notes need no answer" in talk
    assert "could not change the answer nor stop the runs may be rejected for that reason" in talk


# -- F2: a later fail is not hidden ----------------------------------------------------------------------------


def test_a_later_failing_round_stands_over_an_earlier_pass_in_the_flags_and_in_the_edge(project, rl):
    setup(project)
    reviews_per_round(project, 1)
    d1 = draft_of(project)
    ok(rl("review", "request", d1, who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", d1, who="reviewer-RV-0001"))
    with project.read() as tx:
        assert reviews.conclusion_flags(tx, d1) == [] and reviews.conclusion_passed(tx, d1)["id"] == "RV-0001"
    ok(rl("review", "request", d1, who=S))  # a second round on the same draft: the first one ended
    ok(rl("review", "answer", "RV-0002", "--verdict", "fail", "--at", d1, "--findings", FAIL_METHOD,
          who="reviewer-RV-0002"))
    with project.read() as tx:
        found = dict(reviews.conclusion_flags(tx, d1))
        assert reviews.conclusion_passed(tx, d1) is None
    assert "RV-0002" in found["unreviewed"] and "an earlier review that passed it does not stand" in found["unreviewed"]
    assert "RV-0002#F1 (method, high" in found["open-findings"]
    ok(rl("decide", "--final", d1, who=S))
    with project.read() as tx:
        based = [e["id"] for e in tx.out(d1, "based_on")]
        flags = [f["code"] for f in tx.require(d1).get("flags") or []]
    assert "RV-0002" in based and "RV-0001" not in based  # the edge names the review the text names
    assert "unreviewed" in flags and "open-findings" in flags


def test_a_pass_that_left_a_high_finding_at_the_last_review_of_a_round_is_still_flagged_on_the_draft(project, rl):
    setup(project)
    reviews_per_round(project, 1)
    d1 = draft_of(project)
    ok(rl("review", "request", d1, who=S))
    high = json.dumps([{"category": "method", "severity": "high", "text": "the verdict claims more than EV-0001"}])
    out = res(rl("--json", "review", "answer", "RV-0001", "--verdict", "pass", "--at", d1, "--findings", high,
                 who="reviewer-RV-0001"))
    assert out["status"] == "passed"  # the round's last review ends it whatever remains
    with project.read() as tx:
        assert codes(reviews.conclusion_flags(tx, d1)) == ["open-findings"]  # passed, with this open


def test_low_notes_on_a_draft_do_not_make_it_unreviewed_or_flagged(project, rl):
    setup(project)
    d1 = draft_of(project)
    ok(rl("review", "request", d1, who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", d1, "--findings", LOW, who="reviewer-RV-0001"))
    with project.read() as tx:
        assert reviews.conclusion_flags(tx, d1) == []
        assert len(reviews.conclusion_judgement(tx, d1)["notes"]) == 2


def test_the_findings_of_two_reviews_of_one_ticket_belong_to_the_draft_each_one_saw(project, rl):
    setup(project)
    d1 = draft_of(project)
    rv = res(rl("--json", "review", "request", d1, who=S))["id"]
    ok(rl("review", "answer", rv, "--verdict", "fail", "--at", d1, "--findings", FAIL_METHOD, who=f"reviewer-{rv}"))
    d2 = draft_of(project)
    ok(rl("review", "request", d2, "--recheck-of", rv, who=S))
    ok(rl("review", "answer", rv, "--verdict", "pass", "--at", d2, who=f"reviewer-{rv}"))  # F1 left open: not closed
    with project.read() as tx:
        assert reviews.conclusion_flags(tx, d2) == []  # F1 was about d1
        flags = dict(reviews.conclusion_flags(tx, d1))
    assert "unreviewed" in flags and f"{rv}#F1" in flags["open-findings"]  # and d1 still has it open


# -- F3: a later round takes back an earlier round's finding ---------------------------------------------------


def test_a_later_round_of_the_same_draft_takes_back_what_an_ended_round_left_open(project, rl):
    setup(project)
    reviews_per_round(project, 1)
    d1 = draft_of(project)
    ok(rl("review", "request", d1, who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", d1, "--findings", FAIL_METHOD,
          who="reviewer-RV-0001"))
    with project.read() as tx:
        assert "open-findings" in dict(reviews.conclusion_flags(tx, d1))
    ok(rl("review", "request", d1, who=S))  # RV-0002: the same draft, a new reviewer
    assert "RV-0001#F1" in ok(rl("pack", who="reviewer-RV-0002"))  # its pack lists what it may take back
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", d1, "--close",
          json.dumps([{"ref": "RV-0001#F1", "status": "withdrawn"}]), who="reviewer-RV-0002"))
    f = ticket(project, "RV-0001")["findings"][0]
    assert f["status"] == "withdrawn" and f["closed_in"] == "RV-0002" and f["closed_by"] == "reviewer-RV-0002"
    assert f["closed_pass"] == 1 and f["pass"] == 1  # the finding stays that of the review that raised it
    with project.read() as tx:
        assert reviews.conclusion_flags(tx, d1) == []  # finalize no longer flags it
    ok(rl("decide", "--final", d1, who=S))


def test_a_round_cannot_close_the_findings_of_another_draft_or_of_a_round_that_is_not_over(project, rl):
    setup(project)
    reviews_per_round(project, 1)
    d1, d2 = draft_of(project), draft_of(project)
    ok(rl("review", "request", d1, who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", d1, "--findings", FAIL_METHOD,
          who="reviewer-RV-0001"))
    ok(rl("review", "request", d2, who=S))  # RV-0002 is about another draft
    err = refused(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", d2, "--close",
                     json.dumps([{"ref": "RV-0001#F1", "status": "withdrawn"}]), who="reviewer-RV-0002"))
    assert f"is about {d1}" in err and f"reviews {d2}" in err
    assert ticket(project, "RV-0001")["findings"][0]["status"] == "open"


def test_a_later_pass_of_the_same_ticket_records_which_review_closed_the_finding(project, rl):
    setup(project)
    d1 = draft_of(project)
    rv = res(rl("--json", "review", "request", d1, who=S))["id"]
    ok(rl("review", "answer", rv, "--verdict", "fail", "--at", d1, "--findings", FAIL_METHOD, who=f"reviewer-{rv}"))
    d2 = draft_of(project)
    ok(rl("review", "request", d2, "--recheck-of", rv, who=S))
    ok(rl("review", "answer", rv, "--verdict", "pass", "--at", d2, "--close", json.dumps([{"n": 1}]),
          who=f"reviewer-{rv}"))
    f = ticket(project, rv)["findings"][0]
    assert f["status"] == "fixed" and f["pass"] == 1 and f["closed_pass"] == 2
    with project.read() as tx:
        assert reviews.conclusion_flags(tx, d2) == []
        assert codes(reviews.conclusion_flags(tx, d1)) == ["unreviewed"]  # the first draft did not become a pass


# -- review point 3 (first round): answers in the same second, a lowered limit ------------------------------------------


def test_two_answers_in_the_same_second_stand_in_the_order_they_were_recorded(project, rl, monkeypatch):
    c1 = setup(project)
    reviews_per_round(project, 1)
    d1 = draft_of(project)
    ok(rl("review", "request", d1, who=S))  # RV-0001
    ok(rl("review", "request", d1, who=S))  # RV-0002: a second round on the same draft while the first waits
    ok(rl("review", "request", "T-0002", who=S))  # RV-0003, RV-0004: two rounds of the same commit
    ok(rl("review", "request", "T-0002", who=S))
    monkeypatch.setattr(reviews, "now_utc", lambda: "2026-12-01T10:18:24+00:00")  # one second for all the answers
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", d1, who="reviewer-RV-0002"))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", d1, "--findings", FAIL_METHOD,
          who="reviewer-RV-0001"))  # the lower number answered last
    ok(rl("review", "answer", "RV-0004", "--verdict", "pass", "--at", c1, who="reviewer-RV-0004"))
    ok(rl("review", "answer", "RV-0003", "--verdict", "fail", "--at", c1, "--findings", FAIL_METHOD,
          who="reviewer-RV-0003"))
    assert ticket(project, "RV-0001")["passes"][0]["answered_at"] == ticket(project, "RV-0002")["passes"][0]["answered_at"]
    with project.read() as tx:
        j = reviews.conclusion_judgement(tx, d1)
        assert j["round"]["id"] == "RV-0001" and not j["passed"] and reviews.conclusion_passed(tx, d1) is None
        assert "unreviewed" in codes(reviews.conclusion_flags(tx, d1))
        assert "unreviewed" in codes(reviews.review_flags(tx, "T-0002", c1, for_evidence=False))  # the commit too
        why = dict(reviews.review_flags(tx, "T-0002", c1, for_evidence=False))["unreviewed"]
        assert why.startswith("RV-0003 did not pass") and "(fail)" in why and "RV-0004" not in why  # the review that decided
    ok(rl("decide", "--final", d1, who=S))
    with project.read() as tx:
        assert "RV-0001" in [e["id"] for e in tx.out(d1, "based_on")]  # the edge is the review that was answered last


def test_the_reason_names_the_answer_for_the_design_as_it_stands_and_not_a_wait_for_another_design(project, rl):
    """RV-0001 and RV-0002 wait at one commit; the experiment is edited (another design at the same commit) and RV-0001
    is moved to it and fails it; RV-0002 still waits for the design it was asked about. The reason for the flag is the
    fail of the design that stands (a review still waiting for another one is not what the work waits for)."""
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who=S))  # RV-0001
    ok(rl("review", "request", "T-0002", who=S))  # RV-0002: a second round on the same commit and design
    with project.write() as tx:
        tx.update("E-0001", {"question": "is mean3 better than 1, on two seeds?"})  # another design, the same commit
    ok(rl("review", "request", "T-0002", "--recheck-of", "RV-0001", who=S))  # RV-0001 waits on the new design now
    at = reviews.target_text(ticket(project, "RV-0001")["passes"][-1])
    assert "+E-0001@1#" in at
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", at, "--findings", FAIL_METHOD,
          who="reviewer-RV-0001"))
    with project.read() as tx:
        why = dict(reviews.review_flags(tx, "T-0002", c1, for_evidence=False))["unreviewed"]
    assert why.startswith("RV-0001 did not pass") and "(fail)" in why
    assert "RV-0002 still waits" not in why  # it waits for the design that was edited


def test_a_round_that_ended_when_the_limit_was_lowered_has_its_findings_closed_by_the_next_round(project, rl):
    setup(project)
    d1 = draft_of(project)
    ok(rl("review", "request", d1, who=S))  # RV-0001: two reviews would have been held
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", d1, "--findings", FAIL_METHOD,
          who="reviewer-RV-0001"))
    assert ticket(project, "RV-0001")["status"] == "answered"
    reviews_per_round(project, 1)  # now the one review it held has ended it
    ok(rl("review", "request", d1, "--recheck-of", "RV-0001", who=S))  # a recheck of an ended round: a new round, RV-0002
    assert "RV-0001#F1" in ok(rl("pack", who="reviewer-RV-0002"))  # its reviewer is shown what it may take back
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", d1, "--close",
          json.dumps([{"ref": "RV-0001#F1", "status": "withdrawn"}]), who="reviewer-RV-0002"))
    assert ticket(project, "RV-0001")["findings"][0]["status"] == "withdrawn"
    with project.read() as tx:
        assert reviews.conclusion_flags(tx, d1) == []
