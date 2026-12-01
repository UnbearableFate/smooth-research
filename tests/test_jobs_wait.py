"""What waits on a job and what is settled (design 2026-12-01, C2): a prepared attempt (registered, no submission seen)
holds nobody; one definition of a wait (queued, running, unknown) and one of an ended attempt that needs nothing more
serve the rules, the worktree's cleanup, the staged sources and the page; the two steps for a job never submitted are the
ones printed, and they lead to settled."""

import flow
import pytest
from flow import ok

from smooth_research import compute, inbox, runs, tasks
from smooth_research.project import find_project

R = "researcher-T-0002"


def register(rl, rid="r1", *extra):
    import json
    return json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", rid, "--trial", "--minutes",
                            "30", *extra, who=R)))


@pytest.fixture
def dispatched(project, rl):
    flow.dispatched(project, rl)
    return project


def types(project, who):
    return [i.type for i in flow.items(project, who)]


def test_a_prepared_attempt_does_not_hold_its_researcher_or_its_scientist(dispatched, rl):
    assert "task-card" in types(dispatched, R)
    made = register(rl)
    att = made["attempt"]
    with dispatched.read() as tx:
        assert tx.require(att, "Attempt")["execution_state"] == "prepared" and tx.require(att, "Attempt")["expected_end"]
    assert "task-card" in types(dispatched, R)  # registered, nothing seen submitted: not a wait (it was hidden before)
    ok(rl("run", "record", "--attempt", att, "--state", "running", "--source-ref", "j1", who=R))
    assert "task-card" not in types(dispatched, R)  # a job that runs holds it until its expected end


def test_the_two_steps_printed_for_a_job_never_submitted_lead_to_settled(dispatched, rl):
    att = register(rl)["attempt"]
    out = ok(rl("run", "handled", att, "--note", "never submitted", who=R))
    assert "is only prepared" in out
    cmds = [line.split(": ", 1)[1] for line in out.splitlines() if line.startswith(f"{att} is only prepared")]
    assert cmds and "rl run record --attempt" in cmds[0] and "--outcome cancelled" in cmds[0]
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "cancelled", "--note", "never submitted",
          who=R))
    with dispatched.read() as tx:
        att_rec = tx.require(att, "Attempt")
        assert not runs.settled(att_rec)  # ended, not yet disposed of: it is on its submitter's list
    assert "job-ended" in types(dispatched, R)
    ok(rl("run", "handled", att, "--note", "never submitted", who=R))
    with dispatched.read() as tx:
        att_rec, run = tx.require(att, "Attempt"), tx.require(att_rec["run_id"], "Run")
        assert runs.settled(att_rec, run=run)
    assert "job-ended" not in types(dispatched, R)


def test_an_attempt_replaced_by_a_retry_is_settled_in_every_place_that_asks(dispatched, rl):
    first = register(rl)
    ok(rl("run", "record", "--attempt", first["attempt"], "--state", "ended", "--outcome", "failed", who=R))
    assert "job-ended" in types(dispatched, R)
    again = register(rl, "r2", "--run", first["run"])  # a retry of the run: the first attempt is replaced
    assert again["attempt"] != first["attempt"]
    with dispatched.read() as tx:
        run = tx.require(first["run"], "Run")
        a1 = tx.require(first["attempt"], "Attempt")
        assert runs.settled(a1, run=run) and not runs.settled(tx.require(again["attempt"], "Attempt"), run=run)
        assert compute._done(a1, set(), {run["id"]: run})  # the staged source's answer
        task = tx.require("T-0002", "Task")
        waits = tasks.cleanup_waits(tx, dispatched.project, task)
    assert not any(first["attempt"] in w for w in waits)  # the worktree's answer: the retry is what it waits for
    assert "job-ended" not in [i.type for i in flow.items(dispatched, R) if i.subject == first["attempt"]]  # the rules'


def test_what_waits_on_a_job_is_queued_running_or_unknown(dispatched, rl):
    states = {s: runs.executing({"execution_state": s}) for s in ("prepared", "queued", "running", "unknown", "ended")}
    assert states == {"prepared": False, "queued": True, "running": True, "unknown": True, "ended": False}
