"""An end that is dated before the last observation is flagged, and a newer look that finds the attempt ended settles
it (the 12-01 demo: a fast job's end, reported by its wrapper, was dated seconds before the researcher's late
"queued" record; the researcher looked again, recorded the end, and the six attempts stayed "unfinished" for good)."""

import json
from datetime import datetime, timedelta, timezone

import flow
from flow import ok

R = "researcher-T-0002"


def _ago(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="seconds")


def register(rl) -> str:
    return json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "a", "--trial",
                            "--minutes", 2, who=R)))["attempt"]


def record(rl, a: str, state: str, when: str, outcome: str | None = None, source: str = "pbs") -> dict:
    args = ["--json", "run", "record", "--attempt", a, "--state", state, "--observed-at", when, "--source", source]
    return json.loads(ok(rl(*args, *(["--outcome", outcome] if outcome else []), who=R)))


def att(project, a: str) -> dict:
    with project.read() as tx:
        return tx.require(a, "Attempt")


def unfinished(rl) -> str:
    return ok(rl("run", "show", "--active", who=R))


def test_a_newer_look_that_finds_the_end_settles_an_end_dated_before_the_last_observation(project, rl):
    flow.dispatched(project, rl)
    a = register(rl)
    record(rl, a, "queued", _ago(1))  # recorded late, after the job had already failed
    first = record(rl, a, "ended", _ago(3), "failed", "wrapper")
    assert first["effect"] == "conflict" and "record what you see now" in first["summary"]
    rec = att(project, a)
    assert rec["execution_state"] == "queued" and rec["needs_check"] is True
    assert a in unfinished(rl)

    again = record(rl, a, "ended", _ago(0), "failed")  # the researcher looked again
    assert again["effect"] == "applied"
    rec = att(project, a)
    assert rec["execution_state"] == "ended" and rec["outcome"] == "failed" and not rec["needs_check"]
    assert "0 unfinished" in unfinished(rl)


def test_a_newer_observation_that_is_not_an_end_leaves_the_flag(project, rl):
    flow.dispatched(project, rl)
    a = register(rl)
    record(rl, a, "queued", _ago(1))
    assert record(rl, a, "ended", _ago(3), "failed", "wrapper")["effect"] == "conflict"
    assert record(rl, a, "running", _ago(0))["effect"] == "applied"  # the contradiction is still there
    rec = att(project, a)
    assert rec["execution_state"] == "running" and rec["needs_check"] is True
    record(rl, a, "ended", _ago(0), "success")
    rec = att(project, a)
    assert rec["execution_state"] == "ended" and rec["outcome"] == "success" and not rec["needs_check"]
