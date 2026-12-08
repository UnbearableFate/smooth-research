"""To-do rules that decide who hears what (design 2026-12-01, C1-C4): a bill revised away from a task and back is a new
crossing, a job registered and not submitted hides no review request, the end of a job of a cancelled task goes to whoever
decides it, a notice to stop is not nagged, candidates are decided by what is live now, and a notice told before an
upgrade is not told again."""

import json

import flow
from flow import ok
from test_item_keys import C, H, charge, remote, usage_items  # noqa: F401  (a hypothesis with a remote attempt)
from test_watch import fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import launch, page, sessions, watch

RV = "reviewer-RV-0001"
S = "scientist-H1"
R = "researcher-T-0002"


# -- C1: usage ----------------------------------------------------------------------------------------------------------


def other_task(project) -> None:
    """A task that belongs to no hypothesis of the first one, with a remote attempt of its own."""
    with project.write() as tx:
        tx.create("Task", {"id": "T-0900", "title": "elsewhere", "kind": "execute", "state": "active", "revision": 2,
                           "creator": "coordinator", "holder": "researcher-T-0900"})
        tx.create("Run", {"id": "RUN-0900", "task_id": "T-0900", "category": "evidence", "request_id": "r900",
                          "spec": {"arm": "a"}, "spec_digest": "d", "attempt_count": 1})
        tx.link("of_task", "RUN-0900", "T-0900")
        tx.create("Attempt", {"id": "ATT-0900-1", "run_id": "RUN-0900", "index": 1, "execution_state": "ended",
                              "outcome": "success", "result_status": "complete", "submitted_by": "researcher-T-0900",
                              "resource": {"kind": "remote", "name": "cluster"}})
        tx.link("of_run", "ATT-0900-1", "RUN-0900")


def test_a_bill_revised_onto_another_task_and_back_is_a_new_crossing_for_both_who_hear_of_it(remote, rl):
    other_task(remote)
    charge(remote, rl, "acc1", "1.6")
    [mine] = usage_items(remote, H)
    [theirs] = usage_items(remote, C)
    charge(remote, rl, "acc1", "1.6", revise=True, att="ATT-0900-1")  # the same bill, now of the other task's work
    assert not usage_items(remote, H) and not usage_items(remote, C)
    charge(remote, rl, "acc1", "1.6", revise=True)  # and back: the line is crossed again
    [again], [coordinators] = usage_items(remote, H), usage_items(remote, C)
    assert again.key() != mine.key() and coordinators.key() != theirs.key()
    assert again.extra["rev"].split(":")[0] == mine.extra["rev"].split(":")[0] == "1.5"
    assert again.since >= mine.since


def test_a_decision_between_two_crossings_does_not_settle_the_second_one(remote, rl):
    other_task(remote)
    charge(remote, rl, "acc1", "0.9")
    [first] = usage_items(remote, H)
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "narrowed after the first line", who=H))
    assert not usage_items(remote, H)  # settled by the decision after the crossing
    charge(remote, rl, "acc1", "0.9", revise=True, att="ATT-0900-1")  # moved away ...
    charge(remote, rl, "acc9", "0.9")  # ... and another bill crosses the line again, after that decision
    [second] = usage_items(remote, H)
    assert second.key() != first.key()


def test_an_envelope_notice_told_before_the_upgrade_is_not_told_again_but_a_later_crossing_is(remote, rl):
    charge(remote, rl, "acc1", "0.9")
    [item] = usage_items(remote, H)
    old = item.key().rsplit(":", 1)[0]  # older builds keyed it without the instance of the crossing
    assert old == f"usage-line:T-0001:{H}@0.8"

    def told(stamp):
        with remote.write() as tx:
            sid = tx.next_id("Session")
            tx.create("Session", {"id": sid, "name": H, "role": "scientist", "subject": "H1", "host": "claude",
                                  "entry": "claude:x", "status": "open", "cwd": ".", "told": {old: stamp}})
        with remote.read() as tx:
            return [i.key() for i in sessions.untold(tx, remote.project.config, H, sessions.open_record(tx, H))]
    assert item.key() not in told("2099-01-01T00:00:00+00:00")  # told after the crossing: it covered it
    with remote.write() as tx:
        for s in tx.all("Session", name=H):
            tx.update(s["id"], {"status": "ended"})
    assert item.key() in told("2000-01-01T00:00:00+00:00")  # told before it began: this crossing is news


# -- C2: a job registered and not submitted ------------------------------------------------------------------------------


def review_request(project, rl):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))


def register_review_test(rl, request_id="rt1") -> str:
    out = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", request_id, "--purpose",
                           "review-test", "--ticket", "RV-0001", "--minutes", "30", who=RV)))
    return out["attempt"]


def test_a_review_test_job_registered_and_not_submitted_hides_no_review_request(project, rl):
    review_request(project, rl)
    assert "review-request" in flow.types(project, RV)
    attempt = register_review_test(rl)
    assert "review-request" in flow.types(project, RV)  # registered, nobody submitted it: the reviewer goes on
    ok(rl("run", "record", "--attempt", attempt, "--state", "running", who=RV))
    assert "review-request" not in flow.types(project, RV)  # with an executor: the round waits for it
    ok(rl("run", "record", "--attempt", attempt, "--state", "ended", "--outcome", "success", who=RV))
    assert "review-request" in flow.types(project, RV)


