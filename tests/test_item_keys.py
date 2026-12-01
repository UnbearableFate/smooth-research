"""One cause is one key, two causes are two (design 2026-12-01, C1): the item of a line of the envelope is about one
crossing of it, whatever is booked on top, and a record revised back below the line and up again, or an envelope
changed and reached again, is another; an upstream change carries the decision that made it."""

import flow
import pytest
from flow import ok

from smooth_research import inbox

C = "coordinator"
H = "scientist-H1"


def usage_items(project, who):
    return [i for i in flow.items(project, who) if i.type == "usage-line"]


def charge(project, rl, ref, quantity, revise=False, att="ATT-0001-1"):
    args = ["run", "usage", "--accounting-ref", f"pbs:{ref}", "--quantity", quantity, "--unit", "node_hours", "--resource-type",
            "node", "--attempts", att, "--basis", "reported"]
    return ok(rl(*args, *(["--revise"] if revise else []), who="researcher-T-0002"))


@pytest.fixture
def remote(project, rl):
    """T-0001 (envelope about 1 cpu·h, which the test turns into node hours) with an execute task whose attempt ran on a
    remote resource, so what it is charged counts."""
    flow.dispatched(project, rl)
    with project.write() as tx:
        tx.update("T-0001", {"envelope": "about 1 node_hours"})
        tx.create("Run", {"id": "RUN-0001", "task_id": "T-0002", "category": "evidence", "request_id": "r1",
                          "spec": {"arm": "a"}, "spec_digest": "d", "attempt_count": 1})
        tx.link("of_task", "RUN-0001", "T-0002")
        tx.create("Attempt", {"id": "ATT-0001-1", "run_id": "RUN-0001", "index": 1, "execution_state": "ended",
                              "outcome": "success", "result_status": "complete", "submitted_by": "researcher-T-0002",
                              "resource": {"kind": "remote", "name": "cluster"}})
        tx.link("of_run", "ATT-0001-1", "RUN-0001")
    return project


def test_more_usage_on_a_line_already_crossed_is_the_same_item(remote, rl):
    charge(remote, rl, "acc1", "0.9")
    [first] = usage_items(remote, H)
    charge(remote, rl, "acc2", "0.05")  # more on the line, below the next one: booked, not news
    charge(remote, rl, "acc3", "0.02")
    [again] = usage_items(remote, H)
    assert again.key() == first.key() and again.extra["rev"].startswith("0.8:EVT-")


def test_a_record_revised_back_below_the_line_and_up_again_is_a_new_crossing(remote, rl):
    charge(remote, rl, "acc1", "0.85")
    [first] = usage_items(remote, H)
    charge(remote, rl, "acc1", "0.40", revise=True)  # the same bill, revised: below the line
    assert not usage_items(remote, H)
    charge(remote, rl, "acc1", "0.85", revise=True)  # and up again: another crossing, whatever the seconds say
    [second] = usage_items(remote, H)
    assert second.key() != first.key() and second.since >= first.since


def test_a_change_of_the_envelope_and_reaching_the_line_again_is_a_new_crossing(remote, rl):
    charge(remote, rl, "acc1", "0.9")
    [first] = usage_items(remote, H)
    ok(rl("task", "set", "T-0001", "--envelope", "about 2 node_hours", who=C))  # raised: no line is crossed now
    assert not usage_items(remote, H)
    ok(rl("task", "set", "T-0001", "--envelope", "about 1 node_hours", who=C))  # lowered to what it was
    charge(remote, rl, "acc2", "0.01")  # the first usage after the change reaches the line: the cause is new
    [second] = [i for i in usage_items(remote, H) if i.to == H]
    assert second.key() != first.key()


def test_the_coordinators_item_past_the_last_line_is_counted_the_same_way(remote, rl):
    charge(remote, rl, "acc1", "1.6")
    [mine] = [i for i in usage_items(remote, C)]
    charge(remote, rl, "acc2", "0.1")
    [again] = [i for i in usage_items(remote, C)]
    assert again.key() == mine.key()
    charge(remote, rl, "acc1", "0.2", revise=True)
    assert not [i for i in usage_items(remote, C)]
    charge(remote, rl, "acc1", "1.6", revise=True)
    [new] = [i for i in usage_items(remote, C)]
    assert new.key() != mine.key()


def test_a_decision_after_the_crossing_settles_it_by_the_order_of_the_log(remote, rl):
    charge(remote, rl, "acc1", "0.9")
    assert usage_items(remote, H)
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "go on, within the envelope", who=H))
    assert not usage_items(remote, H)  # the scientist decided after the line was crossed (in the same second, too)
    charge(remote, rl, "acc1", "0.3", revise=True)
    charge(remote, rl, "acc1", "0.9", revise=True)  # crossed again: a decision about the earlier crossing does not settle this
    assert usage_items(remote, H)


def test_the_key_of_a_dialog_item_and_of_an_upstream_change_carry_their_cause():
    item = inbox.Item(type="upstream-changed", to="scientist-H2", subject="T-0003", ask="a", cmd="c", since="s",
                      extra={"rev": "D-0007"})
    other = inbox.Item(type="upstream-changed", to="scientist-H2", subject="T-0003", ask="a", cmd="c", since="s",
                       extra={"rev": "D-0009"})
    assert item.key() == "upstream-changed:T-0003:scientist-H2@D-0007" and item.key() != other.key()
