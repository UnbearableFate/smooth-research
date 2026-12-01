"""A task that is cancelled (design 2026-12-01, C4): a session that lives is told once to stop and that is no work (it
opens no session, is not listed as work without a session, and a session that has only that has finished); the end of a
job of a cancelled task is news to whoever took the task's place, not to the researcher that was stopped."""

import flow
from flow import ok

from smooth_research import inbox, sessions, watch
from smooth_research.runs import hears
from test_watch import fake, opened  # noqa: F401  (the fake herdr)

R = "researcher-T-0002"
S = "scientist-H1"


def cancelled(project, rl, fake):
    flow.dispatched(project, rl)
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who=S))


def test_a_live_researcher_is_told_once_to_stop_and_it_is_not_work(project, rl, fake):
    flow.dispatched(project, rl)
    assert R in opened(project)
    fake.set(opened(project)[R]["herdr_pane"], "working")  # it is at work: cancelling does not close it (only an idle one is)
    stop = [i for i in flow.items(project, R) if i.type == "task-cancelled"]
    assert not stop
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who=S))
    [stop] = [i for i in flow.items(project, R) if i.type == "task-cancelled"]
    assert inbox.work([stop]) == [stop] and inbox.has_work([stop]) == []  # handed to a live session, but no work
    status = ok(rl("status"))
    assert f"{R}: rl session close {R}" in status  # its work ended: listed as finished, closable, though the notice stands


def test_a_closed_session_is_not_opened_for_the_notice_to_stop(project, rl, fake, monkeypatch):
    cancelled(project, rl, fake)
    ok(rl("session", "close", R, "--force"))
    monkeypatch.setattr(inbox, "minutes_since", lambda at, now=None: 999.0)
    starts = len([c for c in fake.calls if c[:2] == ("agent", "start")])
    watch.beat(project)
    assert len([c for c in fake.calls if c[:2] == ("agent", "start")]) == starts and R not in opened(project)
    assert sessions.wake(project, R) == f"{R}: no work waits on it"
    assert f"{R}: has work" not in ok(rl("status")) and f"{R}: rl session open" not in ok(rl("status"))


def test_the_end_of_a_job_of_a_cancelled_task_is_news_to_the_one_who_took_its_place(project, rl, fake):
    flow.dispatched(project, rl)
    import json
    made = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "r1", "--trial", "--minutes",
                            "30", who=R)))
    att = made["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "running", "--source-ref", "j1", who=R))
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who=S))
    ok(rl("session", "close", R, "--force"))
    ended = json.loads(ok(rl("--json", "run", "record", "--attempt", att, "--state", "ended", "--outcome", "failed",
                             "--source-ref", "j1")))
    assert ended["wake"] == [S]  # the direct notice goes to the scientist who decides the cancelled task, not to the researcher
    item = [i for i in flow.items(project, S) if i.type == "job-ended" and i.subject == att]
    assert item and not [i for i in flow.items(project, R) if i.type == "job-ended"]
    assert hears({"submitted_by": R}, {}, {"state": "cancelled", "creator": "scientist-H1", "kind": "execute"}) == S
    assert hears({"submitted_by": R}, {}, {"state": "active"}) == R
