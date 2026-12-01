"""Dialogue entries (design 12-01, F4, F5): a discussion entry that needs no reply is closed with its chain and the
to-do list reads the same closed state; a reply to one's own entry goes to the other side."""

from __future__ import annotations

import json

from test_reviews_v6 import FAIL_METHOD, S, ok, setup, items

REVIEWER = "reviewer-RV-0001"


def thread_of(project):
    with project.read() as tx:
        return {m["id"]: m for m in tx.all("Message")}


def test_a_discussion_is_closed_with_its_chain_and_another_discussion_on_the_same_finding_stays(project, rl):
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", c1, "--findings", FAIL_METHOD, who=REVIEWER))
    ok(rl("discuss", "RV-0001#F1", "--text", "is the metric the one the experiment asks for?", who=REVIEWER))  # MSG-1
    ok(rl("reply", "MSG-0001", "--text", "yes, see the manifest", who=S))  # MSG-2 to the reviewer
    ok(rl("discuss", "RV-0001#F1", "--text", "a separate point: the seeds", who=REVIEWER))  # MSG-3: its own chain
    assert [i.subject for i in items(project, REVIEWER) if i.type == "review-discussion"] == ["RV-0001#F1"]  # MSG-2
    assert [i.extra["msg"] for i in items(project, S) if i.type == "review-discussion"] == ["MSG-0003"]
    out = ok(rl("question", "--close", "MSG-0001", who=REVIEWER))  # the first exchange is over
    assert "MSG-0001 closed with 1 reply entry" in out
    messages = thread_of(project)
    assert messages["MSG-0001"].get("closed_at") and messages["MSG-0002"].get("closed_at")
    assert not messages["MSG-0003"].get("closed_at")  # the other discussion is another chain
    assert not [i for i in items(project, REVIEWER) if i.type == "review-discussion"]  # the list reads the same state
    assert [i.extra["msg"] for i in items(project, S) if i.type == "review-discussion"] == ["MSG-0003"]
    [item] = [i for i in items(project, S) if i.type == "review-discussion"]
    assert "rl question --close MSG-0003" in item.cmd and "rl reply MSG-0003" in item.cmd
    ok(rl("question", "--close", "MSG-0003", who=S))
    assert not [i for i in items(project, S) if i.type == "review-discussion"]


def test_an_answer_is_not_closed_by_itself_and_a_question_still_closes_with_its_answers(project, rl):
    setup(project)
    ok(rl("question", "--to", "scientist-T-0001", "--on", "T-0001", "--text", "how far is it?", who="coordinator"))
    ok(rl("reply", "MSG-0001", "--text", "half way", who="scientist-T-0001"))
    code, _, err = rl("question", "--close", "MSG-0002", who="coordinator")
    assert code == 1 and "an answer is closed with its question" in err
    assert "MSG-0001 closed with 1 reply entry" in ok(rl("question", "--close", "MSG-0001", who="coordinator"))


def test_a_reply_to_ones_own_entry_goes_to_the_other_side_and_is_not_an_answer(project, rl):
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", c1, "--findings", FAIL_METHOD, who=REVIEWER))
    ok(rl("discuss", "RV-0001#F1", "--text", "first thought", who=REVIEWER))  # MSG-0001, to the finding's owner
    out = json.loads(ok(rl("--json", "reply", "MSG-0001", "--text", "one more thing", who=REVIEWER)))
    assert out["wake"] == [S] and f"({S})" in out["summary"]  # not to the reviewer itself
    m = thread_of(project)["MSG-0002"]
    assert m["from_role"] == REVIEWER and m["to_role"] == S and m["kind"] == "discussion"
    assert [i.extra["msg"] for i in items(project, S) if i.type == "review-discussion"] == ["MSG-0002"]
    assert not [i for i in items(project, REVIEWER) if i.type == "review-discussion"]
    # and a reply to an entry addressed to oneself still goes back to whoever wrote it
    out = json.loads(ok(rl("--json", "reply", "MSG-0002", "--text", "noted", who=S)))
    assert out["wake"] == [REVIEWER] and thread_of(project)["MSG-0003"]["to_role"] == REVIEWER


def test_what_an_answerer_adds_to_its_own_answer_is_closed_with_the_question(project, rl):
    setup(project)
    ok(rl("question", "--to", "scientist-T-0001", "--on", "T-0001", "--text", "how far is it?", who="coordinator"))
    ok(rl("reply", "MSG-0001", "--text", "half way", who="scientist-T-0001"))  # MSG-0002: the answer
    ok(rl("reply", "MSG-0002", "--text", "and the plots are made", who="scientist-T-0001"))  # MSG-0003: added to it
    [item] = [i for i in items(project, "coordinator") if i.type == "answer"]
    assert item.extra["msg"] == "MSG-0003" and "rl question --close MSG-0001" in item.cmd  # the question, not an answer
    assert "MSG-0001 closed with 2 reply entries" in ok(rl("question", "--close", "MSG-0001", who="coordinator"))
    assert not [i for i in items(project, "coordinator") if i.type == "answer"]
    # a follow-up question to an answer is not closed with the first one
    ok(rl("question", "--to", "scientist-T-0001", "--on", "T-0001", "--text", "next?", who="coordinator"))  # MSG-0004
    ok(rl("reply", "MSG-0004", "--text", "the tails", who="scientist-T-0001"))  # MSG-0005
    ok(rl("reply", "MSG-0005", "--text", "which seeds?", who="coordinator"))  # MSG-0006: a question again
    ok(rl("question", "--close", "MSG-0004", who="coordinator"))
    assert not thread_of(project)["MSG-0006"].get("closed_at")