def test_a_prepared_job_is_shown_as_prepared_not_as_running(project, rl):
    review_request(project, rl)
    attempt = register_review_test(rl)
    assert page.collect(project)["running"]["E-0001"] is False
    pack = ok(rl("pack", "--for", R))
    assert f"{attempt} prepared by {RV}" in pack and f"{attempt} prepared until" not in pack  # the reviewer's job: its to submit
    ok(rl("run", "record", "--attempt", attempt, "--state", "running", who=RV))
    assert page.collect(project)["running"]["E-0001"] is True


# -- C4: the end of a job of a task that was cancelled ----------------------------------------------------------------------


def test_the_end_of_a_review_job_of_a_cancelled_task_goes_to_whoever_decides_it_and_opens_no_reviewer(
        project, rl, fake):
    review_request(project, rl)
    attempt = register_review_test(rl)
    ok(rl("run", "record", "--attempt", attempt, "--state", "running", who=RV))
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who="coordinator"))
    assert RV in opened(project)  # The coordinator did not delegate the round, and its reviewer still has a job.
    starts = len([c for c in fake.calls if c[:2] == ("agent", "start")])
    code, out, err = rl("--json", "run", "record", "--attempt", attempt, "--state", "ended", "--outcome", "failed", who=R)
    assert code == 0, err
    assert json.loads(out)["wake"] == [S]  # the direct notice: the scientist, whoever decides what became of the task
    assert {i.type for i in flow.items(project, S)} >= {"test-job-ended"}
    assert [i for i in flow.items(project, RV) if i.type == "test-job-ended"] == []
    started = [c for c in fake.calls if c[:2] == ("agent", "start")][starts:]
    assert not any(launch.herdr_name(project, RV) == c[2] for c in started)
    assert any(i.type == "close-session" and i.frm == RV for i in flow.items(project, S, reports=True))


# -- C4: a notice to stop is told once, not reminded -----------------------------------------------------------------------


def test_a_notice_to_stop_that_was_told_is_not_reminded_as_something_that_waits(project, rl, fake, monkeypatch):
    flow.dispatched(project, rl)
    pane = opened(project)[R]["herdr_pane"]
    fake.set(pane, "working")  # at work: cancelling does not close it (only an idle session is)
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who="coordinator"))
    assert R in opened(project)
    monkeypatch.setattr(watch, "deadline_minutes", lambda config, kind: 0)  # every deadline has passed
    fake.set(pane, "idle")
    watch.beat(project)  # at rest: told once
    watch.beat(project)  # and every deadline has passed: a reminder is for what waits to be handled
    watch.beat(project)
    stops = [t for p, t in fake.prompts if p == pane and "task-cancelled" in t]
    assert len(stops) == 1 and "waiting a while" not in stops[0]  # told once, and that is all


# -- C3: candidates -----------------------------------------------------------------------------------------------------------


def test_the_candidate_that_is_left_is_still_a_row_when_the_first_one_was_tried_and_cancelled(project, rl):
    flow.tree(project, rl, draft=flow.DRAFT.replace("hypotheses:\n  - key: main\n    kind: main\n    title: Averaging helps",
                                                    "hypotheses:\n  - key: main\n    kind: competing\n    title: Averaging helps")
             + "  - key: other\n    kind: competing\n    title: Median helps\n    statement: median of 3 beats 1\n"
               "    scope: N(5,1)\n    purpose: whether the median is worth it\n    source: docs/plan.md § Averaging\n"
               "    cost: about 0.01 cpu·h\n    tier: low\n")
    c = "coordinator"
    assert flow.rows(project) == {"H-0001": "candidate", "H-0002": "candidate"}
    ok(rl("phase", "create", "--title", "Phase 1", who=c))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope", "about 1 cpu·h",
          "--reason", "the first one", "--phase", "PH-0001", who=c))
    ok(rl("task", "release", "T-0001", who=c))
    assert flow.rows(project)["H-0001"] == "task"
    ok(rl("task", "cancel", "T-0001", "--reason", "changed my mind", who=c))
    ok(rl("hypothesis", "defer", "H-0001", "--reason", "not now", who=c))
    assert flow.rows(project) == {"H-0001": "deferred", "H-0002": "candidate"}  # a task that ended is history
    assert not [i for i in flow.items(project, c) if i.type in ("candidate-ready", "tree-recorded")]  # a row, no item


# -- the age of a cleanup report ------------------------------------------------------------------------------------------------


def test_a_cleanup_report_counts_from_the_acceptance_not_from_a_later_source_check(project, rl):
    from test_worktree_cleanup import prep
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    ok(rl("task", "accept", "T-0002", who=S))
    with project.read() as tx:
        accepted = [e["created_at"] for e in tx.events("task.accepted", "T-0002")][-1]
    with project.write() as tx:  # a later event on the task, which is not the acceptance
        later = tx.event("task.test-source", "T-0002", "ATT-0001-1: ok")
        tx.update(later, {"created_at": "2099-01-01T00:00:00+00:00"})
    items = [i for who in (S, "coordinator") for i in flow.items(project, who, reports=True) if i.type == "cleanup-worktree"]
    assert items and all(i.since == accepted for i in items)  # (to the coordinator: the acceptor's session is not open)
